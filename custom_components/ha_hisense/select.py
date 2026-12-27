"""
海信设备选择实体模块

此模块负责注册海信设备的选择实体，包括定时控制实体。
"""
import logging

from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DOMAIN,
    FRESH_AIR_FAN_SPEED_BY_KEY,
    FRESH_AIR_FAN_SPEED_ID_BY_OPTION,
    FRESH_AIR_FAN_SPEED_OPTION_BY_ID,
    FRESH_AIR_FAN_SPEED_OPTIONS,
)
from .timer import HisenseTimerSelect

# 获取日志记录器
_LOGGER = logging.getLogger(__name__)

# 导出设置函数，供Home Assistant调用
async def async_setup_entry(hass, config_entry, async_add_entities):
    """
    设置选择实体

    为每个设备创建定时控制实体；新风设备额外创建风速档位实体。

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
        # 为每个设备创建定时控制实体
        entities.append(HisenseTimerSelect(coordinator, api, config_entry.entry_id, device_id))
        # 为新风设备创建风速档位选择实体
        if hasattr(api, 'fan_speed_lookup'):
            entities.append(HisenseFanSpeedSelect(coordinator, api, config_entry.entry_id, device_id))

    async_add_entities(entities, True)


class HisenseFanSpeedSelect(CoordinatorEntity, SelectEntity):
    """海信新风系统风速档位选择实体。"""

    _attr_has_entity_name = True
    _attr_name = "风速档位"
    _attr_icon = "mdi:fan"

    def __init__(self, coordinator, api, config_entry_id, device_id):
        super().__init__(coordinator)
        self._api = api
        self._config_entry_id = config_entry_id
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_fan_speed"
        self._attr_options = list(FRESH_AIR_FAN_SPEED_OPTIONS)

    @property
    def device_info(self):
        """返回设备信息。"""
        device_name = self._api.display_name if self._api.display_name else "新风系统"
        return {
            "identifiers": {(DOMAIN, self._api.device_id)},
            "name": device_name,
            "manufacturer": "Hisense",
        }

    @property
    def available(self) -> bool:
        """返回实体是否可用。"""
        status = self.coordinator.get_device_status(self._device_id)
        return status.get("available", True)

    @property
    def current_option(self):
        """返回当前风速档位显示选项。"""
        status = self.coordinator.get_device_status(self._device_id)
        speed_id = status.get("fan_speed_id")
        if speed_id is None:
            speed_id = FRESH_AIR_FAN_SPEED_BY_KEY.get(status.get("fan_speed", "auto"), 0)
        return FRESH_AIR_FAN_SPEED_OPTION_BY_ID.get(speed_id, FRESH_AIR_FAN_SPEED_OPTIONS[0])

    async def async_select_option(self, option: str):
        """设置风速档位。"""
        speed_id = FRESH_AIR_FAN_SPEED_ID_BY_OPTION.get(option)
        if speed_id is None:
            _LOGGER.error(f"无效的风速档位: {option}")
            return

        success = await self._api.set_fan_speed(speed_id)
        if success:
            _LOGGER.debug(f"风速档位设置成功: {option}")
            update = getattr(self.coordinator, "async_update_from_client", None)
            if update:
                update(self._device_id)
            self.async_write_ha_state()
        else:
            _LOGGER.error(f"风速档位设置失败: {option}")
            raise HomeAssistantError(f"设置风速档位失败: {option}")
