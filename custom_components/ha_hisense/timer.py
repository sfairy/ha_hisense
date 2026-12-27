"""
海信设备定时控制实体模块

此模块实现Home Assistant的SelectEntity和SensorEntity，用于控制和显示设备的定时设置。
通过这些实体，用户可以更方便地设置和查看设备的定时任务。

支持功能：
- 定时设置（下拉列表选择）
- 定时信息显示（文本实体）

设备类型：
- 空调（Air Conditioner）
- 新风系统（Fresh Air System）
"""
import logging
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import DOMAIN

# 获取日志记录器
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    """
    设置定时实体

    为每个设备创建定时控制实体和文本实体，使用Coordinator获取数据。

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
        # 为每个设备创建定时控制实体和文本实体
        entities.append(HisenseTimerSelect(coordinator, api, config_entry.entry_id, device_id))
        entities.append(HisenseTimerSensor(coordinator, api, config_entry.entry_id, device_id))

    async_add_entities(entities, True)


class HisenseTimerSelect(CoordinatorEntity, SelectEntity):
    """
    海信设备定时控制实体

    继承自CoordinatorEntity和SelectEntity，实现定时设置功能。
    通过下拉列表选择定时选项，如"关闭"、"0.5小时"、"1小时"等。
    """

    _attr_has_entity_name = True  # 使用实体名称翻译
    _attr_name = "定时设置"

    def __init__(self, coordinator, api, config_entry_id, device_id):
        """
        初始化定时控制实体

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
        self._attr_unique_id = f"{device_id}_timer_select"  # 唯一ID

        # 设置选项列表
        self._options = self._api.get_timer_options()
        self._attr_options = self._options
        
        # 设置实体图标
        self._attr_icon = "mdi:timer-outline"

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
    def current_option(self):
        """
        返回当前选择的定时选项

        从设备状态中获取当前定时设置。

        返回:
            str: 当前定时选项（如"关闭"、"1小时"等）
        """
        # 从协调器获取定时信息，与APP同步
        status = self.coordinator.get_device_status(self._device_id)
        
        # 检查是否有定时任务
        if hasattr(self._api, 'fan_speed_lookup'):  # 新风系统
            # 新风系统使用本地定时，优先读取解析后的 timer_option，
            # 没有时根据剩余时间推断最接近的定时选项
            option = status.get("timer_option")
            if option:
                return option
            try:
                remain_hours = float(status.get("remain_time", 0) or 0)
            except (TypeError, ValueError):
                remain_hours = 0
            if remain_hours <= 0:
                return "关闭"
            closest_option = "关闭"
            min_diff = float("inf")
            for candidate in self._options:
                if candidate == "关闭":
                    continue
                candidate_hours = float(candidate.replace("小时", ""))
                diff = abs(candidate_hours - remain_hours)
                if diff < min_diff:
                    min_diff = diff
                    closest_option = candidate
            return closest_option
        else:  # 空调系统
            # 空调使用云端定时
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
                    from datetime import datetime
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
                    for option in self._options:
                        if option == "关闭":
                            continue
                        option_hours = float(option.replace("小时", ""))
                        diff = abs(option_hours - hours)
                        if diff < min_diff:
                            min_diff = diff
                            closest_option = option
                    if closest_option:
                        return closest_option
            
        # 没有定时任务，返回"关闭"
        return "关闭"

    async def async_select_option(self, option: str):
        """
        选择定时选项

        参数:
            option: 定时选项（如"关闭"、"1小时"等）
        """
        if option == "关闭":
            # 取消定时
            success = await self._api.cancel_countdown_timer()
            if not success:
                raise HomeAssistantError("取消定时失败")
        else:
            # 解析小时数
            hours_str = option.replace("小时", "")
            try:
                hours = float(hours_str)
            except ValueError as err:
                _LOGGER.error(f"无效的定时选项: {option}")
                raise HomeAssistantError(f"无效的定时选项: {option}") from err

            # 检查当前设备状态，自动确定定时动作
            status = self.coordinator.get_device_status(self._device_id)
            current_power = status.get("power_on", False)
            # 根据设备状态自动确定动作：开机->定时关机，关机->定时开机
            action = "off" if current_power else "on"

            success = await self._api.start_countdown_timer(hours, action)
            if not success:
                raise HomeAssistantError(f"设置定时失败: {option}")

            # 定时成功后立即反馈本地状态
            update = getattr(self.coordinator, "async_update_from_client", None)
            if update:
                update(self._device_id)
        
        # 刷新设备状态（失败不影响本次定时指令已成功的结果）
        await self.coordinator.async_refresh_device(self._device_id, preserve_state=True)
        self.async_write_ha_state()


class HisenseTimerSensor(CoordinatorEntity, SensorEntity):
    """
    海信设备定时信息实体

    继承自CoordinatorEntity和SensorEntity，实现定时信息显示功能。
    显示具体的定时信息，如"2024-01-01 12:00 定时开机"。
    """

    _attr_has_entity_name = True  # 使用实体名称翻译
    _attr_name = "定时信息"

    def __init__(self, coordinator, api, config_entry_id, device_id):
        """
        初始化定时信息实体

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
        self._attr_unique_id = f"{device_id}_timer_sensor"  # 唯一ID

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
        返回定时信息状态

        从设备状态中获取定时信息并格式化显示。

        返回:
            str: 定时信息，如"2024-01-01 12:00 定时开机"或"无定时"
        """
        # 从协调器获取定时信息，与APP同步
        status = self.coordinator.get_device_status(self._device_id)
        
        # 检查是否有定时任务
        if hasattr(self._api, 'fan_speed_lookup'):  # 新风系统
            # 新风系统使用本地定时，优先使用协调器状态，其次 API 本地状态
            timer_status = status.get(
                "timer_status", self._api.status.get("timer_status", "off")
            )
            if timer_status == "on":
                timer_hours = status.get(
                    "timer_hours", self._api.status.get("timer_hours", 0)
                )
                # 计算目标时间
                from datetime import datetime, timedelta
                target_time = datetime.now() + timedelta(hours=float(timer_hours or 0))
                target_time_str = target_time.strftime("%Y-%m-%d %H:%M")
                # 根据当前设备状态确定动作
                timer_action = status.get(
                    "timer_action", self._api.status.get("timer_action", "0")
                )
                action = "定时开机" if str(timer_action) == "1" else "定时关机"
                return f"{target_time_str} {action}"
        else:  # 空调系统
            # 空调使用云端定时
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
                    date = latest_timer.get("timerCycleDays", "")
                    # 解析动作
                    actions = latest_timer.get("timerCycleDetail", [])[0].get("actions", [])
                    if actions:
                        action = actions[0].get("params", {}).get("onAndOff", {}).get("value", "0")
                        action_str = "定时开机" if action == "1" else "定时关机"
                        # 格式化时间
                        from datetime import datetime
                        if date:
                            target_time_str = f"{date} {time_point}"
                        else:
                            now = datetime.now()
                            target_time_str = f"{now.strftime('%Y-%m-%d')} {time_point}"
                        return f"{target_time_str} {action_str}"
            
        # 没有定时任务，返回"无定时"
        return "无定时"

    @property
    def icon(self):
        """
        返回实体图标

        返回:
            str: 图标名称
        """
        return "mdi:timer"
