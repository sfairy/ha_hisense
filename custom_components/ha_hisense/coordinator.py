"""
海信爱家数据更新协调器模块

统一管理所有设备的状态更新，并在命令下发后尽快回读设备状态。
"""
import asyncio
import logging
import time
from datetime import timedelta

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

DEFAULT_UPDATE_INTERVAL = 10
FAST_UPDATE_INTERVAL = 1


class HisenseDataUpdateCoordinator(DataUpdateCoordinator):
    """海信设备数据更新协调器。"""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        devices: dict,
        update_interval: int = DEFAULT_UPDATE_INTERVAL,
    ):
        self.entry_id = entry_id
        self.devices = devices
        self.last_success_times = {}
        self._cancel_readback = {}

        entry = hass.config_entries.async_get_entry(entry_id)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry_id}",
            update_interval=timedelta(seconds=update_interval),
        )

        for device_id, api in devices.items():
            api.subscribe_state_change(
                lambda status, did=device_id: self._on_device_state_changed(did)
            )
            api.subscribe_property_change(
                "power_on",
                lambda prop, value, did=device_id: self._on_device_property_changed(
                    did, prop, value
                ),
            )
            api.subscribe_property_change(
                "temperature",
                lambda prop, value, did=device_id: self._on_device_property_changed(
                    did, prop, value
                ),
            )
            api.subscribe_property_change(
                "fan_mode",
                lambda prop, value, did=device_id: self._on_device_property_changed(
                    did, prop, value
                ),
            )
            api.subscribe_property_change(
                "hvac_mode",
                lambda prop, value, did=device_id: self._on_device_property_changed(
                    did, prop, value
                ),
            )

    def _on_device_state_changed(self, device_id):
        if device_id not in self.devices:
            return
        api = self.devices[device_id]
        status = api.get_status().copy()
        previous = (self.data or {}).get(device_id, {})
        status.setdefault("available", previous.get("available", True))
        updated_data = dict(self.data or {})
        updated_data[device_id] = status
        self.data = updated_data
        self.async_update_listeners()
        _LOGGER.debug(f"设备 {device_id} 状态变化，已通知所有实体更新")

    def _on_device_property_changed(self, device_id, property_name, value):
        self._on_device_state_changed(device_id)

    def async_update_from_client(self, device_id=None):
        """命令下发后立即用本地乐观状态更新界面，并在稍后回读设备真实状态。"""
        updated = dict(self.data or {})
        changed = False
        for did, api in self.devices.items():
            if device_id is not None and did != device_id:
                continue
            if api is None:
                continue
            status = api.get_status().copy()
            previous = (self.data or {}).get(did, {})
            status.setdefault("available", previous.get("available", True))
            if updated.get(did) != status:
                updated[did] = status
                changed = True
        if changed:
            self.async_set_updated_data(updated)
        self._schedule_readback(device_id)

    def _cancel_pending_readback(self, device_id=None):
        keys = [device_id] if device_id is not None else list(self._cancel_readback)
        for key in keys:
            cancel = self._cancel_readback.pop(key, None)
            if cancel is not None:
                try:
                    cancel()
                except Exception:
                    pass

    def _schedule_readback(self, device_id=None, delay=1):
        key = device_id or "__all__"
        cancel = self._cancel_readback.pop(key, None)
        if cancel is not None:
            try:
                cancel()
            except Exception:
                pass

        async def _readback(_now):
            self._cancel_readback.pop(key, None)
            try:
                if device_id is not None:
                    await self.async_refresh_device(device_id, preserve_state=False)
                    api = self.devices.get(device_id)
                    pending_delay = getattr(api, "pending_delay", None) if api else None
                    if pending_delay is not None and pending_delay > 0:
                        self._schedule_readback(device_id, pending_delay + 0.1)
                else:
                    await self.async_refresh()
            except ConfigEntryAuthFailed:
                raise
            except Exception as err:
                _LOGGER.debug(f"命令回读失败: {err}")

        self._cancel_readback[key] = async_call_later(self.hass, delay, _readback)

    async def _async_update_data(self):
        data = {}

        async def update_device(device_id, api):
            try:
                if api is None:
                    _LOGGER.error(f"设备 {device_id} 的API实例为None")
                    if self.data and device_id in self.data:
                        return device_id, self.data[device_id]
                    return device_id, {"power_on": False, "available": False}

                last_update = api.get_last_update_time()
                current_time = time.time()
                if current_time - last_update < 3:
                    _LOGGER.debug(f"设备 {device_id} 最近已更新，跳过本次更新")
                    status = api.get_status().copy()
                    status.setdefault("available", True)
                    return device_id, status

                try:
                    success = await api.check_status(force=True)
                except TypeError:
                    success = await api.check_status()
                if getattr(api, "_last_auth_failure", False) and getattr(
                    getattr(api, "_account", None), "rejected", False
                ):
                    raise ConfigEntryAuthFailed("海信爱家登录凭证已失效")

                if success and hasattr(api, "refresh_energy") and getattr(
                    api, "home_id", None
                ):
                    try:
                        await api.refresh_energy()
                    except Exception as err:
                        _LOGGER.debug(f"设备 {device_id} 能耗读取失败: {err}")

                status = api.get_status().copy()

                # 获取定时信息，用于实体界面显示
                try:
                    if hasattr(api, "fan_speed_lookup"):
                        pass
                    else:
                        last_timer_task = api.get_last_timer()
                        timer_list_task = api.get_timer_list()
                        last_timer = await last_timer_task
                        if last_timer:
                            if (
                                "payload" in last_timer
                                and "data" in last_timer["payload"]
                            ):
                                status["last_timer"] = last_timer["payload"]["data"]
                            elif "data" in last_timer:
                                status["last_timer"] = last_timer["data"]
                        timer_list = await timer_list_task
                        if timer_list:
                            if (
                                "payload" in timer_list
                                and "cloudTimers" in timer_list["payload"]
                            ):
                                status["timer_list"] = timer_list["payload"][
                                    "cloudTimers"
                                ]
                            elif "cloudTimers" in timer_list:
                                status["timer_list"] = timer_list["cloudTimers"]
                except Exception as timer_err:
                    _LOGGER.debug(f"获取设备 {device_id} 定时信息失败: {timer_err}")

                status["available"] = bool(success)
                if success:
                    self.last_success_times[device_id] = time.time()
                _LOGGER.debug(f"设备 {device_id} 状态更新{'成功' if success else '失败'}")
                return device_id, status
            except ConfigEntryAuthFailed:
                raise
            except asyncio.TimeoutError:
                _LOGGER.error(f"设备 {device_id} 状态更新超时")
                if self.data and device_id in self.data:
                    old_status = self.data[device_id].copy()
                    old_status["available"] = False
                    return device_id, old_status
                return device_id, {"power_on": False, "available": False}
            except Exception as err:
                _LOGGER.error(f"设备 {device_id} 状态更新失败: {err}")
                if self.data and device_id in self.data:
                    old_status = self.data[device_id].copy()
                    old_status["available"] = False
                    return device_id, old_status
                return device_id, {"power_on": False, "available": False}

        try:
            tasks = [
                update_device(device_id, api)
                for device_id, api in self.devices.items()
            ]
            results = await asyncio.gather(*tasks, return_exceptions=True)

            for result in results:
                if isinstance(result, ConfigEntryAuthFailed):
                    raise result
                if isinstance(result, Exception):
                    _LOGGER.error(f"设备更新任务失败: {result}")
                    continue
                device_id, status = result
                data[device_id] = status
            return data
        except ConfigEntryAuthFailed:
            raise
        except Exception as err:
            _LOGGER.error(f"更新所有设备状态失败: {err}")
            if self.data:
                return self.data
            return {}

    def get_device_status(self, device_id: str) -> dict:
        if self.data is None:
            return {}
        return self.data.get(device_id, {})

    async def async_refresh_device(self, device_id: str, preserve_state: bool = False):
        """强制刷新指定设备的状态。"""
        if device_id not in self.devices:
            return False
        try:
            api = self.devices[device_id]
            if api is None:
                _LOGGER.error(f"设备 {device_id} 的API实例为None")
                return False

            current_status = api.get_status().copy()
            try:
                success = await api.check_status(force=True)
            except TypeError:
                success = await api.check_status()
            if getattr(api, "_last_auth_failure", False) and getattr(
                getattr(api, "_account", None), "rejected", False
            ):
                raise ConfigEntryAuthFailed("海信爱家登录凭证已失效")

            if success and hasattr(api, "refresh_energy") and getattr(
                api, "home_id", None
            ):
                try:
                    await api.refresh_energy()
                except Exception as err:
                    _LOGGER.debug(f"设备 {device_id} 能耗读取失败: {err}")

            api_status = api.get_status().copy()
            api_status["available"] = bool(success)
            if success:
                self.last_success_times[device_id] = time.time()

            try:
                if hasattr(api, "fan_speed_lookup"):
                    pass
                else:
                    last_timer = await api.get_last_timer()
                    if last_timer:
                        if (
                            "payload" in last_timer
                            and "data" in last_timer["payload"]
                        ):
                            api_status["last_timer"] = last_timer["payload"]["data"]
                        elif "data" in last_timer:
                            api_status["last_timer"] = last_timer["data"]
                    timer_list = await api.get_timer_list()
                    if timer_list:
                        if (
                            "payload" in timer_list
                            and "cloudTimers" in timer_list["payload"]
                        ):
                            api_status["timer_list"] = timer_list["payload"][
                                "cloudTimers"
                            ]
                        elif "cloudTimers" in timer_list:
                            api_status["timer_list"] = timer_list["cloudTimers"]
            except Exception as timer_err:
                _LOGGER.debug(f"获取设备 {device_id} 定时信息失败: {timer_err}")

            updated_data = dict(self.data or {})
            if preserve_state:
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
            await self.async_set_updated_data(updated_data)
            return bool(success)
        except ConfigEntryAuthFailed:
            raise
        except Exception as err:
            _LOGGER.error(f"设备 {device_id} 强制刷新失败: {err}")
            return False

    async def async_refresh_all_devices(self):
        for device_id in self.devices:
            await self.async_refresh_device(device_id)


async def async_setup_coordinator(
    hass: HomeAssistant,
    entry_id: str,
    devices: dict,
    update_interval: int = DEFAULT_UPDATE_INTERVAL,
):
    """设置数据更新协调器。"""
    coordinator = HisenseDataUpdateCoordinator(
        hass=hass,
        entry_id=entry_id,
        devices=devices,
        update_interval=update_interval,
    )
    await coordinator.async_config_entry_first_refresh()
    return coordinator
