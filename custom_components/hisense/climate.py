"""
海信空调气候控制实体模块

此模块实现Home Assistant的ClimateEntity，用于控制海信空调。
通过此实体，用户可以控制空调的开关、温度、模式和风速。

支持功能：
- 开关机控制
- 温度设置（16-32°C，步长1°C）
- 模式切换（制冷/制热/除湿/送风）
- 风速调节（自动/低风/中风/高风）

设备类型：
- 空调（Air Conditioner）
"""
import logging
import time
from datetime import datetime
from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature, HVACMode, HVACAction
from homeassistant.const import UnitOfTemperature, ATTR_TEMPERATURE
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import DOMAIN

# 获取日志记录器
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    """
    设置气候实体

    为每个空调设备创建气候控制实体，使用Coordinator获取数据。

    参数:
        hass: Home Assistant实例
        config_entry: 配置条目
        async_add_entities: 添加实体的回调函数
    """
    # 获取协调器和设备
    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    devices = hass.data[DOMAIN][config_entry.entry_id]["devices"]

    entities = []
    for device_id, api in devices.items():
        # 通过检查hvac_mode_lookup属性判断是否为空调设备
        if hasattr(api, 'hvac_mode_lookup'):
            entities.append(HisenseACClimate(coordinator, api, config_entry.entry_id, device_id))

    async_add_entities(entities, True)


class HisenseACClimate(CoordinatorEntity, ClimateEntity):
    """
    海信空调温控实体

    继承自CoordinatorEntity和ClimateEntity，实现空调的控制功能。
    通过协调器获取设备状态，减少API调用次数。
    """

    _attr_has_entity_name = True  # 使用实体名称翻译
    _attr_name = None  # 使用设备名称

    def __init__(self, coordinator, api, config_entry_id, device_id):
        """
        初始化空调温控实体

        参数:
            coordinator: 数据更新协调器
            api: 空调设备API实例
            config_entry_id: 配置条目ID
            device_id: 设备ID
        """
        super().__init__(coordinator)
        self._api = api
        self._config_entry_id = config_entry_id
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_climate"  # 唯一ID

        # 设置支持的特性
        self._attr_supported_features = (
            ClimateEntityFeature.TARGET_TEMPERATURE |      # 目标温度
            ClimateEntityFeature.FAN_MODE |               # 风速模式
            ClimateEntityFeature.PRESET_MODE             # 预设模式（用于定时）
        )
        
        # 定时相关属性
        self._attr_extra_state_attributes = {
            "timer_status": "off",
            "timer_hours": 0,
            "timer_option": "关闭"
        }
        
        # 定时选项列表（作为预设模式）
        self._timer_options = self._api.get_timer_options()
        self._attr_preset_modes = self._timer_options
        self._attr_preset_mode = "关闭"
        self._last_timer_cancel_time = 0

        # 设置温度范围（根据用户要求：16-32°C）
        self._attr_min_temp = 16  # 最低温度
        self._attr_max_temp = 32  # 最高温度
        self._attr_target_temperature_step = 1  # 温度步进

        # 设置温度单位
        self._attr_temperature_unit = UnitOfTemperature.CELSIUS

        # 设置支持的模式
        self._attr_hvac_modes = [HVACMode.OFF, HVACMode.COOL, HVACMode.HEAT, HVACMode.DRY, HVACMode.FAN_ONLY]

        # 设置支持的风速模式
        self._attr_fan_modes = ["自动", "低风", "中风", "高风"]
        
        # 设置实体图标
        self._attr_icon = "mdi:air-conditioner"

    @property
    def device_info(self):
        """
        返回设备信息

        返回:
            dict: 设备信息字典，用于将实体关联到设备
        """
        # 使用显示名称（房间+设备类型）
        device_name = self._api.display_name if self._api.display_name else "空调"
        return {
            "identifiers": {(DOMAIN, self._api.device_id)},
            "name": device_name,
            "manufacturer": "Hisense",
        }

    @property
    def available(self) -> bool:
        """
        返回实体是否可用

        检查设备是否在线。

        返回:
            bool: 设备在线返回True
        """
        status = self.coordinator.get_device_status(self._device_id)
        return status.get("available", True)

    @property
    def hvac_mode(self):
        """
        返回当前HVAC模式

        根据设备状态返回对应的HVAC模式。

        返回:
            HVACMode: 当前模式（关/制冷/制热/除湿/送风）
        """
        status = self.coordinator.get_device_status(self._device_id)
        if not status.get("power_on", False):
            return HVACMode.OFF

        mode = status.get("hvac_mode", "cool")
        hvac_mode_map = {
            "cool": HVACMode.COOL,
            "heat": HVACMode.HEAT,
            "dry": HVACMode.DRY,
            "fan_only": HVACMode.FAN_ONLY,
        }
        return hvac_mode_map.get(mode, HVACMode.COOL)

    @property
    def hvac_action(self):
        """
        返回当前HVAC动作状态

        根据设备状态返回对应的HVAC动作，用于控制温度仪表盘的颜色。
        颜色反应在（0-设置值）之间的进度：
        - 制冷模式：当前温度 > 目标温度时显示蓝色
        - 制热模式：当前温度 < 目标温度时显示红色
        - 温度达到目标时显示灰色

        返回:
            HVACAction: 当前动作状态（制冷/制热/除湿/送风/空闲）
        """
        status = self.coordinator.get_device_status(self._device_id)
        if not status.get("power_on", False):
            return HVACAction.OFF

        mode = status.get("hvac_mode", "off")
        current_temp = status.get("current_temperature")
        target_temp = status.get("temperature", 25)
        if current_temp is None or target_temp is None:
            return HVACAction.IDLE
        
        # 根据模式和温度关系决定动作状态
        if mode == "cool":
            # 制冷模式：当前温度 > 目标温度时显示蓝色
            if current_temp > target_temp:
                return HVACAction.COOLING
            else:
                return HVACAction.IDLE
        elif mode == "heat":
            # 制热模式：当前温度 < 目标温度时显示红色
            if current_temp < target_temp:
                return HVACAction.HEATING
            else:
                return HVACAction.IDLE
        elif mode == "dry":
            # 除湿模式始终显示绿色
            return HVACAction.DRYING
        elif mode == "fan_only":
            # 送风模式始终显示灰色
            return HVACAction.FAN
        else:
            return HVACAction.IDLE

    @property
    def current_temperature(self):
        """
        返回当前环境温度

        获取设备检测到的当前环境温度。

        返回:
            float: 当前温度值，如果未获取到则返回None
        """
        status = self.coordinator.get_device_status(self._device_id)
        return status.get("current_temperature")

    @property
    def target_temperature(self):
        """
        返回目标温度

        获取设备的当前目标温度设置。

        返回:
            float: 目标温度值
        """
        status = self.coordinator.get_device_status(self._device_id)
        return status.get("temperature", 26)

    @property
    def preset_mode(self):
        """
        返回当前预设模式（用于定时）

        获取设备的当前定时设置。

        返回:
            str: 当前定时选项（如"关闭"、"1小时"等）
        """
        # 优先使用本地刚设置的定时，避免刷新前界面回退
        local_option = self._attr_extra_state_attributes.get("timer_option", "关闭")
        if local_option != "关闭":
            return local_option

        # 取消定时后短时间内忽略尚未刷新的旧定时列表
        if time.time() - self._last_timer_cancel_time < 60:
            return "关闭"

        # 从协调器获取定时信息，与APP同步
        status = self.coordinator.get_device_status(self._device_id)
        timer_list = status.get("timer_list", [])

        if timer_list:
            # 找到最新的定时任务
            latest_timer = None
            for timer in timer_list:
                if timer.get("status") == "1":  # 1表示定时任务有效
                    latest_timer = timer
                    break

            if latest_timer:
                # 解析定时时间
                time_point = latest_timer.get("timePoint", "")
                # 计算定时小时数
                try:
                    now = datetime.now()
                    target_time = datetime.strptime(time_point, "%H:%M").replace(year=now.year, month=now.month, day=now.day)
                    if target_time < now:
                        # 如果目标时间已经过去，视为今天的定时
                        pass
                    # 计算小时差
                    hours = (target_time - now).total_seconds() / 3600
                    # 找到最接近的定时选项
                    closest_option = None
                    min_diff = float('inf')
                    for option in self._timer_options:
                        if option == "关闭":
                            continue
                        option_hours = float(option.replace("小时", ""))
                        diff = abs(option_hours - hours)
                        if diff < min_diff:
                            min_diff = diff
                            closest_option = option
                    if closest_option:
                        return closest_option
                except (ValueError, TypeError):
                    _LOGGER.debug(f"解析定时时间失败: {time_point}")

        # 没有定时任务，返回"关闭"
        return "关闭"

    @property
    def fan_mode(self):
        """
        返回当前风速模式（中文）

        获取设备的当前风速设置，并转换为中文显示。

        返回:
            str: 风速模式（自动/低风/中风/高风）
        """
        status = self.coordinator.get_device_status(self._device_id)
        fan_mode = status.get("fan_mode", "auto")
        fan_mode_map = {
            "auto": "自动",
            "low": "低风",
            "medium": "中风",
            "high": "高风",
        }
        return fan_mode_map.get(fan_mode, "自动")

    async def async_set_hvac_mode(self, hvac_mode):
        """
        设置HVAC模式

        切换空调的运行模式。

        参数:
            hvac_mode: HVAC模式（关/制冷/制热/除湿/送风/自动）
        """
        # 当设备状态改变时，取消定时任务
        await self.async_cancel_timer()
        
        success = False
        if hvac_mode == HVACMode.OFF:
            success = await self._api.turn_off()
        else:
            mode_map = {
                HVACMode.COOL: "cool",
                HVACMode.HEAT: "heat",
                HVACMode.DRY: "dry",
                HVACMode.FAN_ONLY: "fan_only",
            }
            mode = mode_map.get(hvac_mode, "cool")

            # 如果当前是关机状态，先开机
            status = self.coordinator.get_device_status(self._device_id)
            if not status.get("power_on", False):
                success = await self._api.turn_on()
                if not success:
                    _LOGGER.error("开机失败，无法设置模式")
                    raise HomeAssistantError("开启空调失败，无法设置模式")

            success = await self._api.set_hvac_mode(mode)

        # 由于我们现在有了本地状态管理和状态变化通知，不需要手动刷新
        # 操作成功后，本地状态会立即更新并通知协调器
        # 但为了确保界面立即更新，我们调用 async_write_ha_state()
        if success:
            self.async_write_ha_state()
        else:
            raise HomeAssistantError(f"设置空调模式失败: {hvac_mode}")

    async def async_set_temperature(self, **kwargs):
        """
        设置目标温度

        参数:
            **kwargs: 包含temperature参数
        """
        # 当设备状态改变时，取消定时任务
        await self.async_cancel_timer()
        
        temperature = kwargs.get(ATTR_TEMPERATURE)
        if temperature is not None:
            success = await self._api.set_temperature(int(temperature))
            # 由于我们现在有了本地状态管理和状态变化通知，不需要等待API响应
            # 操作成功后，本地状态会立即更新并通知协调器
            # 但为了确保界面立即更新，我们调用 async_write_ha_state()
            if success:
                _LOGGER.debug(f"设置温度成功: {temperature}°C")
                self.async_write_ha_state()
            else:
                raise HomeAssistantError(f"设置温度失败: {temperature}°C")

    async def async_set_fan_mode(self, fan_mode):
        """
        设置风速模式

        将风速模式名称映射到对应的API值。

        参数:
            fan_mode: 风速模式（自动/低风/中风/高风）
        """
        # 当设备状态改变时，取消定时任务
        await self.async_cancel_timer()
        
        fan_mode_map = {
            "自动": "auto",
            "低风": "low",
            "中风": "medium",
            "高风": "high",
        }
        fan_speed = fan_mode_map.get(fan_mode, "auto")
        success = await self._api.set_fan_mode(fan_speed)
        # 由于我们现在有了本地状态管理和状态变化通知，不需要等待API响应
        # 操作成功后，本地状态会立即更新并通知协调器
        # 但为了确保界面立即更新，我们调用 async_write_ha_state()
        if success:
            _LOGGER.debug(f"设置风速成功: {fan_mode}")
            self.async_write_ha_state()
        else:
            raise HomeAssistantError(f"设置风速失败: {fan_mode}")

    async def async_turn_on(self):
        """
        开启空调

        开启设备电源。
        """
        # 当设备状态改变时，取消定时任务
        await self.async_cancel_timer()
        
        success = await self._api.turn_on()
        # 由于我们现在有了本地状态管理和状态变化通知，不需要手动刷新
        # 操作成功后，本地状态会立即更新并通知协调器
        # 但为了确保界面立即更新，我们调用 async_write_ha_state()
        if success:
            self.async_write_ha_state()
        else:
            raise HomeAssistantError("开启空调失败")

    async def async_turn_off(self):
        """
        关闭空调

        关闭设备电源。
        """
        # 当设备状态改变时，取消定时任务
        await self.async_cancel_timer()
        
        success = await self._api.turn_off()
        # 由于我们现在有了本地状态管理和状态变化通知，不需要手动刷新
        # 操作成功后，本地状态会立即更新并通知协调器
        # 但为了确保界面立即更新，我们调用 async_write_ha_state()
        if success:
            self.async_write_ha_state()
        else:
            raise HomeAssistantError("关闭空调失败")

    async def async_set_preset_mode(self, preset_mode: str):
        """
        设置预设模式（用于定时）

        参数:
            preset_mode: 定时选项（如 "0.5小时", "1小时", "关闭"）
        """
        if preset_mode == "关闭":
            # 取消定时
            success = await self.async_cancel_timer(force=True)
            if not success:
                raise HomeAssistantError("取消定时失败")
            self._attr_extra_state_attributes.update({"timer_option": "关闭"})
            self._attr_preset_mode = "关闭"
            self.async_write_ha_state()
        else:
            # 解析小时数
            hours_str = preset_mode.replace("小时", "")
            try:
                hours = float(hours_str)
            except ValueError as err:
                _LOGGER.error(f"无效的定时选项: {preset_mode}")
                raise HomeAssistantError(f"无效的定时选项: {preset_mode}") from err

            # 检查当前设备状态，自动确定定时动作
            status = self.coordinator.get_device_status(self._device_id)
            current_power = status.get("power_on", False)
            # 根据设备状态自动确定动作：开机->定时关机，关机->定时开机
            action = "off" if current_power else "on"

            success = await self._api.start_countdown_timer(hours, action)
            if success:
                # 更新本地状态，立即反馈到界面
                self._attr_extra_state_attributes.update({
                    "timer_status": "on",
                    "timer_hours": hours,
                    "timer_option": preset_mode
                })
                self._attr_preset_mode = preset_mode
                self.async_write_ha_state()
                _LOGGER.debug(f"设置定时成功: {preset_mode}")
            else:
                _LOGGER.error(f"设置定时失败: {preset_mode}")
                raise HomeAssistantError(f"设置定时失败: {preset_mode}")
        # 定时设置不需要立即刷新设备状态，因为定时是通过云端API设置的
        # 设备状态中不包含定时信息，刷新会导致定时状态丢失

    async def async_set_timer(self, hours: float, action: str = None):
        """
        设置定时任务（保留原方法以兼容旧调用）

        参数:
            hours: 定时时间（小时）
            action: 动作类型（on/off），为None时自动根据设备状态确定
        """
        # 如果action为None，根据设备状态自动确定
        if action is None:
            status = self.coordinator.get_device_status(self._device_id)
            current_power = status.get("power_on", False)
            # 根据设备状态自动确定动作：开机->定时关机，关机->定时开机
            action = "off" if current_power else "on"
        
        success = await self._api.start_countdown_timer(hours, action)
        if success:
            # 找到对应的选项
            option = f"{hours}小时" if hours == int(hours) else f"{hours}小时"
            self._attr_extra_state_attributes.update({
                "timer_status": "on",
                "timer_hours": hours,
                "timer_option": option
            })
            self.async_write_ha_state()
            _LOGGER.debug(f"设置定时成功: {hours}小时")
        else:
            _LOGGER.error(f"设置定时失败: {hours}小时")
            raise HomeAssistantError(f"设置定时失败: {hours}小时")
        # 定时设置不需要立即刷新设备状态，因为定时是通过云端API设置的
        # 设备状态中不包含定时信息，刷新会导致定时状态丢失

    def _has_active_timer(self) -> bool:
        """判断当前是否可能存在需要取消的定时任务。"""
        if self._attr_extra_state_attributes.get("timer_option", "关闭") != "关闭":
            return True
        # 刚取消过定时，忽略轮询尚未刷新的旧定时列表
        if time.time() - self._last_timer_cancel_time < 60:
            return False
        status = self.coordinator.get_device_status(self._device_id)
        timer_list = status.get("timer_list") or []
        return any(timer.get("status") == "1" for timer in timer_list)

    async def async_cancel_timer(self, force: bool = False):
        """
        取消定时任务

        参数:
            force: 为 True 时即使本地未检测到定时也强制调用云端取消
        """
        if not force and not self._has_active_timer():
            self._attr_extra_state_attributes.update({
                "timer_status": "off",
                "timer_hours": 0,
                "timer_option": "关闭"
            })
            self._attr_preset_mode = "关闭"
            return True

        success = await self._api.cancel_countdown_timer()
        if success:
            self._last_timer_cancel_time = time.time()
            self._attr_extra_state_attributes.update({
                "timer_status": "off",
                "timer_hours": 0,
                "timer_option": "关闭"
            })
            self._attr_preset_mode = "关闭"
            _LOGGER.debug("取消定时成功")
        else:
            _LOGGER.error("取消定时失败")
        # 取消定时不需要立即刷新设备状态，因为定时是通过云端API设置的
        # 设备状态中不包含定时信息，刷新会导致定时状态丢失
        return success
