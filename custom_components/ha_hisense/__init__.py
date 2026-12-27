"""
海信爱家集成的主入口模块
"""
from homeassistant import config_entries, core
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN, CONF_USERNAME, CONF_PASSWORD
from .api import HiSenseAC, HiSenseFreshAir, HisenseAccount
from .coordinator import async_setup_coordinator

import logging

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["climate", "button", "fan", "select", "sensor", "switch"]
_ACCOUNTS_KEY = f"{DOMAIN}_accounts"


def _account_for_entry(hass, entry, session):
    """同一账号在多个配置条目间共享登录态与令牌刷新。"""
    username = entry.data.get(CONF_USERNAME) or ""
    password = entry.data.get(CONF_PASSWORD) or ""
    first_device = (entry.data.get("devices") or [{}])[0]
    key = str(first_device.get("customer_id") or entry.entry_id)

    accounts = hass.data.setdefault(_ACCOUNTS_KEY, {})
    if key not in accounts:
        accounts[key] = HisenseAccount(
            session,
            username=username or None,
            password=password or None,
            access_token=first_device.get("access_token"),
            refresh_token=first_device.get("refresh_token"),
            customer_id=first_device.get("customer_id"),
        )
    account = accounts[key]

    if username and password and (
        account.username != username
        or account.password != password
        or account.rejected
        or not account.password
        or not account.username
    ):
        account.update_credentials(
            username=username,
            password=password,
            access_token=first_device.get("access_token"),
            refresh_token=first_device.get("refresh_token"),
            customer_id=first_device.get("customer_id"),
        )
    elif first_device.get("access_token") and not account.access_token:
        account.access_token = first_device.get("access_token")

    def _save_tokens(access_token, refresh_token, customer_id):
        try:
            updated_devices = []
            for info in entry.data.get("devices", []):
                new_info = dict(info)
                if access_token:
                    new_info["access_token"] = access_token
                if refresh_token:
                    new_info["refresh_token"] = refresh_token
                if customer_id:
                    new_info["customer_id"] = str(customer_id)
                updated_devices.append(new_info)
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, "devices": updated_devices}
            )
        except Exception as exc:
            _LOGGER.debug("保存令牌更新失败: %s", exc)

    account.add_listener(_save_tokens)

    def _unsubscribe():
        account.remove_listener(_save_tokens)
        if not account._listeners:
            accounts.pop(key, None)

    entry.async_on_unload(_unsubscribe)
    return account, username, password


async def async_setup_entry(hass: core.HomeAssistant, entry: config_entries.ConfigEntry):
    """设置配置条目。"""
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {}

    # 令牌轮换会更新 entry.data，只有选项变化时才需要重建实体
    current_options = entry.options

    async def reload_options(hass, updated):
        if current_options != updated.options:
            await hass.config_entries.async_reload(updated.entry_id)

    entry.async_on_unload(entry.add_update_listener(reload_options))

    session = async_get_clientsession(hass)
    account, username, password = _account_for_entry(hass, entry, session)

    if not username or not password:
        _LOGGER.warning("配置条目缺少账号密码，需要重新认证")
        entry.async_start_reauth(hass)

    devices = {}

    for device_info in entry.data["devices"]:
        device_id = device_info["device_id"]
        wifi_id = device_info["wifi_id"]
        refresh_token = device_info.get("refresh_token", "")
        device_type = device_info.get("device_type", "ac")
        customer_id = device_info.get("customer_id")
        home_id = device_info.get("home_id")
        product_code = device_info.get("product_code")
        partner_id = device_info.get("partner_id") or device_info.get("partnerId")
        room_name = device_info.get("room_name", "")
        display_name = device_info.get("display_name", device_id)
        access_token = device_info.get("access_token")

        _LOGGER.debug(
            f"创建设备: {device_id}, customer_id: {customer_id}, home_id: {home_id}, "
            f"product_code: {product_code}, 显示名称: {display_name}"
        )

        kwargs = dict(
            wifi_id=wifi_id,
            device_id=device_id,
            refresh_token=refresh_token,
            session=session,
            customer_id=customer_id,
            home_id=home_id,
            product_code=product_code,
            access_token=access_token,
            room_name=room_name,
            display_name=display_name,
            partner_id=partner_id,
            username=username or None,
            password=password or None,
            account=account,
        )

        if device_type == "fresh_air":
            devices[device_id] = HiSenseFreshAir(**kwargs)
        else:
            if device_type != "ac":
                _LOGGER.warning(f"未知设备类型: {device_type}，默认创建空调实例")
            devices[device_id] = HiSenseAC(**kwargs)

        devices[device_id].on_auth_failure = lambda entry=entry: entry.async_start_reauth(hass)

    # 无访问令牌时尝试用账号密码登录
    if not account.access_token:
        if not await account.refresh():
            _LOGGER.warning("登录海信爱家失败，请检查账号密码")
            if account.rejected:
                entry.async_start_reauth(hass)

    hass.data[DOMAIN][entry.entry_id]["devices"] = devices

    update_interval = entry.options.get("update_interval", 10)

    coordinator = await async_setup_coordinator(
        hass=hass,
        entry_id=entry.entry_id,
        devices=devices,
        update_interval=update_interval,
    )

    hass.data[DOMAIN][entry.entry_id]["coordinator"] = coordinator

    _LOGGER.info(f"海信爱家集成初始化完成，共 {len(devices)} 个设备")

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        _LOGGER.info("成功加载所有平台实体")
    except Exception as e:
        _LOGGER.error(f"加载平台实体失败: {e}")

    return True


async def async_unload_entry(hass: core.HomeAssistant, entry: config_entries.ConfigEntry):
    """卸载配置条目。"""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok


async def async_reload_entry(hass: core.HomeAssistant, entry: config_entries.ConfigEntry):
    """重新加载配置条目。"""
    await async_unload_entry(hass, entry)
    await async_setup_entry(hass, entry)
