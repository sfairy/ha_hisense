"""
海信设备传感器实体模块

提供故障、定时信息以及空调能耗/运行参数等传感器。
"""
import logging

from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .timer import HisenseTimerSensor
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


class HisenseFaultSensor(CoordinatorEntity, SensorEntity):
    """海信设备故障传感器实体。"""

    def __init__(self, coordinator, api, config_entry_id, device_id):
        super().__init__(coordinator)
        self._api = api
        self._config_entry_id = config_entry_id
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_fault"
        self._attr_name = f"{api.display_name} 故障"

    @property
    def device_info(self):
        device_name = self._api.display_name if self._api.display_name else "设备"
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
    def state(self):
        status = self.coordinator.get_device_status(self._device_id)
        fault = status.get("fault", "0")
        fault_central_ac = status.get("fault_central_ac", "--")
        fault_central_fs = status.get("fault_central_fs", "--")
        ventilation_fault = status.get("ventilation_fault", "0")

        if fault != "0":
            return fault
        if fault_central_ac != "--":
            return fault_central_ac
        if fault_central_fs != "--":
            return fault_central_fs
        if ventilation_fault != "0":
            return ventilation_fault
        return "正常"

    @property
    def icon(self):
        return "mdi:alert" if self.state != "正常" else "mdi:check-circle"

    @property
    def extra_state_attributes(self):
        status = self.coordinator.get_device_status(self._device_id)
        attributes = {}
        if "fault" in status:
            attributes["故障代码"] = status["fault"]
        if "fault_central_ac" in status:
            attributes["中央空调故障"] = status["fault_central_ac"]
        if "fault_central_fs" in status:
            attributes["新风故障"] = status["fault_central_fs"]
        if "ventilation_fault" in status:
            attributes["通风故障"] = status["ventilation_fault"]
        return attributes


class HisenseOptionalSensor(CoordinatorEntity, SensorEntity):
    """按设备上报情况显示的数值传感器。"""

    _attr_has_entity_name = True

    def __init__(self, coordinator, api, config_entry_id, device_id, key, name, unit=None, icon=None):
        super().__init__(coordinator)
        self._api = api
        self._config_entry_id = config_entry_id
        self._device_id = device_id
        self._key = key
        self._attr_unique_id = f"{device_id}_{key}"
        self._attr_name = name
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon

    @property
    def device_info(self):
        device_name = self._api.display_name if self._api.display_name else "设备"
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
        if hasattr(self._api, "refresh_energy"):
            return self._key in status and status.get(self._key) is not None
        return status.get(self._key) is not None

    @property
    def native_value(self):
        status = self.coordinator.get_device_status(self._device_id)
        return status.get(self._key)


_AC_OPTIONAL_SENSORS = (
    ("today_energy", "今日耗电量", "kWh", "mdi:lightning-bolt"),
    ("run_time", "今日运行时长", "h", "mdi:clock-outline"),
    ("real_time_power", "实时功率", "W", "mdi:flash"),
    ("compressor_frequency", "压缩机频率", "Hz", "mdi:sine-wave"),
    ("indoor_humidity", "室内湿度", "%", "mdi:water-percent"),
)


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    devices = hass.data[DOMAIN][config_entry.entry_id]["devices"]

    entities = []
    for device_id, api in devices.items():
        entities.append(
            HisenseFaultSensor(coordinator, api, config_entry.entry_id, device_id)
        )
        entities.append(
            HisenseTimerSensor(coordinator, api, config_entry.entry_id, device_id)
        )
        if hasattr(api, "hvac_mode_lookup"):
            for key, name, unit, icon in _AC_OPTIONAL_SENSORS:
                entities.append(
                    HisenseOptionalSensor(
                        coordinator,
                        api,
                        config_entry.entry_id,
                        device_id,
                        key,
                        name,
                        unit,
                        icon,
                    )
                )

    async_add_entities(entities, True)
