"""
海信爱家配置流程模块

此模块实现Home Assistant的配置流程，用于引导用户完成集成配置。
通过配置流程，用户可以：
- 输入海信爱家账号和密码
- 选择要添加设备的家庭
- 选择要添加到Home Assistant的设备

配置步骤：
1. 用户登录：输入账号密码
2. 家庭选择：选择设备所在的家庭
3. 设备选择：选择要添加的设备
"""
import logging
import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import config_validation as cv
from .const import DOMAIN, CONF_USERNAME, CONF_PASSWORD
from .api import HiSenseLogin, HiSenseAC, HiSenseFreshAir
from .options_flow import async_get_options_flow

# 获取日志记录器
_LOGGER = logging.getLogger(__name__)


class HisenseACConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """
    海信爱家配置流程类

    继承自Home Assistant的ConfigFlow基类，实现配置流程的各个步骤。
    处理用户登录、家庭选择和设备选择的逻辑。
    """

    VERSION = 1  # 配置版本
    CONNECTION_CLASS = config_entries.CONN_CLASS_LOCAL_POLL  # 连接类型

    def __init__(self):
        """
        初始化配置流程

        初始化配置流程中使用的变量。
        """
        self._home_id_list = None  # 家庭ID列表
        self._access_token = None  # 访问令牌
        self._refresh_token = None  # 刷新令牌
        self._home_id = None  # 选中的家庭ID
        self._all_devices = None  # 所有设备信息
        self._customer_id = None  # 客户ID
        self._username = None
        self._password = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """
        获取选项流程

        返回选项流程处理器，允许用户配置更新间隔等选项。

        参数:
            config_entry: 配置条目

        返回:
            HisenseOptionsFlowHandler: 选项流程处理器
        """
        return async_get_options_flow(config_entry)

    async def async_step_user(self, user_input=None):
        """
        用户登录步骤

        第一步：引导用户输入海信爱家账号和密码。
        验证登录信息，获取访问令牌。

        参数:
            user_input: 用户输入的数据

        返回:
            配置表单或下一步
        """
        errors = {}

        if user_input is not None:
            # 获取HTTP会话
            session = async_get_clientsession(self.hass)
            hisense_login = HiSenseLogin(session=session)

            try:
                # 尝试登录
                _LOGGER.debug("尝试登录海信爱家账号")
                login_result = await hisense_login.login(
                    user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
                )
                if login_result is None:
                    # 登录失败
                    errors["base"] = "invalid_auth"
                    return self.async_show_form(
                        step_id="user",
                        data_schema=vol.Schema(
                            {
                                vol.Required(CONF_USERNAME, description="账号"): str,
                                vol.Required(CONF_PASSWORD, description="密码"): str,
                            }
                        ),
                        errors=errors,
                    )

                # 登录成功，保存令牌信息
                access_token, refresh_token, customer_id = login_result
                _LOGGER.debug("登录成功，获取家庭列表")
                self._home_id_list = await hisense_login.get_home_id_list(
                    access_token, customer_id=customer_id
                )
                if not self._home_id_list:
                    errors["base"] = "cannot_connect"
                    return self.async_show_form(
                        step_id="user",
                        data_schema=vol.Schema(
                            {
                                vol.Required(CONF_USERNAME, description="账号"): str,
                                vol.Required(CONF_PASSWORD, description="密码"): str,
                            }
                        ),
                        errors=errors,
                    )
                self._access_token = access_token
                self._refresh_token = refresh_token
                self._customer_id = customer_id
                self._username = user_input[CONF_USERNAME]
                self._password = user_input[CONF_PASSWORD]

                # 进入家庭选择步骤
                return await self.async_step_home()
            except (aiohttp.ClientError, TimeoutError) as e:
                _LOGGER.error(f"连接海信服务器失败: {str(e)}")
                errors["base"] = "cannot_connect"
                return self.async_show_form(
                    step_id="user",
                    data_schema=vol.Schema(
                        {
                            vol.Required(CONF_USERNAME, description="账号"): str,
                            vol.Required(CONF_PASSWORD, description="密码"): str,
                        }
                    ),
                    errors=errors,
                )
            except Exception as e:
                _LOGGER.error(f"登录失败: {str(e)}")
                errors["base"] = "invalid_auth"
                return self.async_show_form(
                    step_id="user",
                    data_schema=vol.Schema(
                        {
                            vol.Required(CONF_USERNAME, description="账号"): str,
                            vol.Required(CONF_PASSWORD, description="密码"): str,
                        }
                    ),
                    errors=errors,
                )

        # 显示登录表单
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, description="账号"): str,
                    vol.Required(CONF_PASSWORD, description="密码"): str,
                }
            ),
            errors=errors,
        )

    async def async_step_home(self, user_input=None):
        """
        家庭选择步骤

        第二步：引导用户选择要添加设备的家庭。
        获取并显示用户的家庭列表，让用户选择。

        参数:
            user_input: 用户输入的数据

        返回:
            配置表单或下一步
        """
        errors = {}

        if user_input is not None:
            self._home_id = user_input["home_id"]

            # 检查 customer_id 是否已获取
            if not self._customer_id:
                _LOGGER.error("customer_id 未获取，无法获取设备列表")
                errors["base"] = "customer_id_missing"
                return self.async_show_form(
                    step_id="home",
                    data_schema=vol.Schema(
                        {vol.Required("home_id", description="家庭"): vol.In(self._home_id_list)}
                    ),
                    errors=errors,
                )

            # 使用 customer_id 获取设备列表
            session = async_get_clientsession(self.hass)
            hisense_login = HiSenseLogin(session=session)

            try:
                _LOGGER.debug(f"获取家庭 {self._home_id} 的设备列表")
                self._all_devices = await hisense_login.get_all_devices(
                    self._access_token, self._home_id,
                    customer_id=self._customer_id
                )

                if not self._all_devices or (not self._all_devices.get("ac") and not self._all_devices.get("fresh_air")):
                    errors["base"] = "no_devices"
                    return self.async_show_form(
                        step_id="home",
                        data_schema=vol.Schema(
                            {vol.Required("home_id", description="家庭"): vol.In(self._home_id_list)}
                        ),
                        errors=errors,
                    )

                # 进入设备选择步骤
                return await self.async_step_device()
            except Exception as e:
                _LOGGER.error(f"获取设备列表失败: {str(e)}")
                errors["base"] = "device_list_failed"
                return self.async_show_form(
                    step_id="home",
                    data_schema=vol.Schema(
                        {vol.Required("home_id", description="家庭"): vol.In(self._home_id_list)}
                    ),
                    errors=errors,
                )

        # 显示家庭选择表单
        return self.async_show_form(
            step_id="home",
            data_schema=vol.Schema(
                {vol.Required("home_id", description="家庭"): vol.In(self._home_id_list)}
            ),
            errors=errors,
        )

    async def async_step_device(self, user_input=None):
        """
        设备选择步骤

        第三步：引导用户选择要添加到Home Assistant的设备。
        显示所有可用的空调和新风设备，让用户选择。

        参数:
            user_input: 用户输入的数据

        返回:
            配置表单或创建配置条目
        """
        if user_input is not None:
            ac_device_ids = user_input.get("ac_device_ids", [])
            fresh_air_device_ids = user_input.get("fresh_air_device_ids", [])

            # 检查是否选择了设备
            if not ac_device_ids and not fresh_air_device_ids:
                return self.async_show_form(
                    step_id="device",
                    data_schema=self._get_device_schema(),
                    errors={"base": "no_devices_selected"},
                )

            devices = []

            # 从所有设备信息中获取 customer_id（所有设备共享同一个 customer_id）
            customer_id = self._all_devices.get("customer_id")
            _LOGGER.debug(f"使用 customer_id: {customer_id}")

            # 处理选中的空调设备
            for device_id in ac_device_ids:
                device_data = self._all_devices["ac"][device_id]
                # 从设备信息中获取 product_code 和显示名称
                device_product_code = device_data.get("productCode")
                room_name = device_data.get("roomName", "")
                display_name = device_data.get("displayName", device_id)
                _LOGGER.debug(f"空调设备 {device_id} 的 product_code: {device_product_code}, 显示名称: {display_name}")
                devices.append({
                    "device_id": device_id,
                    "wifi_id": device_data["wifiId"],
                    "refresh_token": self._refresh_token,
                    "access_token": self._access_token,
                    "device_type": "ac",
                    "customer_id": customer_id,  # 使用统一的 customer_id
                    "home_id": self._home_id,  # 使用用户选择的家庭ID
                    "product_code": device_product_code,  # 从设备信息中获取
                    "partner_id": device_data.get("partnerId"),
                    "room_name": room_name,  # 房间名称
                    "display_name": display_name  # 显示名称（房间+设备）
                })

            # 处理选中的新风设备
            for device_id in fresh_air_device_ids:
                device_data = self._all_devices["fresh_air"][device_id]
                # 从设备信息中获取 product_code 和显示名称
                device_product_code = device_data.get("productCode")
                room_name = device_data.get("roomName", "")
                display_name = device_data.get("displayName", device_id)
                _LOGGER.debug(f"新风设备 {device_id} 的 product_code: {device_product_code}, 显示名称: {display_name}")
                devices.append({
                    "device_id": device_id,
                    "wifi_id": device_data["wifiId"],
                    "refresh_token": self._refresh_token,
                    "access_token": self._access_token,
                    "device_type": "fresh_air",
                    "customer_id": customer_id,  # 使用统一的 customer_id
                    "home_id": self._home_id,  # 使用用户选择的家庭ID
                    "product_code": device_product_code,  # 从设备信息中获取
                    "partner_id": device_data.get("partnerId"),
                    "room_name": room_name,  # 房间名称
                    "display_name": display_name  # 显示名称（房间+设备）
                })

            # 创建配置条目
            return self.async_create_entry(
                title="海信爱家",
                data={
                    "devices": devices,
                    CONF_USERNAME: self._username,
                    CONF_PASSWORD: self._password,
                },
            )

        # 显示设备选择表单
        return self.async_show_form(
            step_id="device",
            data_schema=self._get_device_schema(),
        )

    async def async_step_reauth(self, entry_data):
        """凭证失效后重新认证。"""
        self._username = entry_data.get(CONF_USERNAME, "")
        return await self.async_step_reauth_confirm()

    async def _async_match_reauth_devices(
        self, login, devices, access_token, refresh_token, customer_id
    ):
        """确认新账号下仍包含已配置的设备，并刷新所有令牌。"""
        home_ids = {
            str(device["home_id"])
            for device in devices
            if device.get("home_id")
        }
        if any(not device.get("home_id") for device in devices):
            homes = await login.get_home_id_list(access_token, customer_id=customer_id)
            if not homes:
                raise ValueError("获取家庭列表失败")
            home_ids.update(str(home_id) for home_id in homes)
        if not home_ids:
            homes = await login.get_home_id_list(access_token, customer_id=customer_id)
            if not homes:
                raise ValueError("获取家庭列表失败")
            home_ids.update(str(home_id) for home_id in homes)

        visible = {}
        for home_id in sorted(home_ids):
            found = await login.get_all_devices(
                access_token, home_id, refresh_token, customer_id
            )
            if not found:
                raise ValueError("获取设备列表失败")
            for group in ("ac", "fresh_air"):
                for device_id, info in (found.get(group) or {}).items():
                    visible[str(device_id)] = (str(home_id), info)

        matched = []
        for device in devices:
            device_id = str(device.get("device_id"))
            match = visible.get(device_id)
            if not match:
                return []
            home_id, info = match
            updated = {
                **device,
                "home_id": home_id,
                "access_token": access_token,
                "refresh_token": refresh_token,
                "customer_id": str(customer_id),
            }
            if info.get("partnerId"):
                updated["partner_id"] = info["partnerId"]
            if info.get("productCode"):
                updated["product_code"] = info["productCode"]
            if info.get("wifiId"):
                updated["wifi_id"] = info["wifiId"]
            matched.append(updated)
        return matched

    async def async_step_reauth_confirm(self, user_input=None):
        """收集新凭证并更新配置条目。"""
        errors = {}
        if hasattr(self, "_get_reauth_entry"):
            entry = self._get_reauth_entry()
        else:
            entry_id = self.context.get("entry_id")
            entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None:
            return self.async_abort(reason="reauth_successful")
        if user_input is not None:
            session = async_get_clientsession(self.hass)
            login = HiSenseLogin(session=session)
            try:
                result = await login.login(
                    user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
                )
                if not result:
                    errors["base"] = "invalid_auth"
                else:
                    access_token, refresh_token, customer_id = result
                    updated_devices = await self._async_match_reauth_devices(
                        login,
                        entry.data.get("devices", []),
                        access_token,
                        refresh_token,
                        customer_id,
                    )
                    if not updated_devices:
                        errors["base"] = "wrong_account"
                    else:
                        return self.async_update_reload_and_abort(
                            entry,
                            data_updates={
                                "devices": updated_devices,
                                CONF_USERNAME: user_input[CONF_USERNAME],
                                CONF_PASSWORD: user_input[CONF_PASSWORD],
                            },
                        )
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                _LOGGER.error(f"重新认证失败: {err}")
                errors["base"] = "cannot_connect"
            except Exception as err:
                _LOGGER.error(f"重新认证失败: {err}")
                errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_USERNAME, default=self._username or entry.data.get(CONF_USERNAME, "")
                    ): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )

    def _get_device_schema(self):
        """获取设备选择表单的schema"""
        # 获取空调和新风设备列表
        ac_devices = self._all_devices.get("ac", {})
        fresh_air_devices = self._all_devices.get("fresh_air", {})

        # 构建设备选择表单，使用字典格式显示有意义的名称
        data_schema_fields = {}

        if ac_devices:
            # 创建空调设备选择字典 {device_id: display_name}
            ac_options = {}
            for device_id, device_info in ac_devices.items():
                display_name = device_info.get("displayName", device_id)
                ac_options[device_id] = display_name

            data_schema_fields[vol.Optional("ac_device_ids", description="空调设备")] = cv.multi_select(ac_options)

        if fresh_air_devices:
            # 创建新风设备选择字典 {device_id: display_name}
            fresh_air_options = {}
            for device_id, device_info in fresh_air_devices.items():
                display_name = device_info.get("displayName", device_id)
                fresh_air_options[device_id] = display_name

            data_schema_fields[vol.Optional("fresh_air_device_ids", description="新风设备")] = cv.multi_select(fresh_air_options)

        return vol.Schema(data_schema_fields)
