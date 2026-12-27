"""
海信空调气候控制实体模块

实现 Home Assistant ClimateEntity，控制海信空调的开关、温度、模式、风速与摆风。
同时保留云端定时设置（预设模式）。
"""
import asyncio
import logging
import time
from datetime import datetime

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
    SWING_OFF,
    SWING_ON,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    """为每个空调设备创建气候实体。"""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    devices = hass.data[DOMAIN][config_entry.entry_id]["devices"]

    entities = []
    for device_id, api in devices.items():
        if hasattr(api, "hvac_mode_lookup"):
            entities.append(
                HisenseACClimate(coordinator, api, config_entry.entry_id, device_id)
            )

    async_add_entities(entities, True)


class HisenseACClimate(CoordinatorEntity, ClimateEntity):
    """海信空调温控实体。"""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_target_temperature_step = 1
    _attr_icon = "mdi:air-conditioner"
    if hasattr(ClimateEntity, "native_temperature_unit"):
        _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    else:
        _attr_temperature_unit = UnitOfTemperature.CELSIUS

    _HVAC_MODE_MAP = {
        "cool": HVACMode.COOL,
        "heat": HVACMode.HEAT,
        "dry": HVACMode.DRY,
        "fan_only": HVACMode.FAN_ONLY,
        "auto": HVACMode.AUTO,
    }
    _FAN_TO_HA = {
        "auto": "自动",
        "diffuse": "柔风",
        "low": "低风",
        "medium": "中风",
        "high": "高风",
    }
    _FAN_TO_API = {value: key for key, value in _FAN_TO_HA.items()}

    def __init__(self, coordinator, api, config_entry_id, device_id):
        super().__init__(coordinator)
        self._api = api
        self._config_entry_id = config_entry_id
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_climate"

        self._enable_turn_on_off_backwards_compatibility = False

        self._attr_extra_state_attributes = {
            "timer_status": "off",
            "timer_hours": 0,
            "timer_option": "关闭",
        }

        self._timer_options = self._api.get_timer_options()
        self._attr_preset_modes = self._timer_options
        self._attr_preset_mode = "关闭"
        self._last_timer_cancel_time = 0

        self._attr_min_temp = 16
        self._attr_max_temp = 32

        self._attr_hvac_modes = [
            HVACMode.OFF,
            HVACMode.COOL,
            HVACMode.HEAT,
            HVACMode.DRY,
            HVACMode.FAN_ONLY,
            HVACMode.AUTO,
        ]
        self._attr_fan_modes = ["自动", "柔风", "低风", "中风", "高风"]
        self._attr_swing_modes = [SWING_OFF, SWING_ON]

    @property
    def device_info(self):
        device_name = self._api.display_name if self._api.display_name else "空调"
        return {
            "identifiers": {(DOMAIN, self._api.device_id)},
            "name": device_name,
            "manufacturer": "Hisense",
        }

    @property
    def available(self) -> bool:
        status = self.coordinator.get_device_status(self._device_id)
        return status.get("available", True)

    @property
    def supported_features(self):
        features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.PRESET_MODE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )
        status = self.coordinator.get_device_status(self._device_id)
        if (
            status.get("fan_mode_id") is not None
            or status.get("auto_wind") is not None
        ):
            features |= ClimateEntityFeature.FAN_MODE
        if status.get("left_right_wind_full_control") is not None:
            features |= ClimateEntityFeature.SWING_MODE
        return features

    @property
    def min_temp(self):
        return float(getattr(self._api, "climate_min_temp", 16))

    @property
    def max_temp(self):
        return float(getattr(self._api, "climate_max_temp", 32))

    @property
    def hvac_mode(self):
        status = self.coordinator.get_device_status(self._device_id)
        if not status.get("power_on", False):
            return HVACMode.OFF
        mode = status.get("hvac_mode", "cool")
        return self._HVAC_MODE_MAP.get(mode, HVACMode.COOL)

    @property
    def hvac_action(self):
        status = self.coordinator.get_device_status(self._device_id)
        if not status.get("power_on", False):
            return HVACAction.OFF

        mode = status.get("hvac_mode", "off")
        current_temp = status.get("current_temperature")
        target_temp = status.get("temperature", 25)
        if mode == "dry":
            return HVACAction.DRYING
        if mode == "fan_only":
            return HVACAction.FAN
        if current_temp is None or target_temp is None:
            return HVACAction.IDLE
        if mode == "cool":
            return HVACAction.COOLING if current_temp > target_temp else HVACAction.IDLE
        if mode == "heat":
            return HVACAction.HEATING if current_temp < target_temp else HVACAction.IDLE
        return HVACAction.IDLE

    @property
    def current_temperature(self):
        status = self.coordinator.get_device_status(self._device_id)
        return status.get("current_temperature")

    @property
    def target_temperature(self):
        status = self.coordinator.get_device_status(self._device_id)
        return status.get("temperature", 26)

    @property
    def preset_mode(self):
        local_option = self._attr_extra_state_attributes.get("timer_option", "关闭")
        if local_option != "关闭":
            return local_option
        if time.time() - self._last_timer_cancel_time < 60:
            return "关闭"

        status = self.coordinator.get_device_status(self._device_id)
        timer_list = status.get("timer_list", [])
        if timer_list:
            latest_timer = None
            for timer in timer_list:
                if timer.get("status") == "1":
                    latest_timer = timer
                    break
            if latest_timer:
                time_point = latest_timer.get("timePoint", "")
                try:
                    now = datetime.now()
                    target_time = datetime.strptime(time_point, "%H:%M").replace(
                        year=now.year, month=now.month, day=now.day
                    )
                    hours = (target_time - now).total_seconds() / 3600
                    closest_option = None
                    min_diff = float("inf")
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
        return "关闭"

    @property
    def fan_mode(self):
        status = self.coordinator.get_device_status(self._device_id)
        if status.get("auto_wind"):
            return "自动"
        return self._FAN_TO_HA.get(status.get("fan_mode", "auto"), "自动")

    @property
    def swing_mode(self):
        status = self.coordinator.get_device_status(self._device_id)
        enabled = status.get("left_right_wind_full_control")
        if enabled is None:
            return None
        return SWING_ON if enabled else SWING_OFF

    def _after_command(self):
        """立即刷新界面并安排设备状态回读。"""
        update = getattr(self.coordinator, "async_update_from_client", None)
        if update:
            update(self._device_id)
        self.async_write_ha_state()

    async def async_set_hvac_mode(self, hvac_mode):
        await self.async_cancel_timer()

        if hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
            return

        mode_map = {
            HVACMode.COOL: "cool",
            HVACMode.HEAT: "heat",
            HVACMode.DRY: "dry",
            HVACMode.FAN_ONLY: "fan_only",
            HVACMode.AUTO: "auto",
        }
        mode = mode_map.get(hvac_mode)
        if mode is None:
            raise HomeAssistantError(f"不支持的空调模式: {hvac_mode}")

        success = False
        status = self.coordinator.get_device_status(self._device_id)
        if not status.get("power_on", False):
            success = await self._api.turn_on()
            if not success:
                raise HomeAssistantError("开启空调失败，无法设置模式")
            # 与 HisenseHA 保持一致：开机后等待设备就绪再切换模式
            await asyncio.sleep(4)
            if status.get("hvac_mode") == mode:
                self._after_command()
                return

        success = await self._api.set_hvac_mode(mode)
        if success:
            self._after_command()
        else:
            raise HomeAssistantError(f"设置空调模式失败: {hvac_mode}")

    async def async_set_temperature(self, **kwargs):
        await self.async_cancel_timer()
        status = self.coordinator.get_device_status(self._device_id)
        if not status.get("power_on", False):
            raise HomeAssistantError("空调关机状态下不能设置温度")
        if self.hvac_mode == HVACMode.FAN_ONLY:
            raise HomeAssistantError("送风模式下不能设置温度")

        temperature = kwargs.get(ATTR_TEMPERATURE)
        if temperature is not None:
            if not self.min_temp <= temperature <= self.max_temp:
                raise HomeAssistantError("温度超出允许范围")
            success = await self._api.set_temperature(int(temperature))
            if success:
                _LOGGER.debug(f"设置温度成功: {temperature}°C")
                self._after_command()
            else:
                raise HomeAssistantError(f"设置温度失败: {temperature}°C")

    async def async_set_fan_mode(self, fan_mode):
        await self.async_cancel_timer()
        if fan_mode not in (self._attr_fan_modes or ()):
            raise HomeAssistantError(f"不支持的风速模式: {fan_mode}")
        fan_speed = self._FAN_TO_API.get(fan_mode, "auto")
        success = await self._api.set_fan_mode(fan_speed)
        if success:
            _LOGGER.debug(f"设置风速成功: {fan_mode}")
            self._after_command()
        else:
            raise HomeAssistantError(f"设置风速失败: {fan_mode}")

    async def async_set_swing_mode(self, swing_mode):
        if swing_mode not in (self._attr_swing_modes or ()):
            raise HomeAssistantError(f"不支持的摆风模式: {swing_mode}")
        success = await self._api.set_swing_mode(swing_mode == SWING_ON)
        if success:
            self._after_command()
        else:
            raise HomeAssistantError(f"设置摆风模式失败: {swing_mode}")

    async def async_turn_on(self):
        await self.async_cancel_timer()
        if await self._api.turn_on():
            self._after_command()
        else:
            raise HomeAssistantError("开启空调失败")

    async def async_turn_off(self):
        await self.async_cancel_timer()
        if await self._api.turn_off():
            self._after_command()
        else:
            raise HomeAssistantError("关闭空调失败")

    async def async_set_preset_mode(self, preset_mode: str):
        if preset_mode == "关闭":
            success = await self.async_cancel_timer(force=True)
            if not success:
                raise HomeAssistantError("取消定时失败")
            self._attr_extra_state_attributes.update({"timer_option": "关闭"})
            self._attr_preset_mode = "关闭"
            self.async_write_ha_state()
        else:
            hours_str = preset_mode.replace("小时", "")
            try:
                hours = float(hours_str)
            except ValueError as err:
                _LOGGER.error(f"无效的定时选项: {preset_mode}")
                raise HomeAssistantError(f"无效的定时选项: {preset_mode}") from err

            status = self.coordinator.get_device_status(self._device_id)
            current_power = status.get("power_on", False)
            action = "off" if current_power else "on"

            success = await self._api.start_countdown_timer(hours, action)
            if success:
                self._attr_extra_state_attributes.update(
                    {
                        "timer_status": "on",
                        "timer_hours": hours,
                        "timer_option": preset_mode,
                    }
                )
                self._attr_preset_mode = preset_mode
                self.async_write_ha_state()
                _LOGGER.debug(f"设置定时成功: {preset_mode}")
            else:
                _LOGGER.error(f"设置定时失败: {preset_mode}")
                raise HomeAssistantError(f"设置定时失败: {preset_mode}")

    async def async_set_timer(self, hours: float, action: str = None):
        if action is None:
            status = self.coordinator.get_device_status(self._device_id)
            current_power = status.get("power_on", False)
            action = "off" if current_power else "on"

        success = await self._api.start_countdown_timer(hours, action)
        if success:
            option = f"{hours}小时"
            self._attr_extra_state_attributes.update(
                {"timer_status": "on", "timer_hours": hours, "timer_option": option}
            )
            self.async_write_ha_state()
            _LOGGER.debug(f"设置定时成功: {hours}小时")
        else:
            _LOGGER.error(f"设置定时失败: {hours}小时")
            raise HomeAssistantError(f"设置定时失败: {hours}小时")

    def _has_active_timer(self) -> bool:
        if self._attr_extra_state_attributes.get("timer_option", "关闭") != "关闭":
            return True
        if time.time() - self._last_timer_cancel_time < 60:
            return False
        status = self.coordinator.get_device_status(self._device_id)
        timer_list = status.get("timer_list") or []
        return any(timer.get("status") == "1" for timer in timer_list)

    async def async_cancel_timer(self, force: bool = False):
        if not force and not self._has_active_timer():
            self._attr_extra_state_attributes.update(
                {"timer_status": "off", "timer_hours": 0, "timer_option": "关闭"}
            )
            self._attr_preset_mode = "关闭"
            return True

        success = await self._api.cancel_countdown_timer()
        if success:
            self._last_timer_cancel_time = time.time()
            self._attr_extra_state_attributes.update(
                {"timer_status": "off", "timer_hours": 0, "timer_option": "关闭"}
            )
            self._attr_preset_mode = "关闭"
            _LOGGER.debug("取消定时成功")
        else:
            _LOGGER.error("取消定时失败")
        return success
