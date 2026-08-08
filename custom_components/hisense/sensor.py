"""
海信设备传感器实体模块

此模块负责注册海信设备的传感器实体，包括故障传感器实体和定时信息实体。
"""
import logging
from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .timer import HisenseTimerSensor
from .const import DOMAIN

# 获取日志记录器
_LOGGER = logging.getLogger(__name__)


class HisenseFaultSensor(CoordinatorEntity, SensorEntity):
    """
    海信设备故障传感器实体

    用于监控设备的故障状态，并提供故障详细信息。
    """

    def __init__(self, coordinator, api, config_entry_id, device_id):
        """
        初始化故障传感器实体

        参数:
            coordinator: 数据更新协调器
            api: 设备API实例
            config_entry_id: 配置条目ID
            device_id: 设备ID
        """
        super().__init__(coordinator)
        self._api = api
        self._config_entry_id = config_entry_id
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_fault"
        self._attr_name = f"{api.display_name} 故障"

    @property
    def device_info(self):
        """
        返回设备信息

        返回:
            dict: 设备信息字典，用于将实体关联到设备
        """
        # 使用显示名称（房间+设备类型）
        device_name = self._api.display_name if self._api.display_name else "设备"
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
    def state(self):
        """
        返回故障状态

        检查设备是否存在故障，无故障显示"正常"，有故障显示具体故障代码。

        返回:
            str: 故障状态，如"正常"或具体故障代码
        """
        status = self.coordinator.get_device_status(self._device_id)
        # 检查各种故障状态
        fault = status.get("fault", "0")
        fault_central_ac = status.get("fault_central_ac", "--")
        ventilation_fault = status.get("ventilation_fault", "0")
        
        # 判断是否存在故障
        if fault != "0":
            return fault
        if fault_central_ac != "--":
            return fault_central_ac
        if ventilation_fault != "0":
            return ventilation_fault
        return "正常"

    @property
    def icon(self):
        """
        返回实体图标

        根据故障状态返回不同的图标。

        返回:
            str: 图标名称
        """
        if self.state != "正常":
            return "mdi:alert"
        else:
            return "mdi:check-circle"

    @property
    def extra_state_attributes(self):
        """
        返回额外的状态属性

        提供故障详细信息。

        返回:
            dict: 额外的状态属性
        """
        status = self.coordinator.get_device_status(self._device_id)
        attributes = {}
        
        # 添加故障相关的属性
        if "fault" in status:
            attributes["故障代码"] = status["fault"]
        if "fault_central_ac" in status:
            attributes["中央空调故障"] = status["fault_central_ac"]
        if "ventilation_fault" in status:
            attributes["通风故障"] = status["ventilation_fault"]
        
        return attributes

# 导出设置函数，供Home Assistant调用
async def async_setup_entry(hass, config_entry, async_add_entities):
    """
    设置传感器实体

    为每个设备创建故障传感器实体和定时信息实体，使用Coordinator获取数据。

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
        # 为每个设备创建故障传感器实体
        entities.append(HisenseFaultSensor(coordinator, api, config_entry.entry_id, device_id))
        # 为每个设备创建定时信息实体
        entities.append(HisenseTimerSensor(coordinator, api, config_entry.entry_id, device_id))

    async_add_entities(entities, True)
