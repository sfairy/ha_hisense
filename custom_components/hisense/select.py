"""
海信设备选择实体模块

此模块负责注册海信设备的选择实体，包括定时控制实体。
"""
from .timer import HisenseTimerSelect
from .const import DOMAIN

# 导出设置函数，供Home Assistant调用
async def async_setup_entry(hass, config_entry, async_add_entities):
    """
    设置选择实体

    为每个设备创建定时控制实体，使用Coordinator获取数据。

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

    async_add_entities(entities, True)
