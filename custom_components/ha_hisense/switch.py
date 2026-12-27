"""海信空调附加功能开关实体（屏幕、辅热、自然风、提示音等）。"""
import logging

from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# (状态字段, 实体名称, 图标, API 方法名)
_AC_SWITCHES = (
    ("screen_on", "屏幕显示", "mdi:clock-digital", "set_screen_switch"),
    ("aux_heat", "辅热", "mdi:heating-coil", "set_heat_switch"),
    ("fast_cool_heat", "快速冷暖", "mdi:fan-plus", "set_fast_cool_heat"),
    ("nature_wind", "自然风", "mdi:weather-windy", "set_nature_wind"),
    ("prompt_sound", "提示音", "mdi:volume-high", "set_prompt_sound"),
)


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    devices = hass.data[DOMAIN][config_entry.entry_id]["devices"]

    entities = []
    for device_id, api in devices.items():
        if hasattr(api, "hvac_mode_lookup"):
            for key, name, icon, method in _AC_SWITCHES:
                entities.append(
                    HisenseACSwitch(
                        coordinator,
                        api,
                        config_entry.entry_id,
                        device_id,
                        key,
                        name,
                        icon,
                        method,
                    )
                )

    async_add_entities(entities, True)


class HisenseACSwitch(CoordinatorEntity, SwitchEntity):
    """空调附加开关。"""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator, api, config_entry_id, device_id, key, name, icon, method
    ):
        super().__init__(coordinator)
        self._api = api
        self._config_entry_id = config_entry_id
        self._device_id = device_id
        self._key = key
        self._method = method
        self._attr_name = name
        self._attr_icon = icon
        self._attr_unique_id = f"{device_id}_{key}"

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
        if not status.get("available", True):
            return False
        return status.get(self._key) is not None

    @property
    def is_on(self):
        status = self.coordinator.get_device_status(self._device_id)
        value = status.get(self._key)
        return None if value is None else bool(value)

    async def _set(self, enabled: bool):
        command = getattr(self._api, self._method, None)
        if command is None or not await command(enabled):
            raise HomeAssistantError(f"设置{self._attr_name}失败")
        update = getattr(self.coordinator, "async_update_from_client", None)
        if update:
            update(self._device_id)
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs):
        await self._set(True)

    async def async_turn_off(self, **kwargs):
        await self._set(False)
