"""
海信新风系统风扇实体模块

此模块实现Home Assistant的FanEntity，用于控制海信新风系统。
通过此实体，用户可以控制新风系统的开关、风速和模式。

支持功能：
- 开关机控制
- 风速调节（百分比控制）
- 模式切换（节能/循环/通风/智能）

设备类型：
- 新风系统（Fresh Air System）
"""
import asyncio
import logging
import time
from datetime import datetime
from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import (
    DOMAIN,
    FRESH_AIR_FAN_MANUAL_SPEEDS,
    FRESH_AIR_FAN_SPEED_BY_KEY,
    FRESH_AIR_FAN_SPEEDS,
)

# 获取日志记录器
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    """
    设置风扇实体

    为每个新风系统设备创建风扇实体，使用Coordinator获取数据。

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
        # 通过检查mode_lookup属性判断是否为新风设备
        if hasattr(api, 'mode_lookup'):
            entities.append(HisenseFreshAirFan(coordinator, api, config_entry.entry_id, device_id))

    async_add_entities(entities, True)


class HisenseFreshAirFan(CoordinatorEntity, FanEntity):
    """
    海信新风系统风扇实体

    继承自CoordinatorEntity和FanEntity，实现新风系统的控制功能。
    通过协调器获取设备状态，减少API调用次数。
    """

    _attr_has_entity_name = True  # 使用实体名称翻译
    _attr_name = None  # 使用设备名称

    def __init__(self, coordinator, api, config_entry_id, device_id):
        """
        初始化新风系统风扇实体

        参数:
            coordinator: 数据更新协调器
            api: 新风设备API实例
            config_entry_id: 配置条目ID
            device_id: 设备ID
        """
        super().__init__(coordinator)
        self._api = api
        self._config_entry_id = config_entry_id
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_fresh_air"  # 唯一ID

        # 设置支持的特性
        self._attr_supported_features = (
            FanEntityFeature.TURN_ON |      # 开机
            FanEntityFeature.TURN_OFF |     # 关机
            FanEntityFeature.SET_SPEED |    # 设置风速
            FanEntityFeature.PRESET_MODE    # 预设模式
        )

        # 设置预设模式列表（中文显示），只包含模式选项
        self._attr_preset_modes = ["节能新风", "循环净化", "普通换气", "智慧自动"]
        
        # 预设模式映射（中文到英文）
        self._preset_mode_map = {
            "节能新风": "energy_save",
            "循环净化": "circulation",
            "普通换气": "ventilate",
            "智慧自动": "smart_auto"
        }
        # 预设模式反向映射（英文到中文）
        self._preset_mode_reverse_map = {
            "energy_save": "节能新风",
            "circulation": "循环净化",
            "ventilate": "普通换气",
            "smart_auto": "智慧自动"
        }
        # Home Assistant 的 speed_count 只统计非关闭档位（0% 固定表示关闭）。
        # 手动百分比档位共 6 个：微风(16%)、超低(33%)、低风(50%)、中风(66%)、高风(83%)、超高(100%)；
        # 自动档通过“风速档位”选择实体单独提供。
        self._attr_speed_count = len(FRESH_AIR_FAN_MANUAL_SPEEDS)
        
        # 定时选项列表
        self._timer_options = self._api.get_timer_options()
        # 初始化定时状态
        self._timer_preset_mode = "关闭"
        self._last_timer_cancel_time = 0
        
        # 定时相关属性
        self._attr_extra_state_attributes = {
            "timer_status": "off",
            "timer_hours": 0,
            "timer_option": "关闭",
            "timer_preset_modes": self._timer_options
        }
        
        # 设置实体图标
        self._attr_icon = "mdi:air-filter"

    @property
    def device_info(self):
        """
        返回设备信息

        返回:
            dict: 设备信息字典，用于将实体关联到设备
        """
        # 使用显示名称（房间+设备类型）
        device_name = self._api.display_name if self._api.display_name else "新风系统"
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

    def _after_command(self):
        """立即刷新界面并安排设备状态回读。"""
        update = getattr(self.coordinator, "async_update_from_client", None)
        if update:
            update(self._device_id)
        self.async_write_ha_state()

    @property
    def is_on(self):
        """
        返回设备是否开启

        检查设备的电源状态。

        返回:
            bool: 开启返回True
        """
        status = self.coordinator.get_device_status(self._device_id)
        return status.get("power_on", False)

    def _get_fan_speed_info(self):
        """返回当前风速档位信息。"""
        status = self.coordinator.get_device_status(self._device_id)
        fan_speed = status.get("fan_speed", "auto")
        speed_id = FRESH_AIR_FAN_SPEED_BY_KEY.get(fan_speed)
        if speed_id is None:
            speed_id = status.get("fan_speed_id", 0)
        return FRESH_AIR_FAN_SPEEDS.get(speed_id, FRESH_AIR_FAN_SPEEDS[0])

    @property
    def percentage(self):
        """
        返回当前风速百分比

        手动档位映射为 16/33/50/66/83/100。
        自动档和关闭状态在 Home Assistant 中对应 0（自动档可通过额外属性
        fan_speed_name / 风速档位选择实体查看和设置）。

        返回:
            int: 风速百分比（0-100）
        """
        percentage = self._get_fan_speed_info()["percentage"]
        return percentage if percentage is not None else 0

    @property
    def extra_state_attributes(self):
        """返回额外状态属性，补充风速档位名称。"""
        speed_info = self._get_fan_speed_info()
        status = self.coordinator.get_device_status(self._device_id)
        attributes = dict(self._attr_extra_state_attributes)
        attributes.update({
            "fan_speed": speed_info["key"],
            "fan_speed_name": speed_info["name"],
            "fan_speed_percentage": speed_info["percentage"],
        })
        # 定时信息以协调器中的设备状态为准，便于与其他实体同步
        for key in ("timer_status", "timer_hours", "timer_option"):
            if key in status:
                attributes[key] = status[key]
        return attributes

    @property
    def preset_mode(self):
        """
        返回当前预设模式

        获取设备的当前运行模式。

        返回:
            str: 当前模式（节能新风/循环净化/普通换气/智慧自动）
        """
        status = self.coordinator.get_device_status(self._device_id)
        mode = status.get("mode", "energy_save")
        # 将英文模式转换为中文
        return self._preset_mode_reverse_map.get(mode, "节能新风")
    
    @property
    def timer_preset_mode(self):
        """
        返回当前定时预设模式

        获取设备的当前定时设置。

        返回:
            str: 当前定时选项（如"关闭"、"1小时"等）
        """
        # 从协调器获取定时信息，与APP同步
        status = self.coordinator.get_device_status(self._device_id)

        # 首先检查本地定时状态
        if hasattr(self._api, 'fan_speed_lookup'):  # 新风系统
            # 优先使用协调器状态（由云端 remainTime 同步），否则用本地额外属性
            return status.get(
                "timer_option",
                self._attr_extra_state_attributes.get("timer_option", "关闭")
            )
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

    async def async_turn_on(self, percentage: int = None, preset_mode: str = None):
        """
        开启新风系统

        开启设备电源，并可选择性地设置风速和模式。

        参数:
            percentage: 风速百分比（可选）
            preset_mode: 预设模式（可选）
        """
        # 当设备状态改变时，取消已有的定时任务（无定时时不会发云端请求）
        await self.async_cancel_timer()
        
        success = await self._api.turn_on()
        if not success:
            raise HomeAssistantError("开启新风系统失败")
        
        # 如果指定了风速，直接设置一次，避免重复取消定时/重复写状态
        if percentage is not None:
            if percentage > 0:
                await self._async_apply_percentage(percentage)
            else:
                await self.async_turn_off()
                return

        # 如果指定了模式，设置模式
        if preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)

        # 由于我们现在有了本地状态管理和状态变化通知，不需要手动刷新
        # 操作成功后，本地状态会立即更新并通知协调器
        self._after_command()

    async def async_turn_off(self, **kwargs):
        """
        关闭新风系统

        关闭设备电源。
        """
        # 当设备状态改变时，取消定时任务
        await self.async_cancel_timer()
        
        success = await self._api.turn_off()
        # 由于我们现在有了本地状态管理和状态变化通知，不需要手动刷新
        # 操作成功后，本地状态会立即更新并通知协调器
        # 但为了确保界面立即更新，我们调用 async_write_ha_state()
        if success:
            self._after_command()
        else:
            raise HomeAssistantError("关闭新风系统失败")

    async def async_set_percentage(self, percentage: int):
        """
        设置风速百分比

        将百分比映射到最接近的手动风速档位。
        按照 Home Assistant 约定，percentage 为 0 表示关闭设备；
        自动风速请通过“风速档位”选择实体设置。

        参数:
            percentage: 风速百分比（0-100）
        """
        if percentage <= 0:
            await self.async_turn_off()
            return

        # 当设备状态改变时，取消定时任务（无定时时不会发云端请求）
        await self.async_cancel_timer()
        await self._async_apply_percentage(percentage)
        self._after_command()

    async def _async_apply_percentage(self, percentage: int):
        """应用风速百分比到最接近的手动档位（不处理定时取消）。"""
        percentage = min(int(percentage), 100)
        # 选择百分比最接近的手动档位，兼容前端按步进取整后的百分比
        speed_id, speed_info = min(
            FRESH_AIR_FAN_MANUAL_SPEEDS,
            key=lambda item: abs(item[1]["percentage"] - percentage),
        )

        # 调用API设置风速
        success = await self._api.set_fan_speed(speed_id)
        if success:
            _LOGGER.debug(
                f"风速设置成功: {speed_info['name']}({speed_info['percentage']}%)"
            )
        else:
            _LOGGER.error(f"风速设置失败: {speed_info['name']}")
            raise HomeAssistantError(
                f"设置风速失败: {speed_info['name']}({speed_info['percentage']}%)"
            )

    async def async_set_preset_mode(self, preset_mode: str):
        """
        设置预设模式

        将预设模式名称映射到对应的API模式ID。

        参数:
            preset_mode: 预设模式（节能新风/循环净化/普通换气/智慧自动）
        """
        # 将中文模式转换为英文
        if preset_mode in self._preset_mode_map:
            preset_mode_en = self._preset_mode_map[preset_mode]
        else:
            preset_mode_en = preset_mode
        
        # 模式映射表（模式名称 -> API值）
        mode_map = {
            "energy_save": 0,   # 节能
            "circulation": 1,   # 循环
            "ventilate": 2,     # 通风
            "smart_auto": 3     # 智能
        }
        mode_id = mode_map.get(preset_mode_en, 0)

        # 调用API设置模式
        success = await self._api.set_mode(mode_id)
        if success:
            _LOGGER.debug(f"预设模式设置成功: {preset_mode}")
            # 由于我们现在有了本地状态管理和状态变化通知，不需要等待API响应
            # 操作成功后，本地状态会立即更新并通知协调器
            self._after_command()
        else:
            _LOGGER.error(f"预设模式设置失败: {preset_mode}")
            raise HomeAssistantError(f"设置预设模式失败: {preset_mode}")

    async def async_set_timer_preset(self, preset_mode: str):
        """
        设置定时预设模式

        参数:
            preset_mode: 定时选项（如 "0.5小时", "1小时", "关闭"）
        """
        if preset_mode == "关闭":
            # 取消定时
            success = await self.async_cancel_timer(force=True)
            if not success:
                raise HomeAssistantError("取消定时失败")
            self._attr_extra_state_attributes.update({"timer_option": "关闭"})
            self._timer_preset_mode = "关闭"
            self._after_command()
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
                self._attr_extra_state_attributes.update({
                    "timer_status": "on",
                    "timer_hours": hours,
                    "timer_option": preset_mode
                })
                self._timer_preset_mode = preset_mode
                self._after_command()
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
            self._timer_preset_mode = option
            self._after_command()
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
        if time.time() - self._last_timer_cancel_time < 60:
            return False
        status = self.coordinator.get_device_status(self._device_id)
        if status.get("timer_status") == "on":
            return True
        if status.get("timer_option", "关闭") != "关闭":
            return True
        try:
            return float(status.get("remain_time", 0) or 0) > 0
        except (TypeError, ValueError):
            return False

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
            self._timer_preset_mode = "关闭"
            return True

        success = await self._api.cancel_countdown_timer()
        if success:
            self._last_timer_cancel_time = time.time()
            self._attr_extra_state_attributes.update({
                "timer_status": "off",
                "timer_hours": 0,
                "timer_option": "关闭"
            })
            self._timer_preset_mode = "关闭"
            _LOGGER.debug("取消定时成功")
        else:
            _LOGGER.error("取消定时失败")
        # 取消定时不需要立即刷新设备状态，因为定时是通过云端API设置的
        # 设备状态中不包含定时信息，刷新会导致定时状态丢失
        return success


