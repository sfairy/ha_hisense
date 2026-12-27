"""海信爱家 AIHome 云接口客户端。

认证协议、令牌刷新、设备发现与设备控制格式对齐 manymuch/HisenseHA：
- 登录：https://portal-account.hismarttv.com/mobile/se/signon（AES-256-CBC + X-Sign-For）
- 业务接口：https://iot-aihome.hismarttv.com/4.0/iot/...
"""

from copy import deepcopy
import time
import logging
import json
import aiohttp
import asyncio

# 处理导入，支持作为模块和独立运行两种方式
try:
    from .utils import (
        getXsignFor,
        generate_message_id,
        get_timestamp,
        PORTAL_APP_KEY,
        encrypt_portal_value,
        get_portal_sign,
    )
    from .const import (
        FRESH_AIR_FAN_SPEED_API_VALUES,
        FRESH_AIR_FAN_SPEED_BY_API_VALUE,
        FRESH_AIR_FAN_SPEED_BY_KEY,
        FRESH_AIR_FAN_SPEED_LOOKUP,
    )
except ImportError:
    from utils import (
        getXsignFor,
        generate_message_id,
        get_timestamp,
        PORTAL_APP_KEY,
        encrypt_portal_value,
        get_portal_sign,
    )
    from const import (
        FRESH_AIR_FAN_SPEED_API_VALUES,
        FRESH_AIR_FAN_SPEED_BY_API_VALUE,
        FRESH_AIR_FAN_SPEED_BY_KEY,
        FRESH_AIR_FAN_SPEED_LOOKUP,
    )

_LOGGER = logging.getLogger(__name__)

IOT_BASE_URL = "https://iot-aihome.hismarttv.com"
PORTAL_LOGIN_URL = "https://portal-account.hismarttv.com/mobile/se/signon"
CONTROL_APP_VERSION = "6.2.18.7"
DEFAULT_PARTNER_ID = "1001"
CONTROL_SOURCE_NAME = "smartlifeAppH5"
POWER_SOURCE_NAME = "smartlifeApp"
LABEL_BATCH_SAVE_PATH = "/4.0/iot/devices/label/batchSave"
BUZZER_SOUND_LABEL = "buzzer_sound"
ENERGY_TODAY_PATH = "/4.0/smartHome/databoard/aircondition/todayenergy"


def _stringify(value):
    """新版接口要求 actions 参数值统一为字符串。"""
    if isinstance(value, dict):
        return {str(key): _stringify(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_stringify(item) for item in value]
    if isinstance(value, (bool, int, float)):
        return str(value)
    return value


def _as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _as_number(value):
    try:
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    return int(number) if number.is_integer() else number


def _as_bool(value):
    if isinstance(value, str):
        return value.lower() in {"1", "true", "on"}
    return bool(value)


def _as_flag(value):
    """Treat unsupported markers and non-binary fields as unknown."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in ("0", "off", "false"):
        return False
    if text in ("1", "on", "true"):
        return True
    return None


def _build_iot_read_body(access_token, customer_id, payload, source_type=3):
    body = {
        "lastUpdateTime": 0,
        "accessToken": access_token or "",
        "appVersion": "",
        "openId": "",
        "version": "1.0",
        "deviceType": 2,
        "appType": 100,
        "versionCode": "101",
        "adaptertRank": 720,
        "_": get_timestamp(),
        "header": {"messageId": generate_message_id()},
        "payload": {
            "customerId": str(customer_id or ""),
            "sourceType": source_type,
            **payload,
        },
    }
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False)


def _build_iot_execute_body(
    access_token, customer_id, device_id, partner_id, actions, source_name=None
):
    body = {
        "appVersion": CONTROL_APP_VERSION,
        "payload": {
            "exclusionFlag": 1,
            "sourceType": 20,
            "customerId": str(customer_id or ""),
            "partnerId": str(partner_id or DEFAULT_PARTNER_ID),
            "deviceId": str(device_id),
            "actions": _stringify(actions),
        },
        "appType": 1,
        "header": {"messageId": generate_message_id()},
        "sourceName": source_name or CONTROL_SOURCE_NAME,
        "accessToken": access_token or "",
    }
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False)


def _is_auth_failure(result) -> bool:
    if not isinstance(result, dict):
        return False
    if result.get("httpCode") in (401, 403):
        return True
    nodes = [result]
    for key in ("payload", "response", "data"):
        if isinstance(result.get(key), dict):
            nodes.append(result[key])
    codes = {
        str(node[key]).lower()
        for node in nodes
        for key in ("errorCode", "resultCode", "httpCode", "tokenErrorCode")
        if node.get(key) is not None
    }
    if codes & {"401", "403"}:
        return True
    payload = result.get("payload") if isinstance(result.get("payload"), dict) else {}
    if payload.get("status") == "SUCCESS":
        return False
    reason = " ".join(
        str(node.get(key, ""))
        for node in nodes
        for key in ("status", "errorCode", "errorDesc", "message", "desc")
    ).lower()
    return any(
        word in reason
        for word in (
            "token",
            "unauthor",
            "authentication",
            "登录过期",
            "令牌",
            "鉴权",
            "illegal",
        )
    )


async def _post_iot_json(session, url, body_str):
    from aiohttp import ClientTimeout

    headers = {
        "Content-Type": "application/json; charset=UTF-8",
        "Accept": "application/json",
        "User-Agent": "okhttp/4.10.0",
        "appKey": PORTAL_APP_KEY,
        "X-Sign-For": get_portal_sign(body_str),
    }
    timeout = ClientTimeout(total=30, connect=10)
    try:
        async with session.post(url, headers=headers, data=body_str, timeout=timeout) as response:
            if response.status in (401, 403):
                _LOGGER.warning(f"请求被拒绝，HTTP状态码: {response.status}")
                return {"httpCode": response.status}
            if response.status != 200:
                _LOGGER.error(f"请求失败，HTTP状态码: {response.status}")
                return None
            result = await response.json()
            if not isinstance(result, dict):
                _LOGGER.error(f"接口返回无效响应格式: {result}")
                return None
            return result
    except asyncio.TimeoutError:
        _LOGGER.error("请求超时")
        return None
    except aiohttp.ClientError as e:
        _LOGGER.error(f"HTTP客户端错误: {type(e).__name__}: {e}")
        return None
    except Exception as e:
        _LOGGER.error(f"请求异常: {type(e).__name__}: {e}")
        return None


class AIHomeAuthError(Exception):
    """账号需要重新认证。"""


class HisenseAccount:
    """共享账号令牌管理：新版接口通过账号密码重新登录刷新令牌。"""

    def __init__(
        self,
        session,
        username=None,
        password=None,
        access_token=None,
        refresh_token=None,
        customer_id=None,
    ):
        self.session = session
        self.username = username
        self.password = password
        self.access_token = access_token
        self.refresh_token = refresh_token
        self.customer_id = str(customer_id) if customer_id not in (None, "") else None
        self._lock = asyncio.Lock()
        self._listeners = []
        self.rejected = False

    def add_listener(self, callback):
        if callback not in self._listeners:
            self._listeners.append(callback)

    def remove_listener(self, callback):
        if callback in self._listeners:
            self._listeners.remove(callback)

    def update_credentials(
        self,
        username=None,
        password=None,
        access_token=None,
        refresh_token=None,
        customer_id=None,
    ):
        if username:
            self.username = username
        if password:
            self.password = password
        if access_token:
            self.access_token = access_token
        if refresh_token:
            self.refresh_token = refresh_token
        if customer_id not in (None, ""):
            self.customer_id = str(customer_id)
        self.rejected = False

    def _notify(self):
        for callback in tuple(self._listeners):
            try:
                callback(self.access_token, self.refresh_token, self.customer_id)
            except Exception as e:
                _LOGGER.error(f"令牌更新通知失败: {e}")

    async def refresh(self, force=False, previous_token=None):
        if self.rejected:
            return False
        if self.access_token and not force:
            return True

        async with self._lock:
            if self.access_token and (
                not force
                or (previous_token is not None and self.access_token != previous_token)
            ):
                return True
            if self.rejected:
                return False

            if self.username and self.password:
                try:
                    login_result = await HiSenseLogin(session=self.session).login(
                        self.username, self.password
                    )
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    _LOGGER.warning("刷新令牌时连接海信服务器失败")
                    return False
                if not login_result:
                    self.rejected = True
                    return False
                access_token, refresh_token, customer_id = login_result
                if self.customer_id and customer_id and self.customer_id != str(customer_id):
                    self.rejected = True
                    return False
                self.access_token = access_token
                self.refresh_token = refresh_token
                if customer_id:
                    self.customer_id = str(customer_id)
                self.rejected = False
                self._notify()
                return True

            return await self._legacy_refresh()

    async def _legacy_refresh(self):
        if not self.refresh_token:
            _LOGGER.error("缺少账号密码或刷新令牌，无法刷新访问令牌")
            return False
        refresh_data = {
            "refreshToken": self.refresh_token,
            "appKey": "2",
            "format": "1",
        }
        headers = {
            "Host": "bas-wg.hismarttv.com",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "JHKMain/6.4.0 (iPhone; iOS 26.3.1; Scale/3.00)",
            "Accept": "*/*",
        }
        try:
            async with self.session.post(
                "https://bas-wg.hismarttv.com/aaa/refresh_token2",
                headers=headers,
                data=refresh_data,
            ) as response:
                result = await response.json()
                if "data" in result and "token" in result["data"]:
                    self.access_token = result["data"]["token"]
                    self._notify()
                    return True
                if isinstance(result, list) and result and "token" in result[0]:
                    self.access_token = result[0]["token"]
                    self._notify()
                    return True
                _LOGGER.error(f"刷新token失败，响应格式错误: {result}")
                return False
        except Exception as e:
            _LOGGER.error(f"刷新token失败: {e}")
            return False


class HisenseDeviceBase:
    """海信设备基类

    提供设备认证、请求发送、状态更新和事件订阅等基础能力。
    """

    PENDING_CONTROL_TTL = 8.0

    def __init__(
        self,
        wifi_id,
        device_id,
        refresh_token,
        session,
        customer_id=None,
        home_id=None,
        product_code=None,
        access_token=None,
        room_name=None,
        display_name=None,
        partner_id=None,
        username=None,
        password=None,
        account=None,
    ):
        self.wifi_id = wifi_id
        self.device_id = str(device_id)
        self.session = session
        self._account = account or HisenseAccount(
            session,
            username=username,
            password=password,
            access_token=access_token,
            refresh_token=refresh_token,
            customer_id=customer_id,
        )
        self._account.add_listener(self._on_account_refresh)
        self.refresh_token = self._account.refresh_token
        self.access_token = self._account.access_token
        self.customer_id = self._account.customer_id
        self.home_id = home_id
        self.product_code = product_code
        self.partner_id = str(partner_id or DEFAULT_PARTNER_ID)
        self.room_name = room_name
        self.display_name = display_name
        self.cloud_device_id = self.device_id
        self.headers = {
            "Host": "iot-aihome.hismarttv.com",
            "Content-Type": "application/json; charset=UTF-8",
            "Accept": "application/json",
            "User-Agent": "okhttp/4.10.0",
            "appKey": PORTAL_APP_KEY,
        }
        self.refresh_headers = {
            "Host": "bas-wg.hismarttv.com",
            "Content-Type": "application/x-www-form-urlencoded",
            "Connection": "keep-alive",
            "Accept": "*/*",
            "User-Agent": "JHKMain/6.4.0 (iPhone; iOS 26.3.1; Scale/3.00)",
            "Accept-Language": "zh-Hans-CN;q=1",
            "Accept-Encoding": "gzip, deflate, br",
        }
        self.url_head = f"{IOT_BASE_URL}/4.0/iot"
        self.power_url = f"{self.url_head}/devices/execute"
        self.command_url = f"{self.url_head}/devices/execute"
        self.check_url = f"{self.url_head}/devices/detail"
        self.refresh_url = "https://bas-wg.hismarttv.com/aaa/refresh_token2"

        # 兼容旧代码保留的字段；新版请求使用 real_device_id / cloud_device_id
        self.fixed_device_id = "862fff02fffefff00000fffe53b30aa3fdb331c013166f31a6089802"
        self.real_device_id = self.device_id

        # 设备状态
        self.status = {
            "power_on": False,
        }

        # 状态变化订阅
        self._state_change_handlers = []
        # 属性变化订阅
        self._property_change_handlers = {}
        # 事件订阅
        self._event_handlers = {}

        # 最后更新时间
        self._last_update_time = 0

        # 本地缓存
        self._cache = {}
        self._cache_expiry = 5

        # 按设备串行化云端命令，避免并发请求覆盖新状态
        self._command_lock = asyncio.Lock()
        self._last_response_updated_states = False
        self._last_auth_failure = False
        self._pending_status = {}
        self.on_auth_failure = None

    def _generate_message_id(self):
        """生成消息ID"""
        return generate_message_id()

    def _on_account_refresh(self, access_token, refresh_token, customer_id):
        self.access_token = access_token
        if refresh_token:
            self.refresh_token = refresh_token
        if customer_id:
            self.customer_id = str(customer_id)

    async def refresh(self, force=False, previous_token=None):
        """刷新token；新版接口使用账号密码重新登录获取令牌。"""
        return await self._account.refresh(force=force, previous_token=previous_token)

    def _build_read_body(self, payload, source_type=3):
        return _build_iot_read_body(
            self.access_token, self.customer_id, payload, source_type=source_type
        )

    def _build_execute_body(self, actions, source_name=None):
        return _build_iot_execute_body(
            self.access_token,
            self.customer_id,
            self.cloud_device_id,
            self.partner_id,
            actions,
            source_name=source_name,
        )

    async def _post_iot(self, url, body_str):
        return await _post_iot_json(self.session, url, body_str)

    async def _post_parameters(self, path, parameters):
        """POST 扁平参数体（仪表盘类接口使用）。"""
        body = json.dumps(parameters, separators=(",", ":"), ensure_ascii=False)
        return await self._post_iot(f"{IOT_BASE_URL}{path}", body)

    def _make_execute_data(self, actions, source_name=None):
        return {
            "__action__": "execute",
            "actions": actions or [],
            "source_name": source_name,
        }

    def _make_read_data(self, payload=None):
        return {
            "__action__": "read",
            "payload": dict(
                payload
                if payload is not None
                else {
                    "deviceId": self.cloud_device_id,
                    "partnerId": self.partner_id,
                }
            ),
        }

    @staticmethod
    def _extract_states(payload):
        if not isinstance(payload, dict):
            return None
        device = payload.get("device")
        if isinstance(device, dict) and isinstance(device.get("states"), dict):
            return device["states"]
        if isinstance(payload.get("states"), dict):
            return payload["states"]
        return None

    @property
    def pending_delay(self):
        """等待设备确认乐观状态的剩余秒数。"""
        if not self._pending_status:
            return None
        return max(
            0.0,
            max(expiry for _, expiry in self._pending_status.values()) - time.monotonic(),
        )

    def _set_pending_status(self, updates):
        if not updates:
            return
        expires_at = time.monotonic() + self.PENDING_CONTROL_TTL
        self.update_status(updates)
        for key, value in updates.items():
            self._pending_status[key] = (value, expires_at)

    def _reconcile_pending_status(self, fresh_keys):
        now = time.monotonic()
        changed = False
        for key, (expected, expires_at) in list(self._pending_status.items()):
            if key not in fresh_keys:
                if now < expires_at:
                    if self.status.get(key) != expected:
                        self.status[key] = expected
                        changed = True
                else:
                    self._pending_status.pop(key, None)
                    if key in self.status and self.status.get(key) == expected:
                        self.status.pop(key, None)
                        changed = True
            elif self.status.get(key) == expected:
                self._pending_status.pop(key, None)
            elif now >= expires_at:
                self._pending_status.pop(key, None)
            else:
                if self.status.get(key) != expected:
                    self.status[key] = expected
                    changed = True
        if changed:
            self._last_update_time = time.time()
            self._notify_state_change()

    def _notify_auth_failure(self):
        if self.on_auth_failure:
            try:
                self.on_auth_failure()
            except Exception as e:
                _LOGGER.error(f"鉴权失败回调异常: {e}")

    def _update_extra_from_detail(self, result):
        """子类可覆写：从设备详情中提取额外标签信息。"""
        return set()

    def _apply_states(self, states):
        """子类覆写：将云端 states 写回本地状态，返回已更新字段集合。"""
        return set()

    @staticmethod
    def _label_request_body(
        access_token, device_id, partner_id, label_key, label_value
    ):
        body = {
            "accessToken": access_token,
            "deviceId": str(device_id),
            "header": {
                "languageId": 0,
                "messageId": generate_message_id(),
                "timestamp": get_timestamp(),
            },
            "appVersion": CONTROL_APP_VERSION,
            "payload": {
                "labels": [
                    {
                        "partnerId": str(partner_id),
                        "devId": str(device_id),
                        "labelKey": str(label_key),
                        "labelValue": str(label_value),
                    }
                ]
            },
        }
        return json.dumps(body, separators=(",", ":"), ensure_ascii=False)

    @staticmethod
    def _label_success(body):
        if not isinstance(body, dict):
            return False
        result_code = body.get("resultCode")
        if result_code in (0, "0"):
            return True
        payload = body.get("payload")
        return isinstance(payload, dict) and payload.get("resultCode") in (0, "0")

    async def _send_aihome_action(self, command, params, source_name=None):
        action = {"command": command, "params": params}
        data = self._make_execute_data([action], source_name=source_name)
        return await self._robust_send_command(self.command_url, data)

    async def _set_action(self, command, params, updates, source_name=None):
        """发送动作成功后在设备确认前保持乐观状态。"""
        if not await self._send_aihome_action(command, params, source_name=source_name):
            return False
        self._set_pending_status(updates)
        return True

    async def _send_aihome_label(self, label_key, label_value):
        async def save():
            body = self._label_request_body(
                self.access_token,
                self.cloud_device_id,
                self.partner_id,
                label_key,
                label_value,
            )
            return await self._post_iot(f"{IOT_BASE_URL}{LABEL_BATCH_SAVE_PATH}", body)

        token = self.access_token
        result = await save()
        if _is_auth_failure(result):
            if await self.refresh(force=True, previous_token=token):
                result = await save()
            else:
                self._notify_auth_failure()
                return False
        if self._label_success(result):
            return True
        _LOGGER.error(f"保存设备标签失败: {result}")
        return False

    async def _send_command(self, url, command_data):
        """按新版海信爱家接口格式发送命令或读取设备状态。"""
        if not self.access_token:
            _LOGGER.error("access_token不存在")
            self._last_auth_failure = True
            return False

        self._last_response_updated_states = False
        self._last_auth_failure = False

        kind = command_data.get("__action__")
        if kind == "execute":
            body = _build_iot_execute_body(
                self.access_token,
                self.customer_id,
                self.cloud_device_id,
                self.partner_id,
                command_data.get("actions") or [],
                source_name=command_data.get("source_name"),
            )
        else:
            body = _build_iot_read_body(
                self.access_token,
                self.customer_id,
                command_data.get("payload") or {},
            )

        result = await self._post_iot(url, body)
        if not isinstance(result, dict):
            return False
        if _is_auth_failure(result):
            self._last_auth_failure = True
            payload = result.get("payload") if isinstance(result.get("payload"), dict) else {}
            _LOGGER.warning(
                "海信接口鉴权失败: %s",
                payload.get("errorDesc")
                or result.get("errorDesc")
                or result.get("resultCode")
                or result.get("httpCode"),
            )
            return False

        payload = result.get("payload")
        if isinstance(payload, dict) and payload.get("status") == "SUCCESS":
            states = self._extract_states(payload)
            fresh_keys = set()
            if states:
                fresh_keys = set(self._apply_states(states) or set())
                self._last_response_updated_states = True
            extra = self._update_extra_from_detail(result)
            if extra:
                fresh_keys |= set(extra)
            self._reconcile_pending_status(fresh_keys)
            self._last_update_time = time.time()
            return True

        _LOGGER.error("海信接口请求失败: %s", result)
        return False

    async def _robust_send_command(self, url, command_data):
        async with self._command_lock:
            token = self.access_token
            if await self._send_command(url, command_data):
                return True

            if self._last_auth_failure:
                _LOGGER.info("访问令牌失效，尝试刷新令牌并重试命令")
                if await self.refresh(force=True, previous_token=token):
                    if await self._send_command(url, command_data):
                        return True
                if self._last_auth_failure and self._account.rejected:
                    self._notify_auth_failure()

            _LOGGER.error("命令发送失败")
            return False

    def _apply_local_fallback(self, new_status):
        """云端响应未携带设备状态时，才使用本地请求值兜底更新。"""
        if not self._last_response_updated_states:
            self.update_status(new_status)

    async def check_status(self):
        """检查设备状态"""
        raise NotImplementedError("子类必须实现 check_status 方法")

    def get_status(self):
        """获取设备状态"""
        return self.status

    async def turn_on(self):
        """开启设备"""
        raise NotImplementedError("子类必须实现 turn_on 方法")

    async def turn_off(self):
        """关闭设备"""
        raise NotImplementedError("子类必须实现 turn_off 方法")

    def has_fault(self):
        """检查是否有故障"""
        raise NotImplementedError("子类必须实现 has_fault 方法")

    def get_fault_info(self):
        """获取故障信息"""
        raise NotImplementedError("子类必须实现 get_fault_info 方法")

    def subscribe_state_change(self, handler):
        if handler not in self._state_change_handlers:
            self._state_change_handlers.append(handler)

    def unsubscribe_state_change(self, handler):
        if handler in self._state_change_handlers:
            self._state_change_handlers.remove(handler)

    def subscribe_property_change(self, property_name, handler):
        if property_name not in self._property_change_handlers:
            self._property_change_handlers[property_name] = []
        if handler not in self._property_change_handlers[property_name]:
            self._property_change_handlers[property_name].append(handler)

    def unsubscribe_property_change(self, property_name, handler):
        if property_name in self._property_change_handlers:
            if handler in self._property_change_handlers[property_name]:
                self._property_change_handlers[property_name].remove(handler)
            if not self._property_change_handlers[property_name]:
                del self._property_change_handlers[property_name]

    def subscribe_event(self, event_name, handler):
        if event_name not in self._event_handlers:
            self._event_handlers[event_name] = []
        if handler not in self._event_handlers[event_name]:
            self._event_handlers[event_name].append(handler)

    def unsubscribe_event(self, event_name, handler):
        if event_name in self._event_handlers:
            if handler in self._event_handlers[event_name]:
                self._event_handlers[event_name].remove(handler)
            if not self._event_handlers[event_name]:
                del self._event_handlers[event_name]

    def _notify_state_change(self):
        for handler in self._state_change_handlers:
            try:
                handler(self.status)
            except Exception as e:
                _LOGGER.error(f"状态变化通知失败: {str(e)}")

    def _notify_property_change(self, property_name, old_value, new_value):
        if property_name in self._property_change_handlers:
            for handler in self._property_change_handlers[property_name]:
                try:
                    handler(property_name, new_value)
                except Exception as e:
                    _LOGGER.error(f"属性变化通知失败: {str(e)}")

    def _notify_event(self, event_name, event_data):
        if event_name in self._event_handlers:
            for handler in self._event_handlers[event_name]:
                try:
                    handler(event_name, event_data)
                except Exception as e:
                    _LOGGER.error(f"事件通知失败: {str(e)}")

    def update_status(self, new_status):
        old_status = self.status.copy()

        # 先更新状态，保证监听器读取到的都是最新值
        self.status.update(new_status)
        self._last_update_time = time.time()

        for key, new_value in new_status.items():
            if key in old_status and old_status[key] != new_value:
                self._notify_property_change(key, old_status[key], new_value)

        if old_status != self.status:
            self._notify_state_change()

    def get_last_update_time(self):
        return self._last_update_time

    def _set_cache(self, key, value):
        self._cache[key] = {
            "value": value,
            "timestamp": time.time(),
        }

    def _get_cache(self, key):
        if key not in self._cache:
            return None
        cache_item = self._cache[key]
        if time.time() - cache_item["timestamp"] > self._cache_expiry:
            del self._cache[key]
            return None
        return cache_item["value"]

    def _clear_cache(self, key=None):
        if key is None:
            self._cache.clear()
        elif key in self._cache:
            del self._cache[key]


class HisenseDevice(HisenseDeviceBase):
    """海信设备基类（保留旧类名以兼容）。"""

    pass


class HiSenseLogin:
    def __init__(self, session):
        self.session = session
        self.customer_id = ""
        self.unsupported = []

    def get_timestamp(self):
        return get_timestamp()

    def _generate_message_id(self):
        return generate_message_id()

    async def login(self, username, password):
        """登录并获取访问令牌、刷新令牌和客户ID

        新版接口要求账号密码使用 AES-256-CBC 加密，并携带 appKey 与 X-Sign-For。
        Returns:
            tuple: (access_token, refresh_token, customer_id) 或 None
        """
        timestamp = self.get_timestamp()
        url = PORTAL_LOGIN_URL

        try:
            from aiohttp import ClientTimeout

            body_data = {
                "loginName": encrypt_portal_value(username),
                "signature": encrypt_portal_value(password),
                "serverCode": "9501",
                "distributeId": "2001",
                "termType": 2,
            }
            body = json.dumps(body_data, separators=(",", ":"), ensure_ascii=False)
            params = {
                "lastUpdateTime": "0",
                "version": "1.0",
                "deviceType": "2",
                "appType": "100",
                "versionCode": "101",
                "adaptertRank": "720",
                "_": str(timestamp),
            }
            headers = {
                "Content-Type": "application/json; charset=UTF-8",
                "Accept": "application/json",
                "User-Agent": "okhttp/4.10.0",
                "appKey": PORTAL_APP_KEY,
                "X-Sign-For": get_portal_sign(body),
            }
            _LOGGER.debug(f"尝试登录API地址: {url}")
            timeout = ClientTimeout(total=30, connect=10)
            async with self.session.post(
                url, headers=headers, data=body, params=params, timeout=timeout
            ) as response:
                if response.status != 200:
                    _LOGGER.warning(f"登录API返回错误状态: {response.status}")
                    return None
                result = await response.json()

            if not isinstance(result, dict):
                _LOGGER.warning(f"登录API返回无效响应格式: {result}")
                return None

            data = result.get("data")
            if not isinstance(data, dict):
                _LOGGER.warning(f"登录API返回无效响应格式: {result}")
                return None

            result_code = data.get("resultCode")
            if result_code not in (None, 0, "0"):
                _LOGGER.warning(
                    "登录失败: resultCode=%s, errorCode=%s, errorDesc=%s",
                    result_code,
                    data.get("errorCode"),
                    data.get("errorDesc"),
                )
                return None

            token_info = data.get("tokenInfo")
            if not isinstance(token_info, dict):
                _LOGGER.warning(f"登录响应缺少tokenInfo: {result}")
                return None

            access_token = token_info.get("token")
            refresh_token = token_info.get("refreshToken")
            customer_id = (
                token_info.get("customerId")
                or data.get("customerId")
                or result.get("customerId")
            )
            if not access_token or customer_id in (None, ""):
                _LOGGER.warning("登录响应缺少访问令牌或客户ID")
                return None

            self.customer_id = str(customer_id)
            _LOGGER.info(f"登录成功，customer_id: {self.customer_id}")
            return access_token, refresh_token, self.customer_id

        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise
        except Exception as e:
            _LOGGER.error(f"登录API调用失败: {type(e).__name__}: {e}")

        return None

    async def get_home_id_list(self, access_token, customer_id=None):
        customer_id = str(customer_id or self.customer_id or "")
        if not customer_id:
            _LOGGER.error("customer_id 不能为空")
            return None
        url = f"{IOT_BASE_URL}/4.0/iot/home/list"
        body = _build_iot_read_body(access_token, customer_id, {})
        result = await _post_iot_json(self.session, url, body)
        _LOGGER.debug(f"获取家庭列表API返回响应: {result}")
        if not isinstance(result, dict):
            return None
        if _is_auth_failure(result):
            _LOGGER.error(f"获取家庭列表鉴权失败: {result.get('errorDesc') or result}")
            return None

        payload = result.get("payload") if isinstance(result.get("payload"), dict) else {}
        if payload.get("status") != "SUCCESS":
            _LOGGER.error(f"获取家庭列表失败，状态: {payload.get('status') or result}")
            return None

        home_list = payload.get("homes") or payload.get("homeList") or []
        home_dict = {}
        for home in home_list:
            if not isinstance(home, dict):
                continue
            home_id = home.get("id") or home.get("homeId")
            if home_id is None:
                continue
            home_name = home.get("name") or home.get("homeName") or f"家庭 {home_id}"
            home_dict[str(home_id)] = str(home_name)
        if not home_dict:
            _LOGGER.error(f"获取家庭列表API返回无效响应格式: {result}")
            return None
        return home_dict

    async def get_home_select_options(self, access_token, customer_id=None):
        """与 HisenseHA 保持同名接口。"""
        return await self.get_home_id_list(access_token, customer_id=customer_id)

    # 固定设备ID，用于旧抓包格式兼容
    FIXED_DEVICE_ID = "862fff02fffefff00000fffe53b30aa3fdb331c013166f31a6089802"

    async def get_device_wifi_id_dict(
        self, access_token, home_id, device_keywords="空调", customer_id=None
    ):
        all_devices = await self.get_all_devices(
            access_token, home_id, customer_id=customer_id
        )
        if not all_devices:
            return None
        device_wifi_id_dict = {}
        for group in ("ac", "fresh_air"):
            for device_id, info in (all_devices.get(group) or {}).items():
                device_type_name = info.get("deviceTypeName", "")
                if device_keywords in device_type_name:
                    device_wifi_id_dict[device_id] = {
                        "wifiId": info.get("wifiId", device_id),
                        "deviceTypeName": device_type_name,
                    }
        return device_wifi_id_dict

    async def get_all_devices(
        self, access_token, home_id, refresh_token=None, customer_id=None
    ):
        """获取所有设备，包括空调和新风系统

        兼容新签名 (access_token, home_id, refresh_token, customer_id)
        与旧调用 (access_token, home_id, customer_id=...)。
        """
        if not customer_id:
            _LOGGER.error("customer_id 不能为空")
            return None

        url = f"{IOT_BASE_URL}/4.0/iot/devices/list"
        body = _build_iot_read_body(
            access_token, customer_id, {"homeId": str(home_id)}
        )
        result = await _post_iot_json(self.session, url, body)
        _LOGGER.debug(f"获取所有设备API返回响应: {result}")
        if not isinstance(result, dict):
            return None
        if _is_auth_failure(result):
            _LOGGER.error(f"获取设备列表鉴权失败: {result.get('errorDesc') or result}")
            return None

        payload = result.get("payload") if isinstance(result.get("payload"), dict) else {}
        if payload.get("status") != "SUCCESS":
            _LOGGER.error(
                f"获取所有设备失败，状态: {payload.get('status') or result.get('errorDesc')}"
            )
            return None

        device_list = payload.get("devices") or []
        devices = {
            "ac": {},
            "fresh_air": {},
            "customer_id": str(customer_id),
        }
        self.unsupported = []
        for device in device_list:
            if not isinstance(device, dict):
                continue
            device_id = device.get("deviceId")
            if not device_id:
                continue
            device_id = str(device_id)
            product = (
                device.get("product") if isinstance(device.get("product"), dict) else {}
            )
            device_type_name = (
                product.get("name") or device.get("deviceTypeName") or ""
            )
            category_code = str(device.get("categoryCode") or "")

            wifi_id = device.get("wifiId") or device.get("comModuleId") or device_id
            product_code = product.get("code") or device.get("productCode")
            device_name = (
                device.get("deviceName")
                or device.get("name")
                or product.get("name")
                or ""
            )
            room_name = device.get("roomName", "")
            if not room_name:
                for key in ("room", "location"):
                    value = device.get(key)
                    if isinstance(value, dict):
                        room_name = value.get("name", "")
                    elif isinstance(value, str):
                        room_name = value
                    if room_name:
                        break
            if not room_name:
                room_name = device.get("address", "")
            if not room_name:
                room_name = f"区域{device_id[-4:]}"

            if room_name and device_name:
                display_name = f"{room_name}{device_name}"
            elif room_name:
                display_name = f"{room_name}{device_type_name}"
            elif device_name:
                display_name = device_name
            else:
                display_name = f"{device_type_name}_{device_id[-4:]}"

            partner = (
                device.get("partner") if isinstance(device.get("partner"), dict) else {}
            )
            partner_id = str(
                partner.get("id") or device.get("partnerId") or DEFAULT_PARTNER_ID
            )

            device_info = {
                "wifiId": str(wifi_id or ""),
                "deviceTypeName": device_type_name,
                "deviceId": device_id,
                "customerId": str(customer_id),
                "productCode": product_code,
                "roomName": room_name,
                "deviceName": device_name,
                "displayName": display_name,
                "partnerId": partner_id,
            }

            category_lower = category_code.lower()
            matched = False
            if (
                "aircondition" in category_lower
                or category_lower == "ac"
                or "air_condition" in category_lower
            ):
                devices["ac"][device_id] = device_info
                matched = True
            elif "freshair" in category_lower or "fresh_air" in category_lower:
                devices["fresh_air"][device_id] = device_info
                matched = True
            elif "空调" in device_type_name:
                devices["ac"][device_id] = device_info
                matched = True
            elif "新风" in device_type_name or "空气" in device_type_name:
                devices["fresh_air"][device_id] = device_info
                matched = True
            elif "air" in category_lower:
                devices["fresh_air"][device_id] = device_info
                matched = True
            if not matched:
                self.unsupported.append(
                    {"category": category_code, "product": product_code}
                )
                _LOGGER.debug(
                    f"未适配设备: {device_type_name}, 类别代码: {category_code}"
                )

        return devices


class HiSenseAC(HisenseDevice):
    """海信空调：状态解析与命令协议对齐 HisenseHA devices/ac.py。"""

    _HVAC_MODES = {0: "fan_only", 1: "heat", 2: "cool", 3: "dry", 4: "auto"}
    _FAN_MODES = {1: "diffuse", 2: "low", 3: "medium", 4: "high"}

    def __init__(
        self,
        wifi_id,
        device_id,
        refresh_token,
        session,
        customer_id=None,
        home_id=None,
        product_code="hitachi_cat1_ac_default",
        access_token=None,
        room_name=None,
        display_name=None,
        partner_id=None,
        username=None,
        password=None,
        account=None,
    ):
        super().__init__(
            wifi_id,
            device_id,
            refresh_token,
            session,
            customer_id,
            home_id,
            product_code,
            access_token,
            room_name,
            display_name,
            partner_id=partner_id,
            username=username,
            password=password,
            account=account,
        )

        self.timer_add_url = f"{self.url_head}/cloudTimers/add"
        self.timer_update_url = f"{self.url_head}/cloudTimers/update"
        self.timer_delete_url = f"{self.url_head}/cloudTimers/delete"
        self.timer_list_url = f"{self.url_head}/cloudTimers/list"
        self.timer_get_last_url = f"{self.url_head}/cloudTimers/getLast"

        self.climate_min_temp = 16
        self.climate_max_temp = 32
        self.custom_limits = False
        self.reported_limits = None
        self._vertical_field = None

        self.status.update(
            {
                "hvac_mode": "off",
                "hvac_mode_id": None,
                "temperature": 16,
                "desired_temperature": 16,
                "current_temperature": 0,
                "indoor_temperature": None,
                "fan_mode": "auto",
                "fan_mode_id": None,
                "auto_wind": False,
                "fault": "0",
                "fault_central_ac": "--",
                "ventilation_fault": "0",
            }
        )
        # 兼容依赖旧查找表的代码
        self.hvac_mode_lookup = {
            0: "FAN_ONLY",
            1: "HEAT",
            2: "COOL",
            3: "DRY",
            4: "AUTO",
        }
        self.fan_mode_lookup = {
            1: "DIFFUSE",
            2: "LOW",
            3: "MEDIUM",
            4: "HIGH",
        }

    def _update_from_states(self, states):
        """解析详情 states，同时写入新旧两套字段名。"""
        new_status = {}
        if states.get("upDownWindFullControl") not in (None, "", "--"):
            self._vertical_field = "upDownWindFullControl"
        elif "upDownWind" in states and self._vertical_field is None:
            self._vertical_field = "upDownWind"

        field_map = (
            ("onlineStatus", "online_status", str),
            ("powerStatus", "power_on", _as_flag),
            ("modes", "hvac_mode_id", _as_int),
            ("workMode", "hvac_mode_id", _as_int),
            ("mode", "hvac_mode_id", _as_int),
            ("setTemperature", "desired_temperature", _as_number),
            ("desiredTemperature", "desired_temperature", _as_number),
            ("realTemperature", "indoor_temperature", _as_number),
            ("indoorTemperature", "indoor_temperature", _as_number),
            ("windSpeed", "fan_mode_id", _as_int),
            ("screenSwitch", "screen_on", _as_flag),
            ("heatSwitch", "aux_heat", _as_flag),
            ("natrueWind", "nature_wind", _as_flag),
            ("natureWind", "nature_wind", _as_flag),
            ("autoWind", "auto_wind", _as_flag),
            ("leftRightWind", "left_right_wind", _as_int),
            ("leftRightWindFullControl", "left_right_wind_full_control", _as_flag),
            ("fastCoolHeatSwitch", "fast_cool_heat", _as_flag),
            (self._vertical_field, "up_down_wind", _as_flag),
            ("ventilationWindSwitch", "fresh_air", _as_flag),
            ("autoVentilationWind", "fresh_air_auto", _as_flag),
            ("ventilationWindSpeed", "fresh_air_speed", _as_int),
            ("ventilationModes", "fresh_air_mode", _as_int),
            ("realTimePower", "real_time_power", _as_number),
            ("compressorFrequency", "compressor_frequency", _as_number),
            ("humidity", "indoor_humidity", _as_number),
            ("fault", "fault", str),
            ("Fault.CentralAC", "fault_central_ac", str),
            ("VentilationFault", "ventilation_fault", str),
        )
        for field, key, convert in field_map:
            if not field or field not in states or key in new_status:
                continue
            raw = states[field]
            if raw in (None, "--", ""):
                self.status.pop(key, None)
                continue
            try:
                value = convert(raw)
            except (TypeError, ValueError, OverflowError):
                value = None
            if value is None:
                self.status.pop(key, None)
                continue
            new_status[key] = value

        if "hvac_mode_id" in new_status:
            mode = self._HVAC_MODES.get(new_status["hvac_mode_id"])
            if mode is not None:
                new_status["hvac_mode"] = mode
        if "desired_temperature" in new_status:
            new_status["temperature"] = new_status["desired_temperature"]
        if "indoor_temperature" in new_status:
            new_status["current_temperature"] = new_status["indoor_temperature"]
        if new_status.get("auto_wind"):
            new_status["fan_mode"] = "auto"
        elif "fan_mode_id" in new_status:
            fan_mode = self._FAN_MODES.get(new_status["fan_mode_id"])
            if fan_mode is not None:
                new_status["fan_mode"] = fan_mode

        low = _as_int(states.get("minSetTemperature"))
        high = _as_int(states.get("maxSetTemperature"))
        if low is not None and high is not None and 0 <= low < high <= 100:
            self.reported_limits = (low, high)
            if not self.custom_limits:
                self.climate_min_temp, self.climate_max_temp = low, high

        if "onlineStatus" in states:
            new_status["online"] = str(states["onlineStatus"]).strip() in {
                "1",
                "true",
                "True",
                "online",
            }

        self.status.update(new_status)
        return set(new_status)

    def _apply_states(self, states):
        updated = self._update_from_states(states)
        return updated

    def _update_extra_from_detail(self, result):
        value = self._find_label_value(result, BUZZER_SOUND_LABEL)
        if value is None:
            return set()
        self.status["prompt_sound"] = _as_bool(value)
        return {"prompt_sound"}

    @staticmethod
    def _find_label_value(node, label_key):
        if isinstance(node, dict):
            if node.get("labelKey") == label_key:
                return node.get("labelValue")
            if node.get("key") == label_key:
                return node.get("value")
            for value in node.values():
                found = HiSenseAC._find_label_value(value, label_key)
                if found is not None:
                    return found
        elif isinstance(node, list):
            for value in node:
                found = HiSenseAC._find_label_value(value, label_key)
                if found is not None:
                    return found
        return None

    def _parse_work_mode(self, mode_value) -> str:
        mode_id = _as_int(mode_value)
        if mode_id is not None:
            return self._HVAC_MODES.get(mode_id, "off")
        return str(mode_value or "off")

    def _parse_wind_speed(self, speed_value) -> str:
        speed_id = _as_int(speed_value)
        if speed_id is not None:
            return self._FAN_MODES.get(speed_id, "auto")
        return str(speed_value or "auto")

    async def _set_power(self, enabled):
        return await self._set_action(
            "connector.device.command.Power",
            {"onAndOff": {"code": "On" if enabled else "Off"}},
            {"power_on": bool(enabled)},
            source_name=POWER_SOURCE_NAME,
        )

    async def turn_on(self):
        return await self._set_power(True)

    async def turn_off(self):
        return await self._set_power(False)

    async def set_temperature(self, temperature):
        if self.reported_limits:
            low, high = self.reported_limits
            if not low <= temperature <= high:
                return False
        if not self.climate_min_temp <= temperature <= self.climate_max_temp:
            return False
        return await self._set_action(
            "connector.device.command.SetTemperature",
            {"setTemperature": {"value": temperature}},
            {
                "desired_temperature": temperature,
                "temperature": temperature,
            },
        )

    async def set_fan_mode(self, fan_mode):
        if isinstance(fan_mode, str):
            fan_key = fan_mode.lower()
            if fan_key == "auto":
                return await self.set_auto_wind(True)
            fan_map = {
                "diffuse": 1,
                "low": 2,
                "medium": 3,
                "high": 4,
            }
            fan_id = fan_map.get(fan_key)
        else:
            fan_id = _as_int(fan_mode)
        if fan_id not in self._FAN_MODES:
            return False
        return await self._set_action(
            "connector.device.command.SetWindSpeed",
            {"windSpeed": fan_id},
            {
                "fan_mode_id": fan_id,
                "fan_mode": self._FAN_MODES[fan_id],
                "auto_wind": False,
            },
        )

    async def set_auto_wind(self, enabled: bool = True):
        return await self._set_action(
            "connector.device.command.SetWindSpeed",
            {"autoWind": {"value": int(bool(enabled))}},
            {"auto_wind": bool(enabled)},
        )

    async def set_hvac_mode(self, mode):
        if isinstance(mode, str):
            mode_map = {
                "fan_only": 0,
                "heat": 1,
                "cool": 2,
                "dry": 3,
                "auto": 4,
            }
            mode_id = mode_map.get(mode.lower())
        else:
            mode_id = _as_int(mode)
        if mode_id not in self._HVAC_MODES:
            return False
        return await self._set_action(
            "connector.device.command.SetModes",
            {"modes": {"value": mode_id}},
            {
                "hvac_mode_id": mode_id,
                "hvac_mode": self._HVAC_MODES[mode_id],
            },
        )

    async def _set_switch(self, field, key, enabled, *, command=None):
        command = command or f"Set{field[0].upper()}{field[1:]}"
        return await self._set_action(
            f"connector.device.command.{command}",
            {field: {"value": int(bool(enabled))}},
            {key: bool(enabled)},
        )

    async def set_screen_switch(self, enabled: bool):
        return await self._set_switch("screenSwitch", "screen_on", enabled)

    async def set_heat_switch(self, enabled: bool):
        return await self._set_switch("heatSwitch", "aux_heat", enabled)

    async def set_swing_mode(self, enabled: bool):
        return await self._set_switch(
            "leftRightWindFullControl", "left_right_wind_full_control", enabled
        )

    async def set_fast_cool_heat(self, enabled: bool):
        return await self._set_switch(
            "fastCoolHeatSwitch", "fast_cool_heat", enabled
        )

    async def set_nature_wind(self, enabled: bool):
        return await self._set_switch("natrueWind", "nature_wind", enabled)

    async def set_up_down_wind(self, enabled):
        if not self._vertical_field or self.status.get("up_down_wind") is None:
            return False
        return await self._set_switch(self._vertical_field, "up_down_wind", enabled)

    async def set_fresh_air(self, enabled):
        return await self._set_switch(
            "ventilationWindSwitch", "fresh_air", enabled
        )

    async def set_fresh_air_auto(self, enabled):
        return await self._set_switch(
            "autoVentilationWind", "fresh_air_auto", enabled
        )

    async def set_fresh_air_speed(self, speed):
        if speed not in range(4):
            return False
        return await self._set_action(
            "connector.device.command.SetVentilationWindSpeed",
            {"ventilationWindSpeed": speed},
            {"fresh_air_speed": speed},
        )

    async def set_prompt_sound(self, enabled: bool):
        if not await self._send_aihome_label(BUZZER_SOUND_LABEL, int(bool(enabled))):
            return False
        self._set_pending_status({"prompt_sound": bool(enabled)})
        return True

    @staticmethod
    def _energy_data(body):
        node = body
        energy_keys = {"todayEnergy", "runTime"}
        for _ in range(4):
            if not isinstance(node, dict):
                return {}
            if energy_keys.intersection(node):
                return node
            next_node = node.get("data")
            if not isinstance(next_node, dict):
                next_node = node.get("payload")
            if not isinstance(next_node, dict):
                return {}
            node = next_node
        return {}

    async def refresh_energy(self):
        """读取今日能耗与累计运行时长。"""
        if not self.access_token or not self.home_id:
            return None
        parameters = {
            "accessToken": self.access_token,
            "deviceId": str(self.cloud_device_id),
            "homeId": str(self.home_id),
            "partnerId": str(self.partner_id),
            "wifiId": str(self.wifi_id),
        }
        today_body = await self._post_parameters(ENERGY_TODAY_PATH, parameters)
        today_data = self._energy_data(today_body)
        values = {
            "today_energy": _as_number(today_data.get("todayEnergy")),
            "run_time": _as_number(today_data.get("runTime")),
        }
        if not any(value is not None for value in values.values()):
            return None
        self.status.update(
            {key: value for key, value in values.items() if value is not None}
        )
        return self.get_status()

    async def get_energy(self):
        return await self.refresh_energy()

    async def check_status(self, force=False):
        """检查设备状态，返回是否成功获取到云端状态。"""
        current_time = time.time()
        if not force and hasattr(self, "_last_check_time"):
            if current_time - self._last_check_time < 1:
                return True
        success = await self._robust_send_command(
            self.check_url, self._make_read_data()
        )
        self._last_check_time = current_time
        return success

    def get_status(self):
        return self.status

    async def start_countdown_timer(self, hours: float, action: str = None):
        """启动倒计时定时（空调使用云端定时任务）。"""
        from datetime import datetime, timedelta

        existing_timers = await self.get_timer_list()
        if existing_timers and "cloudTimers" in existing_timers:
            for timer in existing_timers["cloudTimers"]:
                timer_id = timer.get("cloudTimerId")
                if timer_id:
                    _LOGGER.debug(f"删除现有定时任务: {timer_id}")
                    await self.delete_timer(timer_id)

        if action is None:
            await self.check_status()
            action = "off" if self.status.get("power_on") else "on"

        now = datetime.now()
        target_time = now + timedelta(hours=hours)
        time_point = target_time.strftime("%H:%M")
        date = target_time.strftime("%Y-%m-%d")

        result = await self.add_timer(time_point, action, date)
        if result and result.get("status") == "SUCCESS":
            await self.get_last_timer()
            await self.get_timer_list()
            return True
        return False

    async def cancel_countdown_timer(self):
        """取消倒计时定时（空调删除所有云端定时任务）。"""
        existing_timers = await self.get_timer_list()
        if existing_timers and "cloudTimers" in existing_timers:
            success = True
            for timer in existing_timers["cloudTimers"]:
                timer_id = timer.get("cloudTimerId")
                if timer_id:
                    result = await self.delete_timer(timer_id)
                    if not result:
                        success = False
            return success
        return True

    async def add_timer(self, time_point: str, action: str, date: str = None):
        from datetime import datetime

        if date is None:
            date = datetime.now().strftime("%Y-%m-%d")

        on_off_value = "1" if action == "on" else "0"
        timer_data = {
            "payload": {
                "deviceId": self.cloud_device_id,
                "sourceType": 20,
                "cloudTimer": {
                    "timerWay": 2,
                    "timerCycle": 1,
                    "timerCycleDetail": [
                        {
                            "actions": [
                                {
                                    "command": "connector.device.command.Power",
                                    "index": 0,
                                    "params": {
                                        "onAndOff": {"value": on_off_value}
                                    },
                                }
                            ],
                            "seqNumber": 0,
                            "timePoint": time_point,
                        }
                    ],
                    "timerCycleDays": date,
                },
                "partnerId": self.partner_id,
                "customerId": self.customer_id,
            },
            "deviceId": self.cloud_device_id,
            "accessToken": self.access_token,
            "header": {
                "languageId": 0,
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000),
            },
            "appVersion": "6.4.0",
        }

        result = await self._send_timer_command(self.timer_add_url, timer_data)
        if result and result.get("status") == "SUCCESS":
            await self.get_last_timer()
            await self.get_timer_list()
        return result

    async def add_countdown_timer(self, hours: float, action: str = None):
        from datetime import datetime, timedelta

        existing_timers = await self.get_timer_list()
        if existing_timers and "cloudTimers" in existing_timers:
            for timer in existing_timers["cloudTimers"]:
                timer_id = timer.get("cloudTimerId")
                if timer_id:
                    await self.delete_timer(timer_id)

        if action is None:
            await self.check_status()
            action = "off" if self.status.get("power_on") else "on"

        now = datetime.now()
        target_time = now + timedelta(hours=hours)
        time_point = target_time.strftime("%H:%M")
        date = target_time.strftime("%Y-%m-%d")
        return await self.add_timer(time_point, action, date)

    async def clear_timer(self):
        timers = await self.get_timer_list()
        if not timers or "cloudTimers" not in timers or not timers["cloudTimers"]:
            return True
        success = True
        for timer in timers["cloudTimers"]:
            timer_id = timer.get("cloudTimerId")
            if timer_id:
                result = await self.delete_timer(timer_id)
                if not result:
                    success = False
        return success

    @staticmethod
    def get_timer_options():
        options = ["关闭"]
        for i in range(20):
            hours = 0.5 + i * 0.5
            if hours == int(hours):
                options.append(f"{int(hours)}小时")
            else:
                options.append(f"{hours}小时")
        for i in range(11, 25):
            options.append(f"{i}小时")
        return options

    async def update_timer(
        self, timer_id: int, time_point: str, action: str, date: str = None
    ):
        from datetime import datetime

        if date is None:
            date = datetime.now().strftime("%Y-%m-%d")
        on_off_value = "1" if action == "on" else "0"
        timer_data = {
            "payload": {
                "deviceId": self.cloud_device_id,
                "sourceType": 20,
                "cloudTimer": {
                    "timerWay": 2,
                    "timerCycle": 1,
                    "timerCycleDetail": [
                        {
                            "actions": [
                                {
                                    "command": "connector.device.command.Power",
                                    "params": {
                                        "onAndOff": {"value": on_off_value}
                                    },
                                }
                            ],
                            "seqNumber": 0,
                            "timePoint": time_point,
                        }
                    ],
                    "timerCycleDays": date,
                    "cloudTimerId": timer_id,
                },
                "partnerId": self.partner_id,
                "customerId": self.customer_id,
            },
            "deviceId": self.cloud_device_id,
            "accessToken": self.access_token,
            "appVersion": "6.4.0",
            "header": {
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000),
                "languageId": 0,
            },
        }
        return await self._send_timer_command(self.timer_update_url, timer_data)

    async def delete_timer(self, timer_id: int):
        timer_data = {
            "deviceId": self.cloud_device_id,
            "payload": {
                "deviceId": self.cloud_device_id,
                "sourceType": 20,
                "partnerId": self.partner_id,
                "customerId": self.customer_id,
                "cloudTimerIds": [timer_id],
            },
            "accessToken": self.access_token,
            "header": {
                "timestamp": int(time.time() * 1000),
                "messageId": self._generate_message_id(),
                "languageId": 0,
            },
            "appVersion": "6.4.0",
        }
        return await self._send_timer_command(self.timer_delete_url, timer_data)

    async def get_timer_list(self):
        timer_data = {
            "deviceId": self.cloud_device_id,
            "payload": {
                "deviceId": self.cloud_device_id,
                "sourceType": 20,
                "partnerId": self.partner_id,
                "taskType": 1,
                "customerId": self.customer_id,
            },
            "accessToken": self.access_token,
            "appVersion": "6.4.0",
            "header": {
                "languageId": 0,
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000),
            },
        }
        return await self._send_timer_command(self.timer_list_url, timer_data)

    def has_fault(self):
        return (
            self.status.get("fault", "0") != "0"
            or self.status.get("fault_central_ac", "--") != "--"
            or self.status.get("ventilation_fault", "0") != "0"
        )

    def get_fault_info(self):
        return {
            "has_fault": self.has_fault(),
            "fault_code": self.status.get("fault", "0"),
            "fault_central_ac": self.status.get("fault_central_ac", "--"),
            "ventilation_fault": self.status.get("ventilation_fault", "0"),
        }

    async def get_last_timer(self):
        timer_data = {
            "deviceId": self.cloud_device_id,
            "payload": {
                "deviceId": self.cloud_device_id,
                "sourceType": 20,
                "partnerId": self.partner_id,
                "taskType": 1,
                "customerId": self.customer_id,
            },
            "accessToken": self.access_token,
            "appVersion": "6.4.0",
            "header": {
                "languageId": 0,
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000),
            },
        }
        return await self._send_timer_command(self.timer_get_last_url, timer_data)

    async def _send_timer_command(self, url, timer_data):
        """发送定时命令（保留原抓包的定时接口格式）。"""
        if not self.access_token:
            _LOGGER.warning("access_token不存在，尝试刷新...")
            if not await self.refresh() or not self.access_token:
                _LOGGER.error("无法获取access_token")
                return None

        timer_data["accessToken"] = self.access_token
        data_str = json.dumps(timer_data, separators=(",", ":"))
        token = self.access_token
        result = await self._post_iot(url, data_str)
        if isinstance(result, dict) and _is_auth_failure(result):
            _LOGGER.warning("定时命令鉴权失败，刷新令牌后重试")
            if await self.refresh(force=True, previous_token=token):
                timer_data["accessToken"] = self.access_token
                data_str = json.dumps(timer_data, separators=(",", ":"))
                result = await self._post_iot(url, data_str)
            else:
                self._notify_auth_failure()
                return None
        _LOGGER.debug(f"定时命令响应: {result}")
        if isinstance(result, dict):
            payload = result.get("payload")
            if isinstance(payload, dict):
                if payload.get("status") == "SUCCESS":
                    return payload
                _LOGGER.error(f"定时命令失败: {payload.get('status')}")
        return result


class HiSenseFreshAir(HisenseDevice):
    """海信新风系统 API 类。"""

    def __init__(
        self,
        wifi_id,
        device_id,
        refresh_token,
        session,
        customer_id=None,
        home_id=None,
        product_code="hitachiDcFs",
        access_token=None,
        room_name=None,
        display_name=None,
        partner_id=None,
        username=None,
        password=None,
        account=None,
    ):
        super().__init__(
            wifi_id,
            device_id,
            refresh_token,
            session,
            customer_id,
            home_id,
            product_code,
            access_token,
            room_name,
            display_name,
            partner_id=partner_id,
            username=username,
            password=password,
            account=account,
        )

        self.timer_add_url = f"{self.url_head}/cloudTimers/add"
        self.timer_update_url = f"{self.url_head}/cloudTimers/update"
        self.timer_delete_url = f"{self.url_head}/cloudTimers/delete"
        self.timer_list_url = f"{self.url_head}/cloudTimers/list"
        self.timer_get_last_url = f"{self.url_head}/cloudTimers/getLast"

        self.status.update(
            {
                "mode": "energy_save",
                "mode_id": 0,
                "fan_speed_id": FRESH_AIR_FAN_SPEED_BY_KEY["medium"],
                "fan_speed": "medium",
                "timer_status": "off",
                "timer_hours": 0,
                "timer_option": "关闭",
                "timer_action": "0",
                "remain_time": "0",
                "filter_life": 100,
                "fault": "0",
                "fault_central_fs": "--",
            }
        )
        self.mode_lookup = {
            0: "energy_save",  # 节能新风 (12)
            1: "circulation",  # 循环净化 (13)
            2: "ventilate",  # 普通换气 (14)
            3: "smart_auto",  # 智慧自动 (15)
        }
        self.fan_speed_lookup = dict(FRESH_AIR_FAN_SPEED_LOOKUP)

    def _apply_states(self, states):
        if not isinstance(states, dict) or not states:
            return set()
        updated_status = {}
        if "onlineStatus" in states:
            updated_status["online_status"] = str(states["onlineStatus"])
            updated_status["online"] = str(states["onlineStatus"]).strip() in {
                "1",
                "true",
                "True",
                "online",
            }
        if "powerStatus" in states:
            power = _as_flag(states["powerStatus"])
            if power is not None:
                updated_status["power_on"] = power
        if "workMode" in states:
            work_mode = str(states["workMode"])
            mode_map = {"12": 0, "13": 1, "14": 2, "15": 3}
            mode_id = mode_map.get(work_mode, 0)
            updated_status["mode_id"] = mode_id
            updated_status["mode"] = self.mode_lookup.get(mode_id, "energy_save")
        if "windSpeed" in states:
            wind_speed = str(states["windSpeed"])
            # API值: 0=自动, 1=高风, 2=中风, 3=低风, 4=超高, 5=超低, 6=微风
            speed_id = FRESH_AIR_FAN_SPEED_BY_API_VALUE.get(wind_speed, 0)
            updated_status["fan_speed_id"] = speed_id
            updated_status["fan_speed"] = self.fan_speed_lookup.get(speed_id, "auto")
        if "remainTime" in states:
            remain_time = states["remainTime"]
            updated_status["remain_time"] = remain_time
            try:
                hours = float(remain_time)
            except (TypeError, ValueError):
                hours = 0
            if hours > 0:
                updated_status["timer_status"] = "on"
                updated_status["timer_hours"] = hours
                updated_status["timer_option"] = self._format_timer_option(hours)
            else:
                updated_status["timer_status"] = "off"
                updated_status["timer_hours"] = 0
                updated_status["timer_option"] = "关闭"
        if "timerAction" in states:
            updated_status["timer_action"] = states["timerAction"]
        if "filterStatus" in states:
            updated_status["filter_life"] = states["filterStatus"]
        if "fault" in states:
            updated_status["fault"] = states["fault"]
        if "Fault.CentralFS" in states:
            updated_status["fault_central_fs"] = states["Fault.CentralFS"]

        if updated_status:
            self.status.update(updated_status)
        return set(updated_status)

    async def turn_on(self):
        return await self._set_action(
            "connector.device.command.Power",
            {"onAndOff": {"code": "On"}},
            {"power_on": True},
            source_name=POWER_SOURCE_NAME,
        )

    async def turn_off(self):
        return await self._set_action(
            "connector.device.command.Power",
            {"onAndOff": {"code": "Off"}},
            {"power_on": False},
            source_name=POWER_SOURCE_NAME,
        )

    async def set_mode(self, mode_id: int):
        mode_value_map = {
            0: "12",  # 节能新风
            1: "13",  # 循环净化
            2: "14",  # 普通换气
            3: "15",  # 智慧自动
        }
        if mode_id not in mode_value_map:
            return False
        return await self._set_action(
            "connector.device.command.SetModes",
            {"modes": {"value": mode_value_map[mode_id]}},
            {
                "mode_id": mode_id,
                "mode": self.mode_lookup.get(mode_id, "energy_save"),
            },
        )

    async def set_fan_speed(self, speed_id: int):
        if speed_id not in FRESH_AIR_FAN_SPEED_API_VALUES:
            return False
        speed_value = FRESH_AIR_FAN_SPEED_API_VALUES[speed_id]
        return await self._set_action(
            "connector.device.command.SetWindSpeed",
            {"windSpeed": speed_value},
            {
                "fan_speed_id": speed_id,
                "fan_speed": self.fan_speed_lookup.get(speed_id, "auto"),
            },
        )

    async def check_status(self, force=False):
        current_time = time.time()
        if not force and hasattr(self, "_last_check_time"):
            if current_time - self._last_check_time < 1:
                return True
        success = await self._robust_send_command(
            self.check_url, self._make_read_data()
        )
        self._last_check_time = current_time
        return success

    def get_status(self):
        return self.status

    async def start_countdown_timer(self, hours: float, action: str = None):
        """启动设备本地倒计时定时。"""
        if action is None:
            await self.check_status()
            action = "off" if self.status.get("power_on") else "on"

        timer_action_value = "1" if action == "on" else "0"
        success = await self._set_action(
            "connector.device.command.TimerStart.rt",
            {
                "timerAction": {"value": timer_action_value},
                "relativeTime": {"value": str(hours)},
            },
            {
                "timer_status": "on",
                "timer_hours": float(hours),
                "timer_option": self._format_timer_option(hours),
                "timer_action": timer_action_value,
                "remain_time": str(hours),
            },
        )
        if not success:
            _LOGGER.error(f"设置本地定时失败: {hours}小时后{action}")
        return success

    async def cancel_countdown_timer(self):
        success = await self._set_action(
            "connector.device.command.TimerCancel.rt",
            {},
            {
                "timer_status": "off",
                "timer_hours": 0,
                "timer_option": "关闭",
                "timer_action": "0",
                "remain_time": "0",
            },
        )
        if not success:
            _LOGGER.error("取消本地定时失败")
        return success

    @staticmethod
    def _format_timer_option(hours) -> str:
        try:
            hours = float(hours)
        except (TypeError, ValueError):
            return "关闭"
        if hours <= 0:
            return "关闭"
        return f"{int(hours)}小时" if hours == int(hours) else f"{hours}小时"

    def has_fault(self):
        return self.status.get("fault", "0") != "0" or (
            self.status.get("fault_central_fs", "--") != "--"
        )

    def get_fault_info(self):
        fault_info = {
            "has_fault": False,
            "fault_code": self.status.get("fault", "0"),
            "fault_central_fs": self.status.get("fault_central_fs", "--"),
        }
        fault_info["has_fault"] = (
            fault_info["fault_code"] != "0"
            or fault_info["fault_central_fs"] != "--"
        )
        return fault_info

    async def add_timer(self, time_point: str, action: str, date: str = None):
        from datetime import datetime

        if date is None:
            date = datetime.now().strftime("%Y-%m-%d")

        on_off_value = "1" if action == "on" else "0"
        timer_data = {
            "deviceId": self.cloud_device_id,
            "payload": {
                "deviceId": self.cloud_device_id,
                "sourceType": 20,
                "cloudTimer": {
                    "timerWay": 2,
                    "timerCycle": 1,
                    "timerCycleDetail": [
                        {
                            "actions": [
                                {
                                    "index": 0,
                                    "command": "connector.device.command.Power",
                                    "params": {
                                        "onAndOff": {"value": on_off_value}
                                    },
                                }
                            ],
                            "seqNumber": 0,
                            "timePoint": time_point,
                        }
                    ],
                    "timerCycleDays": date,
                },
                "customerId": self.customer_id,
                "partnerId": self.partner_id,
            },
            "accessToken": self.access_token,
            "header": {
                "languageId": 0,
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000),
            },
            "appVersion": "6.4.0",
        }

        result = await self._send_timer_command(self.timer_add_url, timer_data)
        if result and result.get("status") == "SUCCESS":
            await self.get_last_timer()
            await self.get_timer_list()
        return result

    async def add_countdown_timer(self, hours: float, action: str = None):
        from datetime import datetime, timedelta

        existing_timers = await self.get_timer_list()
        if existing_timers and "cloudTimers" in existing_timers:
            for timer in existing_timers["cloudTimers"]:
                timer_id = timer.get("cloudTimerId")
                if timer_id:
                    await self.delete_timer(timer_id)

        if action is None:
            await self.check_status()
            action = "off" if self.status.get("power_on") else "on"

        now = datetime.now()
        target_time = now + timedelta(hours=hours)
        time_point = target_time.strftime("%H:%M")
        date = target_time.strftime("%Y-%m-%d")
        return await self.add_timer(time_point, action, date)

    async def clear_timer(self):
        _LOGGER.debug("正在取消定时任务...")
        return await self._set_action(
            "connector.device.command.CancelTimer",
            {},
            {
                "timer_status": "off",
                "timer_hours": 0,
                "timer_option": "关闭",
                "timer_action": "0",
                "remain_time": "0",
            },
        )

    @staticmethod
    def get_timer_options():
        options = ["关闭"]
        for i in range(20):
            hours = 0.5 + i * 0.5
            if hours == int(hours):
                options.append(f"{int(hours)}小时")
            else:
                options.append(f"{hours}小时")
        for i in range(11, 25):
            options.append(f"{i}小时")
        return options

    async def update_timer(
        self, timer_id: int, time_point: str, action: str, date: str = None
    ):
        from datetime import datetime

        if date is None:
            date = datetime.now().strftime("%Y-%m-%d")
        on_off_value = "1" if action == "on" else "0"
        timer_data = {
            "deviceId": self.cloud_device_id,
            "payload": {
                "deviceId": self.cloud_device_id,
                "sourceType": 20,
                "cloudTimer": {
                    "timerWay": 2,
                    "timerCycle": 1,
                    "timerCycleDetail": [
                        {
                            "actions": [
                                {
                                    "command": "connector.device.command.Power",
                                    "index": 0,
                                    "params": {
                                        "onAndOff": {"value": on_off_value}
                                    },
                                }
                            ],
                            "seqNumber": 0,
                            "timePoint": time_point,
                        }
                    ],
                    "timerCycleDays": date,
                    "cloudTimerId": timer_id,
                },
                "partnerId": self.partner_id,
                "customerId": self.customer_id,
                "sourceType": 20,
            },
            "accessToken": self.access_token,
            "appVersion": "6.4.0",
            "header": {
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000),
                "languageId": 0,
            },
        }
        return await self._send_timer_command(self.timer_update_url, timer_data)

    async def delete_timer(self, timer_id: int):
        timer_data = {
            "deviceId": self.cloud_device_id,
            "payload": {
                "deviceId": self.cloud_device_id,
                "sourceType": 20,
                "partnerId": self.partner_id,
                "customerId": self.customer_id,
                "cloudTimerIds": [timer_id],
            },
            "accessToken": self.access_token,
            "header": {
                "timestamp": int(time.time() * 1000),
                "messageId": self._generate_message_id(),
                "languageId": 0,
            },
            "appVersion": "6.4.0",
        }
        return await self._send_timer_command(self.timer_delete_url, timer_data)

    async def get_timer_list(self):
        """获取定时任务信息（本地倒计时从 remain_time 推断）。"""
        await self.check_status()
        timers = {}
        remain_time = self.status.get("remain_time")
        timer_action = self.status.get("timer_action", "0")
        try:
            if remain_time and remain_time != "--" and float(remain_time) > 0:
                action = "off" if timer_action == "0" else "on"
                timers["current"] = {
                    "remainTime": remain_time,
                    "action": action,
                }
        except (TypeError, ValueError):
            pass
        return timers

    async def get_last_timer(self):
        timer_data = {
            "deviceId": self.cloud_device_id,
            "payload": {
                "deviceId": self.cloud_device_id,
                "sourceType": 20,
                "partnerId": self.partner_id,
                "taskType": 1,
                "customerId": self.customer_id,
            },
            "accessToken": self.access_token,
            "appVersion": "6.4.0",
            "header": {
                "languageId": 0,
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000),
            },
        }
        return await self._send_timer_command(self.timer_get_last_url, timer_data)

    async def _send_timer_command(self, url, timer_data):
        if not self.access_token:
            _LOGGER.warning("access_token不存在，尝试刷新...")
            if not await self.refresh() or not self.access_token:
                _LOGGER.error("无法获取access_token")
                return None
        timer_data["accessToken"] = self.access_token
        data_str = json.dumps(timer_data, separators=(",", ":"))
        token = self.access_token
        result = await self._post_iot(url, data_str)
        if isinstance(result, dict) and _is_auth_failure(result):
            _LOGGER.warning("定时命令鉴权失败，刷新令牌后重试")
            if await self.refresh(force=True, previous_token=token):
                timer_data["accessToken"] = self.access_token
                data_str = json.dumps(timer_data, separators=(",", ":"))
                result = await self._post_iot(url, data_str)
            else:
                self._notify_auth_failure()
                return None
        _LOGGER.debug(f"定时命令响应: {result}")
        if isinstance(result, dict):
            payload = result.get("payload")
            if isinstance(payload, dict):
                if payload.get("status") == "SUCCESS":
                    return payload
                _LOGGER.error(f"定时命令失败: {payload.get('status')}")
        return result
