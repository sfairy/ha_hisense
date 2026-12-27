"""
海信爱家数据更新协调器模块

此模块实现 DataUpdateCoordinator，用于统一管理和更新所有设备的状态。
通过协调器可以减少API调用次数，提高性能和响应速度。

主要功能：
- 统一管理所有设备的状态更新
- 减少重复的API调用
- 提供设备状态的统一访问接口
- 支持配置化的更新间隔
- 实现事件驱动的状态更新机制
- 提供本地缓存和错误处理
"""

import asyncio
import logging
import time
from datetime import timedelta
from typing import Dict, Any, Optional

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN

# 获取日志记录器
_LOGGER = logging.getLogger(__name__)

# 默认更新间隔（秒）
# 此值决定了设备状态刷新的频率，可根据网络状况和设备数量调整
DEFAULT_UPDATE_INTERVAL = 10  # 减少到10秒，提高状态变化的响应速度

# 快速更新间隔（秒）
# 用于操作后的立即刷新
FAST_UPDATE_INTERVAL = 1


class HisenseDataUpdateCoordinator(DataUpdateCoordinator):
    """
    海信设备数据更新协调器

    统一管理所有设备的状态更新，减少重复的API调用。
    所有实体都通过此协调器获取数据，而不是直接调用API。

    使用Home Assistant的DataUpdateCoordinator基类，提供：
    - 自动调度更新
    - 错误处理和重试
    - 数据缓存和共享

    属性:
        entry_id: 配置条目ID，用于标识此协调器所属的配置
        devices: 设备字典，存储所有设备的API实例
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        devices: dict,
        update_interval: int = DEFAULT_UPDATE_INTERVAL,
    ):
        """
        初始化数据更新协调器

        参数:
            hass: Home Assistant实例，用于访问核心功能
            entry_id: 配置条目ID，标识此协调器
            devices: 设备字典 {device_id: api_instance}，包含所有设备实例
            update_interval: 更新间隔（秒），控制状态刷新频率
        """
        self.entry_id = entry_id
        self.devices = devices

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=update_interval),
        )

        # 订阅设备状态变化
        for device_id, api in devices.items():
            api.subscribe_state_change(lambda status, did=device_id: self._on_device_state_changed(did))
            # 订阅关键属性变化
            api.subscribe_property_change("power_on", lambda prop, value, did=device_id: self._on_device_property_changed(did, prop, value))
            api.subscribe_property_change("temperature", lambda prop, value, did=device_id: self._on_device_property_changed(did, prop, value))
            api.subscribe_property_change("fan_mode", lambda prop, value, did=device_id: self._on_device_property_changed(did, prop, value))
            api.subscribe_property_change("hvac_mode", lambda prop, value, did=device_id: self._on_device_property_changed(did, prop, value))

    def _on_device_state_changed(self, device_id):
        """
        设备状态变化回调
        
        当设备状态发生变化时，立即更新协调器数据并通知所有实体
        
        参数:
            device_id: 状态变化的设备ID
        """
        if device_id in self.devices:
            api = self.devices[device_id]
            status = api.get_status().copy()
            previous = (self.data or {}).get(device_id, {})
            status.setdefault("available", previous.get("available", True))
            
            # 更新协调器数据
            updated_data = {}
            if self.data:
                updated_data.update(self.data)
            updated_data[device_id] = status
            
            # 立即更新协调器数据并通知所有实体
            self.data = updated_data
            self.async_update_listeners()
            _LOGGER.debug(f"设备 {device_id} 状态变化，已通知所有实体更新")
    
    def _on_device_property_changed(self, device_id, property_name, value):
        """
        设备属性变化回调
        
        当设备属性发生变化时，立即更新协调器数据并通知所有实体
        
        参数:
            device_id: 状态变化的设备ID
            property_name: 变化的属性名称
            value: 新的属性值
        """
        if device_id in self.devices:
            api = self.devices[device_id]
            status = api.get_status().copy()
            previous = (self.data or {}).get(device_id, {})
            status.setdefault("available", previous.get("available", True))
            
            # 更新协调器数据
            updated_data = {}
            if self.data:
                updated_data.update(self.data)
            updated_data[device_id] = status
            
            # 立即更新协调器数据并通知所有实体
            self.data = updated_data
            self.async_update_listeners()
            _LOGGER.debug(f"设备 {device_id} 属性 {property_name} 变化为 {value}，已通知所有实体更新")

    async def _async_update_data(self):
        """
        异步更新所有设备数据

        获取所有设备的最新状态并返回。
        如果某个设备更新失败，会记录错误但继续更新其他设备，
        确保不会因为单个设备故障影响整体功能。

        返回:
            dict: 设备状态字典 {device_id: status_dict}

        抛出:
            UpdateFailed: 当更新失败时抛出
        """
        data = {}

        # 并发更新所有设备状态，提高更新速度
        async def update_device(device_id, api):
            try:
                # 检查api是否为None
                if api is None:
                    _LOGGER.error(f"设备 {device_id} 的API实例为None")
                    # 如果设备之前已有数据，保留旧数据
                    if device_id in self.data:
                        return device_id, self.data[device_id]
                    else:
                        # 新设备或首次更新失败，标记为不可用
                        return device_id, {"power_on": False, "available": False}
                
                # 检查是否需要更新（基于最后更新时间）
                last_update = api.get_last_update_time()
                current_time = time.time()
                
                # 如果设备刚刚更新过，跳过本次更新
                if current_time - last_update < 3:  # 3秒内不重复更新
                    _LOGGER.debug(f"设备 {device_id} 最近已更新，跳过本次更新")
                    status = api.get_status().copy()
                    status.setdefault("available", True)
                    return device_id, status
                
                # 更新设备状态，调用API获取最新数据
                success = await api.check_status()
                # 获取设备状态并保存（拷贝，避免污染 API 内部状态）
                status = api.get_status().copy()
                
                # 获取定时信息，用于实体界面显示
                try:
                    # 检查设备类型，使用不同的定时获取方式
                    if hasattr(api, 'fan_speed_lookup'):  # 新风系统
                        # 新风系统使用本地定时，定时信息应该在设备状态中
                        # 检查状态中是否包含定时信息
                        if "timer" in status or "timer_status" in status:
                            _LOGGER.debug(f"新风设备 {device_id} 包含本地定时信息")
                    else:  # 空调系统
                        # 空调使用云端定时
                        # 并发获取定时信息，减少等待时间
                        last_timer_task = api.get_last_timer()
                        timer_list_task = api.get_timer_list()
                        
                        last_timer = await last_timer_task
                        if last_timer:
                            # 检查last_timer是否在payload中
                            if "payload" in last_timer and "data" in last_timer["payload"]:
                                status["last_timer"] = last_timer["payload"]["data"]
                            elif "data" in last_timer:
                                status["last_timer"] = last_timer["data"]
                        
                        timer_list = await timer_list_task
                        if timer_list:
                            # 检查cloudTimers是否在payload中
                            if "payload" in timer_list and "cloudTimers" in timer_list["payload"]:
                                status["timer_list"] = timer_list["payload"]["cloudTimers"]
                            elif "cloudTimers" in timer_list:
                                status["timer_list"] = timer_list["cloudTimers"]
                except Exception as timer_err:
                    _LOGGER.debug(f"获取设备 {device_id} 定时信息失败: {timer_err}")
                
                # 根据云端请求结果标记可用性
                status["available"] = bool(success)
                _LOGGER.debug(
                    f"设备 {device_id} 状态更新{'成功' if success else '失败'}"
                )
                return device_id, status
            except asyncio.TimeoutError:
                _LOGGER.error(f"设备 {device_id} 状态更新超时")
                # 如果设备之前已有数据，保留旧数据以避免界面闪烁
                if device_id in self.data:
                    # 标记设备为不可用
                    old_status = self.data[device_id].copy()
                    old_status["available"] = False
                    return device_id, old_status
                else:
                    # 新设备或首次更新失败，标记为不可用
                    return device_id, {"power_on": False, "available": False}
            except Exception as err:
                _LOGGER.error(f"设备 {device_id} 状态更新失败: {err}")
                # 如果设备之前已有数据，保留旧数据以避免界面闪烁
                if device_id in self.data:
                    # 标记设备为不可用
                    old_status = self.data[device_id].copy()
                    old_status["available"] = False
                    return device_id, old_status
                else:
                    # 新设备或首次更新失败，标记为不可用
                    return device_id, {"power_on": False, "available": False}
        
        try:
            # 并发执行所有设备的更新
            tasks = []
            for device_id, api in self.devices.items():
                tasks.append(update_device(device_id, api))
            
            # 等待所有任务完成，设置超时
            results = await asyncio.gather(*tasks, return_exceptions=True)
            
            # 处理结果
            has_changes = False
            for result in results:
                if isinstance(result, Exception):
                    _LOGGER.error(f"设备更新任务失败: {result}")
                    continue
                
                device_id, status = result
                old_status = self.data.get(device_id, {}) if self.data else {}
                if old_status != status:
                    has_changes = True
                    _LOGGER.debug(f"设备 {device_id} 状态发生变化")
                data[device_id] = status
            
            # 如果有状态变化，立即通知所有实体更新
            if has_changes:
                self.data = data
                self.async_update_listeners()
                _LOGGER.debug("检测到状态变化，已通知所有实体更新")

            return data
        except Exception as err:
            _LOGGER.error(f"更新所有设备状态失败: {err}")
            # 如果之前有数据，返回旧数据
            if self.data:
                return self.data
            # 否则返回空字典
            return {}

    def get_device_status(self, device_id: str) -> dict:
        """
        获取指定设备的状态

        提供给实体使用，获取特定设备的当前状态。

        参数:
            device_id: 设备ID，用于查找对应设备的状态

        返回:
            dict: 设备状态字典，如果设备不存在或数据未加载返回空字典
        """
        if self.data is None:
            return {}
        return self.data.get(device_id, {})

    async def async_refresh_device(self, device_id: str, preserve_state: bool = False):
        """
        强制刷新指定设备的状态

        用于用户手动触发刷新，绕过正常的更新间隔。

        参数:
            device_id: 要刷新的设备ID
            preserve_state: 是否保留当前状态，默认为False（获取最新状态）
        """
        if device_id in self.devices:
            try:
                api = self.devices[device_id]
                # 检查api是否为None
                if api is None:
                    _LOGGER.error(f"设备 {device_id} 的API实例为None")
                    return False
                # 保存当前状态，避免API延迟导致的状态回退
                current_status = api.get_status().copy()
                # 调用check_status获取最新状态
                success = await api.check_status()
                # 获取设备状态并保存（拷贝，避免污染 API 内部状态）
                api_status = api.get_status().copy()
                api_status["available"] = bool(success)
                
                # 获取定时信息，用于实体界面显示
                try:
                    # 检查设备类型，使用不同的定时获取方式
                    if hasattr(api, 'fan_speed_lookup'):  # 新风系统
                        # 新风系统使用本地定时，定时信息应该在设备状态中
                        # 检查状态中是否包含定时信息
                        if "timer" in api_status or "timer_status" in api_status:
                            _LOGGER.debug(f"新风设备 {device_id} 包含本地定时信息")
                    else:  # 空调系统
                        # 空调使用云端定时
                        last_timer = await api.get_last_timer()
                        if last_timer:
                            # 检查last_timer是否在payload中
                            if "payload" in last_timer and "data" in last_timer["payload"]:
                                api_status["last_timer"] = last_timer["payload"]["data"]
                            elif "data" in last_timer:
                                api_status["last_timer"] = last_timer["data"]
                        timer_list = await api.get_timer_list()
                        if timer_list:
                            # 检查cloudTimers是否在payload中
                            if "payload" in timer_list and "cloudTimers" in timer_list["payload"]:
                                api_status["timer_list"] = timer_list["payload"]["cloudTimers"]
                            elif "cloudTimers" in timer_list:
                                api_status["timer_list"] = timer_list["cloudTimers"]
                except Exception as timer_err:
                    _LOGGER.debug(f"获取设备 {device_id} 定时信息失败: {timer_err}")
                
                # 更新协调器数据
                updated_data = {}
                if self.data:
                    updated_data.update(self.data)
                
                # 只有当需要保留状态时才保留旧字段
                if preserve_state:
                    # 如果current_status中有相关字段，保留它们，避免刚设置的状态被旧云端返回值覆盖
                    for key in (
                        "hvac_mode",
                        "fan_mode",
                        "mode",
                        "mode_id",
                        "temperature",
                        "fan_speed",
                        "fan_speed_id",
                        "timer_status",
                        "timer_hours",
                        "timer_option",
                        "timer_action",
                        "remain_time",
                    ):
                        if key in current_status:
                            api_status[key] = current_status[key]
                
                updated_data[device_id] = api_status
                _LOGGER.debug(
                    f"设备 {device_id} 强制刷新{'成功' if success else '失败'}"
                )
                # 使用async_set_updated_data更新数据并通知所有实体
                await self.async_set_updated_data(updated_data)
                return bool(success)
            except Exception as err:
                _LOGGER.error(f"设备 {device_id} 强制刷新失败: {err}")
                return False
        return False

    async def async_refresh_all_devices(self):
        """
        强制刷新所有设备的状态
        """
        for device_id in self.devices:
            await self.async_refresh_device(device_id)


async def async_setup_coordinator(hass: HomeAssistant, entry_id: str, devices: dict, update_interval: int = DEFAULT_UPDATE_INTERVAL):
    """
    设置数据更新协调器

    创建协调器实例并执行首次数据更新。

    参数:
        hass: Home Assistant实例
        entry_id: 配置条目ID
        devices: 设备字典
        update_interval: 更新间隔（秒）

    返回:
        HisenseDataUpdateCoordinator: 配置好的协调器实例
    """
    coordinator = HisenseDataUpdateCoordinator(
        hass=hass,
        entry_id=entry_id,
        devices=devices,
        update_interval=update_interval,
    )

    # 执行首次刷新，获取初始数据
    await coordinator.async_config_entry_first_refresh()

    return coordinator
