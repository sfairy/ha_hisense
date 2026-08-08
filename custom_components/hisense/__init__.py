"""
海信爱家集成的主入口模块

此模块负责初始化和配置海信爱家设备集成，是Home Assistant加载集成时的入口点。

主要功能：
- 设置配置条目
- 创建设备实例（空调和新风系统）
- 初始化数据更新协调器
- 注册Home Assistant服务
- 加载各平台实体（climate、button、fan、binary_sensor）

支持的设备类型：
- 空调（AC）：支持温度控制、模式切换、风速调节
- 新风系统（Fresh Air）：支持开关、风速调节、模式切换
"""
from homeassistant import config_entries, core
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from .const import DOMAIN
from .api import HiSenseAC, HiSenseFreshAir
from .coordinator import async_setup_coordinator

# 获取日志记录器
import logging
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: core.HomeAssistant, entry: config_entries.ConfigEntry):
    """
    设置配置条目

    当用户在Home Assistant中添加集成时调用此函数。
    创建设备实例、初始化协调器、注册服务并加载各平台实体。

    参数:
        hass: Home Assistant核心实例
        entry: 配置条目，包含用户输入的设备信息

    返回:
        bool: 设置成功返回True
    """
    # 初始化域数据存储
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {}

    # 获取HTTP会话
    session = async_get_clientsession(hass)

    # 创建设备实例字典
    devices = {}

    # 根据配置流程中选择的设备创建设备实例
    for device_info in entry.data["devices"]:
        device_id = device_info["device_id"]
        wifi_id = device_info["wifi_id"]
        refresh_token = device_info["refresh_token"]
        device_type = device_info.get("device_type", "ac")
        customer_id = device_info.get("customer_id")  # 客户ID
        home_id = device_info.get("home_id")  # 家庭ID
        product_code = device_info.get("product_code")  # 产品代码
        room_name = device_info.get("room_name", "")  # 房间名称
        display_name = device_info.get("display_name", device_id)  # 显示名称

        _LOGGER.debug(f"创建设备: {device_id}, customer_id: {customer_id}, home_id: {home_id}, product_code: {product_code}, 显示名称: {display_name}")

        # 根据设备类型创建相应的设备实例
        if device_type == "ac":
            # 创建空调设备实例
            devices[device_id] = HiSenseAC(
                wifi_id=wifi_id,
                device_id=device_id,
                refresh_token=refresh_token,
                session=session,
                customer_id=customer_id,
                home_id=home_id,
                product_code=product_code,
                room_name=room_name,
                display_name=display_name
            )
            # 刷新访问令牌
            await devices[device_id].refresh()
        elif device_type == "fresh_air":
            # 创建新风系统设备实例
            devices[device_id] = HiSenseFreshAir(
                wifi_id=wifi_id,
                device_id=device_id,
                refresh_token=refresh_token,
                session=session,
                customer_id=customer_id,
                home_id=home_id,
                product_code=product_code,
                room_name=room_name,
                display_name=display_name
            )
            # 刷新访问令牌
            await devices[device_id].refresh()
        else:
            # 未知设备类型，默认创建空调实例
            _LOGGER.warning(f"未知设备类型: {device_type}，默认创建空调实例")
            devices[device_id] = HiSenseAC(
                wifi_id=wifi_id,
                device_id=device_id,
                refresh_token=refresh_token,
                session=session,
                customer_id=customer_id,
                home_id=home_id,
                product_code=product_code,
                room_name=room_name,
                display_name=display_name
            )
            # 刷新访问令牌
            await devices[device_id].refresh()

    # 保存设备实例到hass.data
    hass.data[DOMAIN][entry.entry_id]["devices"] = devices

    # 获取更新间隔配置（如果有）
    update_interval = entry.options.get("update_interval", 10)

    # 初始化数据更新协调器
    coordinator = await async_setup_coordinator(
        hass=hass,
        entry_id=entry.entry_id,
        devices=devices,
        update_interval=update_interval,
    )

    # 保存协调器到hass.data
    hass.data[DOMAIN][entry.entry_id]["coordinator"] = coordinator

    _LOGGER.info(f"海信爱家集成初始化完成，共 {len(devices)} 个设备")

    # 加载各平台实体
    # climate: 空调温控实体
    # button: 按钮实体（强制更新、刷新令牌）
    # fan: 新风系统风扇实体
    # sensor: 故障传感器实体和定时信息实体
    # select: 定时控制实体
    try:
        await hass.config_entries.async_forward_entry_setups(entry, ["climate", "button", "fan", "select", "sensor"])
        _LOGGER.info("成功加载所有平台实体")
    except Exception as e:
        _LOGGER.error(f"加载平台实体失败: {e}")

    return True


async def async_unload_entry(hass: core.HomeAssistant, entry: config_entries.ConfigEntry):
    """
    卸载配置条目

    当用户删除集成时调用此函数，清理资源。

    参数:
        hass: Home Assistant核心实例
        entry: 要卸载的配置条目

    返回:
        bool: 卸载成功返回True
    """
    unload_ok = await hass.config_entries.async_unload_platforms(entry, ["climate", "button", "fan", "select", "sensor"])

    if unload_ok:
        # 清理数据
        hass.data[DOMAIN].pop(entry.entry_id, None)

    return unload_ok


async def async_reload_entry(hass: core.HomeAssistant, entry: config_entries.ConfigEntry):
    """
    重新加载配置条目

    当配置选项更新时调用此函数。
    先卸载再重新设置，以应用新的配置。

    参数:
        hass: Home Assistant核心实例
        entry: 配置条目
    """
    await async_unload_entry(hass, entry)
    await async_setup_entry(hass, entry)
