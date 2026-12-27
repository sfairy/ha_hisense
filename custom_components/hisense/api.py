from copy import deepcopy
import time
import logging
import json
import aiohttp
import asyncio
from typing import Callable, Dict, Any

# 处理导入，支持作为模块和独立运行两种方式
try:
    from .utils import getXsignFor, generate_message_id, get_timestamp
    from .const import (
        FRESH_AIR_FAN_SPEED_API_VALUES,
        FRESH_AIR_FAN_SPEED_BY_API_VALUE,
        FRESH_AIR_FAN_SPEED_BY_KEY,
        FRESH_AIR_FAN_SPEED_LOOKUP,
    )
except ImportError:
    from utils import getXsignFor, generate_message_id, get_timestamp
    from const import (
        FRESH_AIR_FAN_SPEED_API_VALUES,
        FRESH_AIR_FAN_SPEED_BY_API_VALUE,
        FRESH_AIR_FAN_SPEED_BY_KEY,
        FRESH_AIR_FAN_SPEED_LOOKUP,
    )

_LOGGER = logging.getLogger(__name__)


class HisenseDeviceBase:
    """海信设备基类
    
    提供设备的基本功能和接口，所有设备类型都继承自此类。
    """
    
    def __init__(self, wifi_id, device_id, refresh_token, session, customer_id=None, home_id=None, product_code=None, access_token=None, room_name=None, display_name=None):
        self.wifi_id = wifi_id
        self.device_id = device_id
        self.refresh_token = refresh_token
        self.access_token = access_token  # 允许直接传入access_token
        self.session = session
        self.customer_id = customer_id
        self.home_id = home_id
        self.product_code = product_code
        self.room_name = room_name  # 房间名称
        self.display_name = display_name  # 显示名称（房间+设备）
        self.headers = {
            'Host': 'iot-aihome.hismarttv.com',
            'Content-Type': 'application/json',
            'Connection': 'keep-alive',
            'Accept': '*/*',
            'User-Agent': 'JHKMain/6.4.0 (iPhone; iOS 26.4; Scale/3.00)',
            'Accept-Language': 'zh-Hans-HK;q=1',
            'Accept-Encoding': 'gzip, deflate, br',
        }
        self.refresh_headers = {
            'Host': 'bas-wg.hismarttv.com',
            'Content-Type': 'application/x-www-form-urlencoded',
            'Connection': 'keep-alive',
            'Accept': '*/*',
            'User-Agent': 'JHKMain/6.4.0 (iPhone; iOS 26.3.1; Scale/3.00)',
            'Accept-Language': 'zh-Hans-CN;q=1',
            'Accept-Encoding': 'gzip, deflate, br'
        }
        self.url_head = "https://iot-aihome.hismarttv.com/4.0/iot"
        self.power_url = f"{self.url_head}/devices/execute"
        self.command_url = f"{self.url_head}/devices/execute"
        self.check_url = f"{self.url_head}/devices/detail"
        self.refresh_url = "https://bas-wg.hismarttv.com/aaa/refresh_token2"
        
        # 固定设备ID，用于API请求
        self.fixed_device_id = "862fff02fffefff00000fffe53b30aa3fdb331c013166f31a6089802"
        self.real_device_id = device_id
        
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
        self._cache_expiry = 5  # 缓存过期时间（秒）

        # 按设备串行化云端命令，避免并发请求的旧响应覆盖新状态
        self._command_lock = asyncio.Lock()
        # 最近一次云端响应是否包含设备 states 并已写回本地状态
        self._last_response_updated_states = False
    
    def _generate_message_id(self):
        """生成消息ID"""
        return generate_message_id()
    
    async def refresh(self):
        """刷新token"""
        refresh_data = {
            'refreshToken': self.refresh_token,
            'appKey': '2',
            'format': '1',
        }
        try:
            async with self.session.post(self.refresh_url,
                                         headers=self.refresh_headers,
                                         data=refresh_data) as response:
                result = await response.json()
                if "data" in result and "token" in result["data"]:
                    self.access_token = result["data"]["token"]
                    _LOGGER.debug(f"刷新token成功: {self.access_token}")
                    return True
                elif isinstance(result, list) and len(result) > 0 and "token" in result[0]:
                    self.access_token = result[0]["token"]
                    _LOGGER.debug(f"刷新token成功: {self.access_token}")
                    return True
                else:
                    _LOGGER.error(f"刷新token失败，响应格式错误: {result}")
                    return False
        except Exception as e:
            _LOGGER.error(f"刷新token失败: {str(e)}")
            return False
    
    async def _robust_send_command(self, url, command_data):
        async with self._command_lock:
            # 首先尝试发送命令
            for attempt in range(2):
                if await self._send_command(url, command_data):
                    return True

                # 第一次尝试失败，尝试刷新 token 后重试
                if attempt == 0:
                    _LOGGER.info("尝试刷新令牌并重试命令")
                    if not await self.refresh():
                        _LOGGER.error("刷新令牌失败")
                        return False
            
            _LOGGER.error("命令发送失败，已尝试最大次数")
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
        """订阅状态变化
        
        参数:
            handler: 状态变化时的回调函数
        """
        if handler not in self._state_change_handlers:
            self._state_change_handlers.append(handler)
    
    def unsubscribe_state_change(self, handler):
        """取消订阅状态变化
        
        参数:
            handler: 要取消的回调函数
        """
        if handler in self._state_change_handlers:
            self._state_change_handlers.remove(handler)
    
    def subscribe_property_change(self, property_name, handler):
        """订阅属性变化
        
        参数:
            property_name: 属性名称
            handler: 属性变化时的回调函数
        """
        if property_name not in self._property_change_handlers:
            self._property_change_handlers[property_name] = []
        if handler not in self._property_change_handlers[property_name]:
            self._property_change_handlers[property_name].append(handler)
    
    def unsubscribe_property_change(self, property_name, handler):
        """取消订阅属性变化
        
        参数:
            property_name: 属性名称
            handler: 要取消的回调函数
        """
        if property_name in self._property_change_handlers:
            if handler in self._property_change_handlers[property_name]:
                self._property_change_handlers[property_name].remove(handler)
            if not self._property_change_handlers[property_name]:
                del self._property_change_handlers[property_name]
    
    def subscribe_event(self, event_name, handler):
        """订阅事件
        
        参数:
            event_name: 事件名称
            handler: 事件发生时的回调函数
        """
        if event_name not in self._event_handlers:
            self._event_handlers[event_name] = []
        if handler not in self._event_handlers[event_name]:
            self._event_handlers[event_name].append(handler)
    
    def unsubscribe_event(self, event_name, handler):
        """取消订阅事件
        
        参数:
            event_name: 事件名称
            handler: 要取消的回调函数
        """
        if event_name in self._event_handlers:
            if handler in self._event_handlers[event_name]:
                self._event_handlers[event_name].remove(handler)
            if not self._event_handlers[event_name]:
                del self._event_handlers[event_name]
    
    def _notify_state_change(self):
        """通知状态变化"""
        for handler in self._state_change_handlers:
            try:
                handler(self.status)
            except Exception as e:
                _LOGGER.error(f"状态变化通知失败: {str(e)}")
    
    def _notify_property_change(self, property_name, old_value, new_value):
        """通知属性变化"""
        if property_name in self._property_change_handlers:
            for handler in self._property_change_handlers[property_name]:
                try:
                    handler(property_name, new_value)
                except Exception as e:
                    _LOGGER.error(f"属性变化通知失败: {str(e)}")
    
    def _notify_event(self, event_name, event_data):
        """通知事件"""
        if event_name in self._event_handlers:
            for handler in self._event_handlers[event_name]:
                try:
                    handler(event_name, event_data)
                except Exception as e:
                    _LOGGER.error(f"事件通知失败: {str(e)}")
    
    def update_status(self, new_status):
        """更新设备状态并通知订阅者
        
        参数:
            new_status: 新的设备状态
        """
        old_status = self.status.copy()

        # 先更新状态，保证监听器读取到的都是最新值
        self.status.update(new_status)
        self._last_update_time = time.time()

        # 再通知发生变化的属性
        for key, new_value in new_status.items():
            if key in old_status and old_status[key] != new_value:
                self._notify_property_change(key, old_status[key], new_value)
        
        # 检查状态是否真的发生了变化
        if old_status != self.status:
            self._notify_state_change()
    
    def get_last_update_time(self):
        """获取最后更新时间"""
        return self._last_update_time
    
    def _set_cache(self, key, value):
        """设置缓存
        
        参数:
            key: 缓存键
            value: 缓存值
        """
        self._cache[key] = {
            'value': value,
            'timestamp': time.time()
        }
    
    def _get_cache(self, key):
        """获取缓存
        
        参数:
            key: 缓存键
            
        返回:
            缓存值，如果缓存不存在或已过期则返回None
        """
        if key not in self._cache:
            return None
        
        cache_item = self._cache[key]
        if time.time() - cache_item['timestamp'] > self._cache_expiry:
            del self._cache[key]
            return None
        
        return cache_item['value']
    
    def _clear_cache(self, key=None):
        """清除缓存
        
        参数:
            key: 缓存键，如果为None则清除所有缓存
        """
        if key is None:
            self._cache.clear()
        elif key in self._cache:
            del self._cache[key]


class HisenseDevice(HisenseDeviceBase):
    """海信设备基类"""
    
    def __init__(self, wifi_id, device_id, refresh_token, session, customer_id=None, home_id=None, product_code=None, access_token=None, room_name=None, display_name=None):
        super().__init__(wifi_id, device_id, refresh_token, session, customer_id, home_id, product_code, access_token, room_name, display_name)
    
    async def _send_command(self, url, command_data, max_retries=3):
        """发送命令到设备
        
        参数:
            url: 命令发送的URL
            command_data: 命令数据
            max_retries: 最大重试次数
            
        返回:
            bool: 命令是否发送成功
        """
        if not self.access_token:
            _LOGGER.error("未获取到access_token")
            return False
        
        headers = self.headers.copy()
        headers['Authorization'] = f'Bearer {self.access_token}'
        
        for attempt in range(max_retries):
            try:
                async with self.session.post(url, headers=headers, json=command_data, timeout=10) as response:
                    # 检查响应状态码
                    if response.status not in [200, 201, 204]:
                        _LOGGER.error(f"命令发送失败，HTTP状态码: {response.status}")
                        if attempt < max_retries - 1:
                            _LOGGER.info(f"第 {attempt + 1} 次尝试失败，正在重试...")
                            await asyncio.sleep(1)
                            continue
                        return False
                    
                    try:
                        result = await response.json()
                        _LOGGER.debug(f"命令响应: {result}")
                        
                        # 检查响应是否成功
                        if isinstance(result, dict) and "code" in result and result["code"] == 200:
                            return True
                        elif isinstance(result, list) and len(result) > 0 and "code" in result[0] and result[0]["code"] == 200:
                            return True
                        else:
                            _LOGGER.error(f"命令发送失败: {result}")
                            if attempt < max_retries - 1:
                                _LOGGER.info(f"第 {attempt + 1} 次尝试失败，正在重试...")
                                await asyncio.sleep(1)
                                continue
                            return False
                    except ValueError:
                        _LOGGER.error("响应解析失败，不是有效的JSON格式")
                        if attempt < max_retries - 1:
                            _LOGGER.info(f"第 {attempt + 1} 次尝试失败，正在重试...")
                            await asyncio.sleep(1)
                            continue
                        return False
            except asyncio.TimeoutError:
                _LOGGER.error("命令发送超时")
                if attempt < max_retries - 1:
                    _LOGGER.info(f"第 {attempt + 1} 次尝试超时，正在重试...")
                    await asyncio.sleep(2)
                    continue
                return False
            except Exception as e:
                _LOGGER.error(f"发送命令失败: {str(e)}")
                if attempt < max_retries - 1:
                    _LOGGER.info(f"第 {attempt + 1} 次尝试失败，正在重试...")
                    await asyncio.sleep(1)
                    continue
                return False
        
        return False


class HiSenseLogin:
    def __init__(self, session):
        self.session = session
    
    def get_timestamp(self):
        return get_timestamp()
    
    def _generate_message_id(self):
        """生成消息ID"""
        return generate_message_id()

    async def login(self, username, password):
        """登录并获取访问令牌、刷新令牌和客户ID
        
        Returns:
            tuple: (access_token, refresh_token, customer_id) 或 None
        """
        timestamp = self.get_timestamp()
        # 根据抓包数据更新的登录API
        url = 'https://portal-account.hismarttv.com/mobile/signon'
        
        try:
            headers = {
                'Content-Type': 'application/json;charset=utf-8',
            }
            data = {
                'deviceType': '1',
                'distributeId': '2001',
                'loginName': username,
                'serverCode': '9501',
                'signature': password,
            }
            params = {
                'lastUpdateTime': '0',
                'version': '1.0',
                'deviceType': '2',
                'appType': '100',
                'versionCode': '101',
                'adaptertRank': '4130',
                '_': str(timestamp),
            }
            _LOGGER.debug(f"尝试登录API地址: {url}")
            async with self.session.post(url, headers=headers, json=data, params=params) as response:
                if response.status != 200:
                    _LOGGER.warning(f"登录API返回错误状态: {response.status}")
                    return None
                
                result = await response.json()
                
                # 处理响应格式
                if "data" in result and "tokenInfo" in result["data"]:
                    access_token = result["data"]["tokenInfo"]["token"]
                    refresh_token = result["data"]["tokenInfo"]["refreshToken"]
                    customer_id = result["data"]["tokenInfo"].get("customerId")
                    _LOGGER.info(f"登录成功，customer_id: {customer_id}")
                    return access_token, refresh_token, customer_id
                
                _LOGGER.warning("登录API返回无效响应格式")
                
        except Exception as e:
            _LOGGER.error(f"登录API调用失败: {str(e)}")
        
        return None

    async def get_home_id_list(self, access_token):
        timestamp = int(time.time())
        # 根据抓包数据更新的家庭列表API
        url='http://api.wg.hismarttv.com/wg/dm/getHomeList'
        
        headers = {
                'Host': 'api.wg.hismarttv.com',
                'Connection': 'Keep-Alive',
                'Accept-Encoding': 'gzip',
                'User-Agent': 'okhttp/4.10.0',
            }
        params = {
            'sign': '',
            'languageId': '0',
            'version': '8.0',
            'accessToken': access_token,   
            'timezone':'28800',
            'format': '1',
            'timeStamp': str(timestamp),
        }
        
        try:
            async with self.session.get(url, headers=headers, params=params) as response:
                if response.status != 200:
                    _LOGGER.error(f"获取家庭列表API返回错误状态: {response.status}")
                    return None
                
                result = await response.json()
                _LOGGER.debug(f"获取家庭列表API返回响应: {result}")
                
                # 处理响应格式
                if "data" in result and "homeList" in result["data"]:
                    home_list = result["data"]["homeList"]
                    home_dict = {}
                    for home in home_list:
                        if "homeId" in home:
                            home_id = home["homeId"]
                            home_name = home.get("homeName", f"家庭 {home_id}")
                            home_dict[home_id] = home_name
                    return home_dict
                elif "homeList" in result:
                    home_list = result["homeList"]
                    home_dict = {}
                    for home in home_list:
                        if "homeId" in home:
                            home_id = home["homeId"]
                            home_name = home.get("homeName", f"家庭 {home_id}")
                            home_dict[home_id] = home_name
                    return home_dict
                elif "response" in result and "homeList" in result["response"]:
                    home_list = result["response"]["homeList"]
                    home_dict = {}
                    for home in home_list:
                        if "homeId" in home:
                            home_id = home["homeId"]
                            home_name = home.get("homeName", f"家庭 {home_id}")
                            home_dict[home_id] = home_name
                    return home_dict
                else:
                    _LOGGER.error(f"获取家庭列表API返回无效响应格式: {result}")
        except Exception as e:
            _LOGGER.error(f"获取家庭列表失败: {str(e)}")
        
        return None
            
    # 固定设备ID，用于API请求（从抓包数据获取）
    FIXED_DEVICE_ID = "862fff02fffefff00000fffe53b30aa3fdb331c013166f31a6089802"
    
    async def get_device_wifi_id_dict(self, access_token, home_id, device_keywords="空调", customer_id=None):
        """获取设备WiFi ID字典
        
        Args:
            access_token: 访问令牌
            home_id: 家庭ID
            device_keywords: 设备关键词
            customer_id: 客户ID（必需，从登录响应获取）
        """
        timestamp = self.get_timestamp()
        # 根据抓包数据更新的设备列表API
        url='https://iot-aihome.hismarttv.com/4.0/iot/devices/list'
        
        # 检查必需参数
        if not customer_id:
            _LOGGER.error("customer_id 不能为空")
            return None
        
        # 使用硬编码的固定设备ID
        actual_customer_id = customer_id
        actual_fixed_device_id = self.FIXED_DEVICE_ID
        
        # 构建请求数据
        data2 ={
            'messageId': self._generate_message_id(),
        }
        data3 ={
            'withMultiSplit': True,
            'customerId': actual_customer_id,
            'withState': True,
            'sourceType': 20,
            'whitelist': 1,
        }
        data = {
            'accessToken': access_token,
            'deviceId': actual_fixed_device_id,
            'header': data2,
            'appType': '2',
            'appVersion': '6.4.0.3',
            'payload': data3,
        }
        
        # 计算X-Sign-For
        data_str = json.dumps(data, separators=(",", ":"))
        x_sign_for = getXsignFor(data_str)
        
        headers = {
                'Host': 'iot-aihome.hismarttv.com',
                'Content-Type': 'application/json; charset=utf-8',
                'Connection': 'Keep-Alive',
                'Accept-Encoding': 'gzip',
                'User-Agent': 'okhttp/4.10.0',
                'X_REAL_HOST': '220.243.140.228',
                'X-Sign-For': x_sign_for
            }
        
        try:
            async with self.session.post(url, headers=headers, data=data_str) as response:
                if response.status != 200:
                    _LOGGER.error(f"获取设备列表API返回错误状态: {response.status}")
                    return None
                
                result = await response.json()
                _LOGGER.debug(f"获取设备列表API返回响应: {result}")
                
                if "payload" in result and "status" in result["payload"]:
                    status = result["payload"]["status"]
                    if status == "SUCCESS":
                        device_list = result["payload"].get("devices", [])
                        device_wifi_id_dict = dict()
                        for device in device_list:
                            if "categoryCode" in device and "deviceId" in device:
                                device_type_name = device.get("product", {}).get("name", "")
                                if device_keywords in device_type_name:
                                    device_wifi_id_dict[device["deviceId"]] = {
                                        "wifiId": device.get("comModuleId", device.get("deviceId")),  # 使用comModuleId作为wifiId
                                        "deviceTypeName": device_type_name
                                    }
                        return device_wifi_id_dict
                    else:
                        _LOGGER.error(f"获取设备列表失败，状态: {status}")
                else:
                    _LOGGER.error(f"获取设备列表API返回无效响应格式: {result}")
        except Exception as e:
            _LOGGER.error(f"获取设备列表失败: {str(e)}")
        
        return None

    async def get_all_devices(self, access_token, home_id, customer_id=None):
        """获取所有设备，包括空调和新风系统，同时提取 customer_id
        
        Args:
            access_token: 访问令牌
            home_id: 家庭ID
            customer_id: 客户ID（必需，从登录响应获取）
        """
        timestamp = self.get_timestamp()
        # 根据抓包数据更新的设备列表API
        url='https://iot-aihome.hismarttv.com/4.0/iot/devices/list'
        
        # 检查必需参数
        if not customer_id:
            _LOGGER.error("customer_id 不能为空")
            return None
        
        # 使用硬编码的固定设备ID
        actual_customer_id = customer_id
        actual_fixed_device_id = self.FIXED_DEVICE_ID
        
        # 构建请求数据
        data2 ={
            'messageId': self._generate_message_id(),
        }
        data3 ={
            'withMultiSplit': True,
            'customerId': actual_customer_id,
            'withState': True,
            'sourceType': 20,
            'whitelist': 1,
        }
        data = {
            'accessToken': access_token,
            'deviceId': actual_fixed_device_id,
            'header': data2,
            'appType': '2',
            'appVersion': '6.4.0.3',
            'payload': data3,
        }

        # 计算X-Sign-For
        data_str = json.dumps(data, separators=(",", ":"))
        x_sign_for = getXsignFor(data_str)

        headers = {
                'Host': 'iot-aihome.hismarttv.com',
                'Content-Type': 'application/json; charset=utf-8',
                'Connection': 'Keep-Alive',
                'Accept-Encoding': 'gzip',
                'User-Agent': 'okhttp/4.10.0',
                'X_REAL_HOST': '220.243.140.228',
                'X-Sign-For': x_sign_for
            }
        
        try:
            async with self.session.post(url, headers=headers, data=data_str) as response:
                if response.status != 200:
                    _LOGGER.error(f"获取所有设备API返回错误状态: {response.status}")
                    return None
                
                result = await response.json()
                _LOGGER.debug(f"获取所有设备API返回响应: {result}")
                
                # 处理新的响应格式
                if "payload" in result and "status" in result["payload"]:
                    status = result["payload"]["status"]
                    if status == "SUCCESS":
                        device_list = result["payload"].get("devices", [])
                        devices = {
                            "ac": {},
                            "fresh_air": {},
                            "customer_id": customer_id  # 使用传入的 customer_id 参数
                        }
                        for device in device_list:
                            if "categoryCode" in device and "deviceId" in device:
                                device_type_name = device.get("product", {}).get("name", "")
                                category_code = device["categoryCode"]
                                _LOGGER.debug(f"设备: {device_type_name}, 类别代码: {category_code}")
                                
                                # 使用传入的 customer_id，而不是从设备信息中提取
                                extracted_customer_id = customer_id

                                # 获取房间名称
                                room_name = device.get("roomName", "")
                                device_name = device.get("deviceName", "")
                                
                                # 检查设备结构，寻找房间信息的其他可能字段
                                _LOGGER.debug(f"设备完整结构: {device}")
                                _LOGGER.debug(f"设备 roomName: '{room_name}', deviceName: '{device_name}', product.name: '{device_type_name}'")
                                
                                # 尝试从其他可能的字段获取房间信息
                                if not room_name:
                                    # 检查room字段
                                    room_info = device.get("room", {})
                                    if isinstance(room_info, dict):
                                        room_name = room_info.get("name", "")
                                    elif isinstance(room_info, str):
                                        room_name = room_info
                                    _LOGGER.debug(f"从room字段获取房间名称: '{room_name}'")
                                    
                                    # 检查location字段
                                    if not room_name:
                                        location_info = device.get("location", {})
                                        if isinstance(location_info, dict):
                                            room_name = location_info.get("name", "")
                                        elif isinstance(location_info, str):
                                            room_name = location_info
                                        _LOGGER.debug(f"从location字段获取房间名称: '{room_name}'")
                                    
                                    # 检查address字段
                                    if not room_name:
                                        address_info = device.get("address", "")
                                        if address_info:
                                            room_name = address_info
                                        _LOGGER.debug(f"从address字段获取房间名称: '{room_name}'")
                                    
                                    # 如果仍然没有房间名称，基于设备ID生成默认房间名称
                                    if not room_name:
                                        # 提取设备ID的最后几位作为房间标识
                                        if "deviceId" in device:
                                            device_id_suffix = device["deviceId"][-4:]
                                            room_name = f"区域{device_id_suffix}"
                                            _LOGGER.debug(f"基于设备ID生成默认房间名称: '{room_name}'")
                                        else:
                                            room_name = "未知区域"
                                            _LOGGER.debug(f"设备ID不存在，使用默认房间名称: '{room_name}'")
                                
                                # 构建显示名称：房间名 + 设备名
                                if room_name and device_name:
                                    display_name = f"{room_name}{device_name}"
                                elif room_name:
                                    display_name = f"{room_name}{device_type_name}"
                                elif device_name:
                                    display_name = device_name
                                else:
                                    # 如果没有房间信息和设备名称，基于设备ID生成唯一名称
                                    device_id_suffix = device["deviceId"][-4:]
                                    display_name = f"{device_type_name}_{device_id_suffix}"
                                
                                _LOGGER.debug(f"最终显示名称: '{display_name}'")
                                
                                device_info = {
                                    "wifiId": device.get("comModuleId", device.get("deviceId")),  # 使用comModuleId作为wifiId
                                    "deviceTypeName": device_type_name,
                                    "deviceId": device["deviceId"],
                                    "customerId": extracted_customer_id,  # 从设备信息中提取 customer_id，没有则返回None
                                    "productCode": device.get("productCode"),  # 从设备信息中提取 product_code
                                    "roomName": room_name,  # 房间名称
                                    "deviceName": device_name,  # 设备名称
                                    "displayName": display_name  # 显示名称（房间+设备）
                                }
                                # 根据类别代码判断设备类型
                                if "aircondition" in category_code or "ac" in category_code.lower():
                                    devices["ac"][device["deviceId"]] = device_info
                                    _LOGGER.debug(f"识别为空调设备: {device_type_name}")
                                elif "freshair" in category_code or "fresh_air" in category_code or "air" in category_code.lower():
                                    devices["fresh_air"][device["deviceId"]] = device_info
                                    _LOGGER.debug(f"识别为新风设备: {device_type_name}")
                                else:
                                    _LOGGER.debug(f"未识别的设备类型: {device_type_name}, 类别代码: {category_code}")
                                    # 尝试根据设备名称判断
                                    if "空调" in device_type_name:
                                        devices["ac"][device["deviceId"]] = device_info
                                        _LOGGER.debug(f"根据设备名称识别为空调设备: {device_type_name}")
                                    elif "新风" in device_type_name or "空气" in device_type_name:
                                        devices["fresh_air"][device["deviceId"]] = device_info
                                        _LOGGER.debug(f"根据设备名称识别为新风设备: {device_type_name}")
                                    else:
                                        _LOGGER.warning(f"无法识别的设备: {device_type_name}, 类别代码: {category_code}")

                        # 注意：不从设备中提取到 customer_id 时，保持为 None
                        if devices["customer_id"] is None:
                            _LOGGER.warning("未能从设备信息中提取 customer_id")

                        return devices
                    else:
                        _LOGGER.error(f"获取所有设备失败，状态: {status}")
                else:
                    _LOGGER.error(f"获取所有设备API返回无效响应格式: {result}")
        except Exception as e:
            _LOGGER.error(f"获取所有设备失败: {str(e)}")
        
        return None


class HiSenseAC(HisenseDevice):
    def __init__(self, wifi_id, device_id, refresh_token, session, customer_id=None, home_id=None, product_code="hitachi_cat1_ac_default", access_token=None, room_name=None, display_name=None):
        super().__init__(wifi_id, device_id, refresh_token, session, customer_id, home_id, product_code, access_token, room_name, display_name)
        
        # 定时相关URL
        self.timer_add_url = f"{self.url_head}/cloudTimers/add"
        self.timer_update_url = f"{self.url_head}/cloudTimers/update"
        self.timer_delete_url = f"{self.url_head}/cloudTimers/delete"
        self.timer_list_url = f"{self.url_head}/cloudTimers/list"
        self.timer_get_last_url = f"{self.url_head}/cloudTimers/getLast"
        
        # 根据中央空调抓包数据更新的数据模板
        # 注意：顶层deviceId使用固定值，payload中使用实际的设备ID
        self.base_template = {
            "deviceId": self.fixed_device_id,  # 使用固定值
            "appType": "2",
            "appVersion": "6.4.0.3",
            "header": {
                "messageId": self._generate_message_id()
            }
        }
        self.power_data_template = {
            **self.base_template,
            "sourceName": "smartlifeAppH5",
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": "20",
                "exclusionFlag": 1,
                "customerId": self.customer_id,
                "partnerId": "10005",
                "actions": [
                    {
                        "command": "connector.device.command.Power",
                        "params": {
                            "onAndOff": {
                                "value": "1"
                            }
                        }
                    }
                ]
            }
        }
        self.check_data_template = {
            **self.base_template,
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": 20,
                "partnerId": "10005",
                "customerId": self.customer_id
            }
        }
        self.command_data_template = {
            **self.base_template,
            "sourceName": "smartlifeAppH5",
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": "20",
                "exclusionFlag": 1,
                "customerId": self.customer_id,
                "partnerId": "10005",
                "actions": []
            }
        }
        # 扩展状态
        self.status.update({
            "hvac_mode": "off",
            "temperature": 16,
            "current_temperature": 0,
            "fan_mode": "auto",
            "fault": "0",
            "fault_central_ac": "--",
            "ventilation_fault": "0"
        })
        self.hvac_mode_lookup = {
            0: "FAN_ONLY",
            1: "HEAT",
            2: "COOL",
            3: "DRY",
            4: "AUTO",
        }
        self.fan_mode_lookup = {
            0: "AUTO",
            1: "DIFFUSE",
            2: "LOW",
            3: "MEDIUM",
            4: "HIGH",
        }

    async def _send_command(self, url, command_data):
        import ssl
        from aiohttp import TCPConnector, ClientTimeout
        
        if not self.access_token:
            _LOGGER.error("access_token不存在")
            return False

        self._last_response_updated_states = False
        is_execute_url = "execute" in url
        
        try:
            if is_execute_url:
                command_data_with_token = {
                    "header": command_data["header"],
                    "deviceId": command_data["deviceId"],
                    "appVersion": command_data["appVersion"],
                    "payload": command_data["payload"],
                    "accessToken": self.access_token,
                    "appType": command_data.get("appType", "2"),
                    "sourceName": command_data.get("sourceName", "smartlifeAppH5")
                }
            else:
                command_data_with_token = {
                    "deviceId": command_data["deviceId"],
                    "payload": command_data["payload"],
                    "accessToken": self.access_token,
                    "header": command_data["header"],
                    "appVersion": command_data["appVersion"]
                }
            
            post_url = url
            data_str = json.dumps(command_data_with_token, separators=(",", ":"))
            x_sign_for = getXsignFor(data_str)
            headers_with_sign = dict(self.headers)
            headers_with_sign['X-Sign-For'] = x_sign_for
            _LOGGER.debug(f"X-Sign-For: {x_sign_for}")
            _LOGGER.debug(f"发送命令: {data_str}")
            
            timeout = ClientTimeout(total=30, connect=10)
            async with self.session.post(post_url, headers=headers_with_sign, data=data_str, timeout=timeout) as response:
                if response.status != 200:
                    _LOGGER.error(f"命令执行失败，状态码: {response.status}")
                    return False
                
                result = await response.json()
                _LOGGER.debug(f"响应内容: {result}")
                if "payload" in result and "status" in result["payload"]:
                    status = result["payload"]["status"]
                    if status == "SUCCESS":
                        self.__update(result)
                        return True
                    else:
                        # 获取更详细的错误信息
                        error_info = result["payload"].get("error", {})
                        error_code = error_info.get("code", "未知")
                        error_msg = error_info.get("message", "无错误信息")
                        _LOGGER.error(f"命令执行失败，状态: {status}, 错误码: {error_code}, 错误信息: {error_msg}, 完整响应: {result}")
                elif "resultCode" in result:
                    _LOGGER.error(f"命令执行失败，错误代码: {result.get('resultCode')}, 错误描述: {result.get('errorDesc')}")
                else:
                    _LOGGER.error(f"命令执行API返回无效响应格式: {result}")
                return False
        except aiohttp.ClientConnectorError as e:
            _LOGGER.error(f"连接服务器失败: {str(e)}")
            return False
        except aiohttp.ServerDisconnectedError as e:
            _LOGGER.error(f"服务器断开连接: {str(e)}")
            return False
        except aiohttp.ClientError as e:
            _LOGGER.error(f"HTTP客户端错误: {str(e)}")
            return False
        except json.JSONDecodeError as e:
            _LOGGER.error(f"响应解析失败: {str(e)}")
            return False
        except Exception as e:
            _LOGGER.error(f"请求异常: {type(e).__name__}: {str(e)}")
            return False

    async def _robust_send_command(self, url, command_data):
        async with self._command_lock:
            # 首先尝试发送命令
            for attempt in range(2):
                if await self._send_command(url, command_data):
                    return True

                # 第一次尝试失败，尝试刷新 token 后重试
                if attempt == 0:
                    _LOGGER.info("尝试刷新令牌并重试命令")
                    if not await self.refresh():
                        _LOGGER.error("刷新令牌失败")
                        return False
            
            _LOGGER.error("命令发送失败，已尝试最大次数")
            return False

    def __update(self, result):
        try:
            if "payload" in result:
                if "device" in result["payload"] and "states" in result["payload"]["device"]:
                    states = result["payload"]["device"]["states"]
                elif "states" in result["payload"]:
                    states = result["payload"]["states"]
                else:
                    return
                
                if states:
                    self._last_response_updated_states = True
                    new_status = {}
                    new_status["power_on"] = states.get("powerStatus") == "1"
                    new_status["hvac_mode"] = self._parse_work_mode(states.get("workMode", "0"))
                    new_status["temperature"] = float(states.get("setTemperature", "16"))
                    # 修复当前温度显示问题，当realTemperature不存在时使用None
                    real_temp = states.get("realTemperature")
                    new_status["current_temperature"] = float(real_temp) if real_temp else None
                    new_status["fan_mode"] = self._parse_wind_speed(states.get("windSpeed", "0"))
                    new_status["fault"] = states.get("fault", "0")
                    new_status["fault_central_ac"] = states.get("Fault.CentralAC", "--")
                    new_status["ventilation_fault"] = states.get("VentilationFault", "0")
                    for key, value in states.items():
                        new_status[key] = value
                    
                    # 使用新的update_status方法更新状态
                    self.update_status(new_status)
        except KeyError:
            _LOGGER.error("更新状态失败：响应格式不正确")
            return False
    
    def _parse_work_mode(self, mode_value: str) -> str:
        mode_map = {
            "1": "cool",
            "2": "dry",
            "3": "fan_only",
            "4": "heat"
        }
        return mode_map.get(mode_value, "off")
    
    def _parse_wind_speed(self, speed_value: str) -> str:
        # 注意：API 的风速值是反过来的
        # 0=自动, 1=高风, 2=中风, 3=低风
        speed_map = {
            "0": "auto",
            "1": "high",
            "2": "medium",
            "3": "low"
        }
        return speed_map.get(speed_value, "auto")

    async def turn_on(self):
        """开启空调
        
        返回:
            bool: 命令发送成功返回True
        """
        command_data = deepcopy(self.power_data_template)
        command_data["payload"]["actions"][0]["params"]["onAndOff"]["value"] = "1"
        success = await self._robust_send_command(self.power_url, command_data)
        if success:
            # 云端响应已包含 states 时以设备状态为准，否则本地兜底
            self._apply_local_fallback({"power_on": True})
            _LOGGER.debug("开启空调成功")
        else:
            _LOGGER.error("开启空调失败")
        return success

    async def turn_off(self):
        """关闭空调
        
        返回:
            bool: 命令发送成功返回True
        """
        command_data = deepcopy(self.power_data_template)
        command_data["payload"]["actions"][0]["params"]["onAndOff"]["value"] = "0"
        success = await self._robust_send_command(self.power_url, command_data)
        if success:
            self._apply_local_fallback({"power_on": False})
            _LOGGER.debug("关闭空调成功")
        else:
            _LOGGER.error("关闭空调失败")
        return success

    async def set_hvac_mode(self, mode: str):
        """设置空调模式
        
        参数:
            mode: 模式字符串 (heat/cool/dry/fan_only)
            
        返回:
            bool: 命令发送成功返回True
        """
        # 空调模式值范围是 1-4: 1=制冷, 2=除湿, 3=送风, 4=制热
        mode_map = {
            "heat": "4",  # 制热模式
            "cool": "1",  # 制冷模式
            "dry": "2",  # 除湿模式
            "fan_only": "3"  # 送风模式
        }
        mode_value = mode_map.get(mode, "4")  # 默认制热模式
        command_data = deepcopy(self.command_data_template)
        command_data["payload"]["actions"].append({
            "command": "connector.device.command.SetModes",
            "params": {
                "modes": {
                    "value": mode_value
                }
            }
        })
        
        # 发送命令并等待结果
        success = await self._robust_send_command(self.command_url, command_data)
        if success:
            self._apply_local_fallback({"hvac_mode": mode})
            _LOGGER.debug(f"设置模式成功: {mode}")
        else:
            _LOGGER.error(f"设置模式失败: {mode}")
        return success

    async def set_temperature(self, temperature: float):
        """设置温度
        
        参数:
            temperature: 温度值 (16-32)
            
        返回:
            bool: 命令发送成功返回True
        """
        command_data = deepcopy(self.command_data_template)
        command_data["payload"]["actions"].append({
            "command": "connector.device.command.SetTemperature",
            "params": {
                "setTemperatureCold": {
                    "value": str(int(temperature))
                }
            }
        })
        
        # 发送命令并等待结果
        success = await self._robust_send_command(self.command_url, command_data)
        if success:
            self._apply_local_fallback({"temperature": temperature})
            _LOGGER.debug(f"设置温度成功: {temperature}°C")
        else:
            _LOGGER.error(f"设置温度失败: {temperature}°C")
        return success

    async def set_fan_mode(self, fan_mode: str):
        """设置风速模式
        
        参数:
            fan_mode: 风速模式 (auto/high/medium/low)
            
        返回:
            bool: 命令发送成功返回True
        """
        # 注意：API 的风速值是反过来的
        # 0=自动, 1=高风, 2=中风, 3=低风
        fan_mode_map = {
            "auto": "0",
            "high": "1",
            "medium": "2",
            "low": "3"
        }
        fan_mode_value = fan_mode_map.get(fan_mode, "0")
        command_data = deepcopy(self.command_data_template)
        command_data["payload"]["actions"].append({
            "command": "connector.device.command.SetWindSpeed",
            "params": {
                "windSpeed": {
                    "value": fan_mode_value
                }
            }
        })
        
        # 发送命令并等待结果
        success = await self._robust_send_command(self.command_url, command_data)
        if success:
            self._apply_local_fallback({"fan_mode": fan_mode})
            _LOGGER.debug(f"设置风速成功: {fan_mode}")
        else:
            _LOGGER.error(f"设置风速失败: {fan_mode}")
        return success

    async def send_logic_command(self, id: int, param: int):
        """发送逻辑命令（保留旧方法）
        
        参数:
            id: 命令ID
            param: 参数值
            
        返回:
            bool: 命令发送成功返回True
        """
        command_data = deepcopy(self.command_data_template)
        command_data["payload"]["actions"].append({
            "command": "connector.device.command.SetModes",
            "params": {
                "modes": {
                    "value": str(param)
                }
            }
        })
        return await self._robust_send_command(self.command_url, command_data)

    async def check_status(self, force=False):
        """检查设备状态，返回是否成功获取到云端状态"""
        # 避免频繁调用API，增加缓存机制
        current_time = time.time()
        if hasattr(self, '_last_check_time') and not force:
            # 1秒内不重复调用API
            if current_time - self._last_check_time < 1:
                return True
        
        success = await self._robust_send_command(self.check_url, self.check_data_template)
        self._last_check_time = current_time
        return success

    def get_status(self):
        """获取设备状态"""
        return self.status

    async def start_countdown_timer(self, hours: float, action: str = None):
        """
        启动倒计时定时（空调使用云端定时任务）
        :param hours: 倒计时小时数，支持0.5-24小时
        :param action: 动作类型 "on" 或 "off"，为None时自动根据当前状态确定
        :return: bool: 操作是否成功
        """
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
        """取消倒计时定时（空调删除所有云端定时任务）
        :return: bool: 操作是否成功
        """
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
        """
        添加定时任务（指定具体时间点）
        :param time_point: 定时时间，格式 "HH:MM"，如 "09:30"
        :param action: 动作类型 "on" 或 "off"
        :param date: 定时日期，格式 "YYYY-MM-DD"，默认今天
        :return: 定时任务ID
        """
        from datetime import datetime
        
        if date is None:
            date = datetime.now().strftime("%Y-%m-%d")
        
        on_off_value = "1" if action == "on" else "0"
        
        timer_data = {
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": 20,
                "cloudTimer": {
                    "timerWay": 2,
                    "timerCycle": 1,
                    "timerCycleDetail": [{
                        "actions": [{
                            "command": "connector.device.command.Power",
                            "index": 0,
                            "params": {"onAndOff": {"value": on_off_value}}
                        }],
                        "seqNumber": 0,
                        "timePoint": time_point
                    }],
                    "timerCycleDays": date
                },
                "partnerId": "10005",
                "customerId": self.customer_id
            },
            "deviceId": self.fixed_device_id,  # 使用固定设备ID
            "accessToken": self.access_token,
            "header": {
                "languageId": 0,
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000)
            },
            "appVersion": "6.4.0"
        }

        result = await self._send_timer_command(self.timer_add_url, timer_data)
        if result and result.get("status") == "SUCCESS":
            await self.get_last_timer()
            await self.get_timer_list()
        return result

    async def add_countdown_timer(self, hours: float, action: str = None):
        """
        添加倒计时定时任务（自动删除现有定时）
        :param hours: 倒计时小时数，支持0.5-24小时
        :param action: 动作类型 "on" 或 "off"，为None时自动根据当前状态确定
        :return: 定时任务ID
        """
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
        
        return await self.add_timer(time_point, action, date)

    async def clear_timer(self):
        """清除定时任务
        
        注意：空调使用云端定时 API 删除所有定时任务
        
        返回:
            bool: 操作成功返回True
        """
        _LOGGER.debug("正在清除空调定时任务...")
        
        # 先获取定时列表
        timers = await self.get_timer_list()
        if not timers or "cloudTimers" not in timers or not timers["cloudTimers"]:
            _LOGGER.debug("没有定时任务需要删除")
            return True
        
        # 删除所有定时任务
        success = True
        for timer in timers["cloudTimers"]:
            # 空调使用 cloudTimerId 字段
            timer_id = timer.get("cloudTimerId")
            if timer_id:
                _LOGGER.debug(f"正在删除定时任务: {timer_id}")
                result = await self.delete_timer(timer_id)
                if result:
                    _LOGGER.debug(f"定时任务 {timer_id} 已删除")
                else:
                    _LOGGER.error(f"删除定时任务 {timer_id} 失败")
                    success = False
        
        return success

    @staticmethod
    def get_timer_options():
        """
        获取APP支持的定时选项列表
        :return: 定时选项字符串列表（如 ["0.5小时", "1小时", ...]）
        """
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

    async def update_timer(self, timer_id: int, time_point: str, action: str, date: str = None):
        """
        更新定时任务
        :param timer_id: 定时任务ID
        :param time_point: 定时时间，格式 "HH:MM"
        :param action: 动作类型 "on" 或 "off"
        :param date: 定时日期，格式 "YYYY-MM-DD"
        """
        from datetime import datetime
        
        if date is None:
            date = datetime.now().strftime("%Y-%m-%d")
        
        on_off_value = "1" if action == "on" else "0"
        
        timer_data = {
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": 20,
                "cloudTimer": {
                    "timerWay": 2,
                    "timerCycle": 1,
                    "timerCycleDetail": [{
                        "actions": [{
                            "command": "connector.device.command.Power",
                            "index": 0,
                            "params": {"onAndOff": {"value": on_off_value}}
                        }],
                        "seqNumber": 0,
                        "timePoint": time_point
                    }],
                    "timerCycleDays": date,
                    "cloudTimerId": timer_id
                },
                "partnerId": "10005",
                "customerId": self.customer_id
            },
            "deviceId": self.fixed_device_id,
            "accessToken": self.access_token,
            "appVersion": "6.4.0",
            "header": {
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000),
                "languageId": 0
            }
        }
        
        return await self._send_timer_command(self.timer_update_url, timer_data)

    async def delete_timer(self, timer_id: int):
        """
        删除定时任务
        :param timer_id: 定时任务ID
        """
        timer_data = {
            "deviceId": self.fixed_device_id,  # 使用固定设备ID
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": 20,
                "partnerId": "10005",
                "customerId": self.customer_id,
                "cloudTimerIds": [timer_id]
            },
            "accessToken": self.access_token,
            "header": {
                "timestamp": int(time.time() * 1000),
                "messageId": self._generate_message_id(),
                "languageId": 0
            },
            "appVersion": "6.4.0"
        }

        return await self._send_timer_command(self.timer_delete_url, timer_data)

    async def get_timer_list(self):
        """获取定时任务信息

        注意：空调使用云端定时 API 获取定时任务列表

        返回:
            dict: 定时任务信息或空字典
        """
        timer_data = {
            "deviceId": self.fixed_device_id,
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": 20,
                "partnerId": "10005",
                "taskType": 1,
                "customerId": self.customer_id
            },
            "accessToken": self.access_token,
            "appVersion": "6.4.0",
            "header": {
                "languageId": 0,
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000)
            }
        }

        result = await self._send_timer_command(self.timer_list_url, timer_data)
        return result

    def has_fault(self):
        """检查是否有故障"""
        return self.status.get("fault", "0") != "0" or \
               self.status.get("fault_central_ac", "--") != "--" or \
               self.status.get("ventilation_fault", "0") != "0"

    def get_fault_info(self):
        """获取故障信息"""
        fault_info = {
            "has_fault": False,
            "fault_code": self.status.get("fault", "0"),
            "fault_central_ac": self.status.get("fault_central_ac", "--"),
            "ventilation_fault": self.status.get("ventilation_fault", "0")
        }
        fault_info["has_fault"] = (
            fault_info["fault_code"] != "0" or
            fault_info["fault_central_ac"] != "--" or
            fault_info["ventilation_fault"] != "0"
        )
        return fault_info

    async def get_last_timer(self):
        """获取最新的定时任务"""
        timer_data = {
            "deviceId": self.fixed_device_id,  # 使用固定设备ID
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": 20,
                "partnerId": "10005",
                "taskType": 1,
                "customerId": self.customer_id
            },
            "accessToken": self.access_token,
            "appVersion": "6.4.0",
            "header": {
                "languageId": 0,
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000)
            }
        }

        return await self._send_timer_command(self.timer_get_last_url, timer_data)

    async def _send_timer_command(self, url, timer_data):
        """发送定时命令"""
        from aiohttp import ClientTimeout
        
        # 如果access_token不存在，尝试刷新
        if not self.access_token:
            _LOGGER.warning("access_token不存在，尝试刷新...")
            refresh_result = await self.refresh()
            if not refresh_result or not self.access_token:
                _LOGGER.error("无法获取access_token")
                return None
        
        timer_data["accessToken"] = self.access_token
        data_str = json.dumps(timer_data, separators=(",", ":"))
        x_sign_for = getXsignFor(data_str)
        headers_with_sign = dict(self.headers)
        headers_with_sign['X-Sign-For'] = x_sign_for
        
        timeout = ClientTimeout(total=30, connect=10)
        try:
            async with self.session.post(url, headers=headers_with_sign, data=data_str, timeout=timeout) as response:
                result = await response.json()
                _LOGGER.debug(f"定时命令响应: {result}")
                if "payload" in result and "status" in result["payload"]:
                    if result["payload"]["status"] == "SUCCESS":
                        return result["payload"]
                    else:
                        _LOGGER.error(f"定时命令失败: {result['payload']['status']}")
                return result
        except Exception as e:
            _LOGGER.error(f"定时命令异常: {type(e).__name__}: {str(e)}")
            return None

    async def refresh(self):
        """刷新token"""
        refresh_data = {
            'refreshToken': self.refresh_token,
            'appKey': '2',
            'format': '1',
        }
        try:
            async with self.session.post(self.refresh_url,
                                         headers=self.refresh_headers,
                                         data=refresh_data) as response:
                result = await response.json()
                if "data" in result and "token" in result["data"]:
                    self.access_token = result["data"]["token"]
                    _LOGGER.debug(f"获取访问令牌: {self.access_token}")
                    return True
                elif isinstance(result, list) and len(result) > 0 and "token" in result[0]:
                    self.access_token = result[0]["token"]
                    _LOGGER.debug(f"获取访问令牌: {self.access_token}")
                    return True
                else:
                    _LOGGER.error(f"刷新token失败，响应格式错误: {result}")
                    return False
        except Exception as e:
            _LOGGER.error(f"刷新token失败: {str(e)}")
            return False


class HiSenseFreshAir(HisenseDevice):
    """海信新风系统API类"""
    
    def __init__(self, wifi_id, device_id, refresh_token, session, customer_id=None, home_id=None, product_code="hitachiDcFs", access_token=None, room_name=None, display_name=None):
        super().__init__(wifi_id, device_id, refresh_token, session, customer_id, home_id, product_code, access_token, room_name, display_name)
        
        # 定时相关URL
        self.timer_add_url = f"{self.url_head}/cloudTimers/add"
        self.timer_update_url = f"{self.url_head}/cloudTimers/update"
        self.timer_delete_url = f"{self.url_head}/cloudTimers/delete"
        self.timer_list_url = f"{self.url_head}/cloudTimers/list"
        self.timer_get_last_url = f"{self.url_head}/cloudTimers/getLast"
        
        # 扩展状态
        self.status.update({
            "mode": "energy_save",
            "fan_speed_id": FRESH_AIR_FAN_SPEED_BY_KEY["medium"],
            "fan_speed": "medium",  # 开机默认为中风
            "timer_status": "off",
            "timer_hours": 0,
            "timer_option": "关闭",
            "timer_action": "0",
            "remain_time": "0",
            "filter_life": 100,
            "fault": "0",
            "fault_central_fs": "--"
        })
        
        self.mode_lookup = {
            0: "energy_save",    # 节能新风 (12)
            1: "circulation",    # 循环净化 (13)
            2: "ventilate",      # 普通换气 (14)
            3: "smart_auto",     # 智慧自动 (15)
        }
        self.fan_speed_lookup = dict(FRESH_AIR_FAN_SPEED_LOOKUP)
        
    def _create_command_data(self, actions):
        """创建命令数据，确保字段顺序与抓包一致"""
        return {
            "header": {
                "messageId": self._generate_message_id()
            },
            "deviceId": self.fixed_device_id,
            "appVersion": "6.4.0.3",
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": "20",
                "exclusionFlag": 1,
                "customerId": self.customer_id,
                "partnerId": "10005",
                "actions": actions
            }
        }
        
    def _create_power_data(self, power_value):
        """创建电源命令数据"""
        return {
            "header": {
                "messageId": self._generate_message_id()
            },
            "deviceId": self.fixed_device_id,
            "appVersion": "6.4.0.3",
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": "20",
                "exclusionFlag": 1,
                "customerId": self.customer_id,
                "partnerId": "10005",
                "actions": [
                    {
                        "command": "connector.device.command.Power",
                        "params": {
                            "onAndOff": {
                                "value": power_value
                            }
                        }
                    }
                ]
            }
        }
        
    def _create_check_data(self):
        """创建状态查询数据 - 字段顺序与抓包一致"""
        return {
            "deviceId": self.fixed_device_id,
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": 20,
                "partnerId": "10005",
                "customerId": self.customer_id
            },
            "header": {
                "messageId": self._generate_message_id(),
                "languageId": 0,
                "timestamp": int(time.time() * 1000)
            },
            "appVersion": "6.4.0"
        }
    
    async def refresh(self):
        """刷新token"""
        refresh_data = {
            'refreshToken': self.refresh_token,
            'appKey': '2',
            'format': '1',
        }
        try:
            async with self.session.post(self.refresh_url,
                                         headers=self.refresh_headers,
                                         data=refresh_data) as response:
                result = await response.json()
                if "data" in result and "token" in result["data"]:
                    self.access_token = result["data"]["token"]
                    _LOGGER.debug(f"刷新token成功: {self.access_token}")
                    return True
                elif isinstance(result, list) and len(result) > 0 and "token" in result[0]:
                    self.access_token = result[0]["token"]
                    _LOGGER.debug(f"刷新token成功: {self.access_token}")
                    return True
                else:
                    _LOGGER.error(f"刷新token失败，响应格式错误: {result}")
                    return False
        except Exception as e:
            _LOGGER.error(f"刷新token失败: {str(e)}")
            return False
    
    def _generate_message_id(self):
        """生成消息ID"""
        return generate_message_id()

    async def _send_command(self, url, command_data):
        from aiohttp import ClientTimeout
        # 确保access_token存在
        if not self.access_token:
            _LOGGER.error("access_token不存在")
            return False

        self._last_response_updated_states = False
        # 判断是命令请求还是状态查询请求
        is_execute_url = "execute" in url
        
        try:
            # 构建完整的请求数据，字段顺序必须与抓包一致
            if is_execute_url:
                # 命令请求格式: header -> deviceId -> appVersion -> payload -> accessToken -> appType -> sourceName
                command_data_with_token = {
                    "header": command_data["header"],
                    "deviceId": command_data["deviceId"],
                    "appVersion": command_data["appVersion"],
                    "payload": command_data["payload"],
                    "accessToken": self.access_token,
                    "appType": "2",
                    "sourceName": "smartlifeAppH5"
                }
            else:
                # 状态查询格式: deviceId -> payload -> accessToken -> header -> appVersion
                command_data_with_token = {
                    "deviceId": command_data["deviceId"],
                    "payload": command_data["payload"],
                    "accessToken": self.access_token,
                    "header": command_data["header"],
                    "appVersion": command_data["appVersion"]
                }
            
            post_url = url
            _LOGGER.debug(f"请求URL: {post_url}")
            _LOGGER.debug(f"access_token: {self.access_token}")
            # 计算X-Sign-For
            data_str = json.dumps(command_data_with_token, separators=(",", ":"))
            x_sign_for = getXsignFor(data_str)
            # 复制headers并添加X-Sign-For
            headers_with_sign = dict(self.headers)
            headers_with_sign['X-Sign-For'] = x_sign_for
            _LOGGER.debug(f"X-Sign-For: {x_sign_for}")
            _LOGGER.debug(f"发送命令: {data_str}")
            
            timeout = ClientTimeout(total=30, connect=10)
            async with self.session.post(post_url, headers=headers_with_sign, data=data_str, timeout=timeout) as response:
                _LOGGER.debug(f"响应状态码: {response.status}")
                if response.status != 200:
                    _LOGGER.error(f"命令执行失败，状态码: {response.status}")
                    return False
                
                result = await response.json()
                _LOGGER.debug(f"响应内容: {result}")
                # 处理新的响应格式
                if "payload" in result and "status" in result["payload"]:
                    status = result["payload"]["status"]
                    if status == "SUCCESS":
                        self._update_status(result)
                        return True
                    else:
                        # 获取更详细的错误信息
                        error_info = result["payload"].get("error", {})
                        error_code = error_info.get("code", "未知")
                        error_msg = error_info.get("message", "无错误信息")
                        _LOGGER.error(f"命令执行失败，状态: {status}, 错误码: {error_code}, 错误信息: {error_msg}, 完整响应: {result}")
                elif "response" in result and "status" in result["response"]:
                    # 处理另一种响应格式
                    status = result["response"]["status"]
                    if status == "SUCCESS":
                        self._update_status(result)
                        return True
                    else:
                        _LOGGER.error(f"命令执行失败，状态: {status}, 完整响应: {result}")
                elif "resultCode" in result:
                    # 处理错误响应格式
                    result_code = result["resultCode"]
                    error_desc = result.get("errorDesc", "未知错误")
                    _LOGGER.error(f"命令执行失败，错误代码: {result_code}, 错误描述: {error_desc}")
                else:
                    _LOGGER.error(f"命令执行API返回无效响应格式: {result}")
                return False
        except aiohttp.ClientConnectorError as e:
            _LOGGER.error(f"连接服务器失败: {str(e)}")
            return False
        except aiohttp.ServerDisconnectedError as e:
            _LOGGER.error(f"服务器断开连接: {str(e)}")
            return False
        except aiohttp.ClientError as e:
            _LOGGER.error(f"HTTP客户端错误: {str(e)}")
            return False
        except json.JSONDecodeError as e:
            _LOGGER.error(f"响应解析失败: {str(e)}")
            return False
        except Exception as e:
            _LOGGER.error(f"发送命令时发生未知错误: {str(e)}")
            return False

    async def _robust_send_command(self, url, command_data):
        async with self._command_lock:
            # 首先尝试发送命令
            for attempt in range(2):
                if await self._send_command(url, command_data):
                    return True

                # 第一次尝试失败，尝试刷新 token 后重试
                if attempt == 0:
                    _LOGGER.info("尝试刷新令牌并重试命令")
                    if not await self.refresh():
                        _LOGGER.error("刷新令牌失败")
                        return False
            
            _LOGGER.error("命令发送失败，已尝试最大次数")
            return False

    def _update_status(self, result):
        try:
            # 处理新的API响应格式
            if "payload" in result and "status" in result["payload"]:
                payload = result["payload"]
                _LOGGER.debug(f"更新状态，payload: {payload}")
                
                # 检查是否有device字段
                if "device" in payload and "states" in payload["device"]:
                    states = payload["device"]["states"]
                    _LOGGER.debug(f"设备状态: {states}")
                    
                    # 准备要更新的状态
                    updated_status = {}
                    
                    # 从states中提取状态信息
                    if "powerStatus" in states:
                        updated_status["power_on"] = states["powerStatus"] == "1"
                    if "workMode" in states:
                        work_mode = states["workMode"]
                        # 根据工作模式映射到内部模式
                        # 12=节能新风, 13=循环净化, 14=普通换气, 15=智慧自动
                        mode_map = {
                            "12": 0,  # 节能新风
                            "13": 1,  # 循环净化
                            "14": 2,  # 普通换气
                            "15": 3   # 智慧自动
                        }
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
                    
                    # 使用update_status方法更新状态并触发通知
                    if updated_status:
                        self._last_response_updated_states = True
                        self.update_status(updated_status)
        except Exception as e:
            _LOGGER.error(f"更新状态失败: {str(e)}")
        return

    async def turn_on(self):
        """开启新风系统
        
        返回:
            bool: 命令发送成功返回True
        """
        command_data = self._create_power_data("1")  # 开启命令
        success = await self._robust_send_command(self.power_url, command_data)
        if success:
            # 云端响应已包含 states 时以设备状态为准，否则本地兜底；不再强制覆盖风速
            self._apply_local_fallback({"power_on": True})
        return success

    async def turn_off(self):
        """关闭新风系统
        
        返回:
            bool: 命令发送成功返回True
        """
        command_data = self._create_power_data("0")  # 关闭命令
        success = await self._robust_send_command(self.power_url, command_data)
        if success:
            self._apply_local_fallback({"power_on": False})
        return success

    async def set_mode(self, mode_id: int):
        """设置新风系统模式
        
        参数:
            mode_id: 模式ID (0=节能新风, 1=循环净化, 2=普通换气, 3=智慧自动)
            
        返回:
            bool: 命令发送成功返回True
        """
        # 根据模式ID设置对应的值
        # 12=节能新风, 13=循环净化, 14=普通换气, 15=智慧自动
        mode_value_map = {
            0: "12",  # 节能新风
            1: "13",  # 循环净化
            2: "14",  # 普通换气
            3: "15"   # 智慧自动
        }
        mode_value = mode_value_map.get(mode_id, "12")
        actions = [{
            "command": "connector.device.command.SetModes",
            "params": {
                "modes": {
                    "value": mode_value
                }
            }
        }]
        command_data = self._create_command_data(actions)
        
        # 发送命令并等待结果
        success = await self._robust_send_command(self.command_url, command_data)
        if success:
            self._apply_local_fallback({
                "mode_id": mode_id,
                "mode": self.mode_lookup.get(mode_id, "energy_save")
            })
            _LOGGER.debug(f"设置模式成功: {self.status['mode']}")
        else:
            _LOGGER.error(f"设置模式失败，模式ID: {mode_id}")
        return success

    async def set_fan_speed(self, speed_id: int):
        """设置新风系统风速
        
        参数:
            speed_id: 风速ID (0=自动, 1=微风, 2=超低, 3=低风, 4=中风, 5=高风, 6=超高)
            
        返回:
            bool: 命令发送成功返回True
        """
        # 根据实际测试，API值与APP显示的对应关系：
        # API值: 0=自动, 1=高风, 2=中风, 3=低风, 4=超高, 5=超低, 6=微风
        speed_value = FRESH_AIR_FAN_SPEED_API_VALUES.get(speed_id, "0")
        actions = [{
            "command": "connector.device.command.SetWindSpeed",
            "params": {
                "windSpeed": {
                    "value": speed_value
                }
            }
        }]
        command_data = self._create_command_data(actions)
        
        # 发送命令并等待结果
        success = await self._robust_send_command(self.command_url, command_data)
        if success:
            self._apply_local_fallback({
                "fan_speed_id": speed_id,
                "fan_speed": self.fan_speed_lookup.get(speed_id, "auto")
            })
            _LOGGER.debug(f"设置风速成功: {self.status['fan_speed']}")
        else:
            _LOGGER.error(f"设置风速失败，风速ID: {speed_id}")
        return success

    async def check_status(self, force=False):
        # 避免频繁调用API，增加缓存机制
        current_time = time.time()
        if hasattr(self, '_last_check_time') and not force:
            # 1秒内不重复调用API
            if current_time - self._last_check_time < 1:
                return True
        
        # 使用devices/detail端点来获取设备状态
        command_data = self._create_check_data()
        success = await self._robust_send_command(self.check_url, command_data)
        self._last_check_time = current_time
        return success

    def get_status(self):
        return self.status

    async def start_countdown_timer(self, hours: float, action: str = None):
        """
        启动设备本地倒计时定时（APP使用的方式）
        :param hours: 倒计时小时数，支持0.5-24小时
        :param action: 动作类型 "on" 或 "off"，为None时自动根据当前状态确定
        :return: bool: 操作是否成功
        """
        if action is None:
            await self.check_status()
            action = "off" if self.status.get("power_on") else "on"
        
        timer_action_value = "1" if action == "on" else "0"
        
        actions = [{
            "command": "connector.device.command.TimerStart.rt",
            "params": {
                "timerAction": {"value": timer_action_value},
                "relativeTime": {"value": str(hours)}
            }
        }]
        command_data = self._create_command_data(actions)
        success = await self._robust_send_command(self.command_url, command_data)
        if success:
            self.update_status({
                "timer_status": "on",
                "timer_hours": float(hours),
                "timer_option": self._format_timer_option(hours),
                "timer_action": timer_action_value,
                "remain_time": str(hours),
            })
            _LOGGER.debug(f"设置本地定时成功: {hours}小时后{action}")
        else:
            _LOGGER.error(f"设置本地定时失败: {hours}小时后{action}")
        return success

    async def cancel_countdown_timer(self):
        """
        取消设备本地倒计时定时
        :return: bool: 操作是否成功
        """
        actions = [{
            "command": "connector.device.command.TimerCancel.rt",
            "params": {}
        }]
        command_data = self._create_command_data(actions)
        success = await self._robust_send_command(self.command_url, command_data)
        if success:
            self.update_status({
                "timer_status": "off",
                "timer_hours": 0,
                "timer_option": "关闭",
                "timer_action": "0",
                "remain_time": "0",
            })
            _LOGGER.debug("取消本地定时成功")
        else:
            _LOGGER.error("取消本地定时失败")
        return success

    @staticmethod
    def _format_timer_option(hours) -> str:
        """将小时数格式化为定时选项文本。"""
        try:
            hours = float(hours)
        except (TypeError, ValueError):
            return "关闭"
        if hours <= 0:
            return "关闭"
        return f"{int(hours)}小时" if hours == int(hours) else f"{hours}小时"

    def has_fault(self):
        """检查是否有故障"""
        return self.status.get("fault", "0") != "0" or \
               self.status.get("fault_central_fs", "--") != "--"

    def get_fault_info(self):
        """获取故障信息"""
        fault_info = {
            "has_fault": False,
            "fault_code": self.status.get("fault", "0"),
            "fault_central_fs": self.status.get("fault_central_fs", "--")
        }
        fault_info["has_fault"] = (
            fault_info["fault_code"] != "0" or
            fault_info["fault_central_fs"] != "--"
        )
        return fault_info

    async def add_timer(self, time_point: str, action: str, date: str = None):
        """
        添加定时任务
        :param time_point: 定时时间，格式 "HH:MM"，如 "09:30"
        :param action: 动作类型 "on" 或 "off"
        :param date: 定时日期，格式 "YYYY-MM-DD"，默认今天
        :return: 定时任务ID
        """
        from datetime import datetime
        
        if date is None:
            date = datetime.now().strftime("%Y-%m-%d")
        
        on_off_value = "1" if action == "on" else "0"
        
        timer_data = {
            "deviceId": self.fixed_device_id,  # 使用固定设备ID
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": 20,
                "cloudTimer": {
                    "timerWay": 2,
                    "timerCycle": 1,
                    "timerCycleDetail": [{
                        "actions": [{
                            "index": 0,
                            "command": "connector.device.command.Power",
                            "params": {"onAndOff": {"value": on_off_value}}
                        }],
                        "seqNumber": 0,
                        "timePoint": time_point
                    }],
                    "timerCycleDays": date
                },
                "customerId": self.customer_id,
                "partnerId": "10005"
            },
            "accessToken": self.access_token,
            "header": {
                "languageId": 0,
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000)
            },
            "appVersion": "6.4.0"
        }
        
        result = await self._send_timer_command(self.timer_add_url, timer_data)
        if result and result.get("status") == "SUCCESS":
            await self.get_last_timer()
            await self.get_timer_list()
        return result

    async def add_countdown_timer(self, hours: float, action: str = None):
        """
        添加倒计时定时任务（自动删除现有定时）
        :param hours: 倒计时小时数，支持0.5-24小时
        :param action: 动作类型 "on" 或 "off"，为None时自动根据当前状态确定
        :return: 定时任务ID
        """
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
        
        return await self.add_timer(time_point, action, date)

    async def clear_timer(self):
        """清除定时任务
        
        注意：使用 CancelTimer 命令取消定时任务
        
        返回:
            bool: 操作成功返回True
        """
        _LOGGER.debug("正在取消定时任务...")
        
        # 构建取消定时命令数据
        command_data = {
            "header": {
                "messageId": self._generate_message_id()
            },
            "deviceId": self.fixed_device_id,
            "appVersion": "6.4.0.3",
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": "20",
                "exclusionFlag": 1,
                "customerId": self.customer_id,
                "partnerId": "10005",
                "actions": [
                    {
                        "command": "connector.device.command.CancelTimer",
                        "params": {}
                    }
                ]
            },
            "accessToken": self.access_token,
            "appType": "2",
            "sourceName": "smartlifeAppH5"
        }

        result = await self._robust_send_command(self.command_url, command_data)
        if result:
            _LOGGER.debug("定时任务已取消")
            return True
        else:
            _LOGGER.error("取消定时任务失败")
            return False

    @staticmethod
    def get_timer_options():
        """
        获取APP支持的定时选项列表
        :return: 定时选项字符串列表（如 ["0.5小时", "1小时", ...]）
        """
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

    async def update_timer(self, timer_id: int, time_point: str, action: str, date: str = None):
        """
        更新定时任务
        :param timer_id: 定时任务ID
        :param time_point: 定时时间，格式 "HH:MM"
        :param action: 动作类型 "on" 或 "off"
        :param date: 定时日期，格式 "YYYY-MM-DD"
        """
        from datetime import datetime
        
        if date is None:
            date = datetime.now().strftime("%Y-%m-%d")
        
        on_off_value = "1" if action == "on" else "0"
        
        timer_data = {
            "deviceId": self.fixed_device_id,
            "payload": {
                "deviceId": self.real_device_id,
                "cloudTimer": {
                    "timerWay": 2,
                    "timerCycle": 1,
                    "timerCycleDetail": [{
                        "actions": [{
                            "command": "connector.device.command.Power",
                            "index": 0,
                            "params": {"onAndOff": {"value": on_off_value}}
                        }],
                        "seqNumber": 0,
                        "timePoint": time_point
                    }],
                    "timerCycleDays": date,
                    "cloudTimerId": timer_id
                },
                "partnerId": "10005",
                "customerId": self.customer_id,
                "sourceType": 20
            },
            "accessToken": self.access_token,
            "appVersion": "6.4.0",
            "header": {
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000),
                "languageId": 0
            }
        }
        
        return await self._send_timer_command(self.timer_update_url, timer_data)

    async def delete_timer(self, timer_id: int):
        """
        删除定时任务
        :param timer_id: 定时任务ID
        """
        timer_data = {
            "deviceId": self.fixed_device_id,  # 使用固定设备ID
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": 20,
                "partnerId": "10005",
                "customerId": self.customer_id,
                "cloudTimerIds": [timer_id]
            },
            "accessToken": self.access_token,
            "header": {
                "timestamp": int(time.time() * 1000),
                "messageId": self._generate_message_id(),
                "languageId": 0
            },
            "appVersion": "6.4.0"
        }

        return await self._send_timer_command(self.timer_delete_url, timer_data)

    async def get_timer_list(self):
        """获取定时任务信息

        注意：定时任务信息从设备状态中的 remain_time 字段获取

        返回:
            dict: 定时任务信息或空字典
        """
        # 先刷新设备状态
        await self.check_status()

        # 从状态中获取定时信息
        timers = {}
        remain_time = self.status.get("remain_time")
        timer_action = self.status.get("timer_action", "0")

        if remain_time and remain_time != "--" and float(remain_time) > 0:
            # 有定时任务
            action = "off" if timer_action == "0" else "on"
            timers["current"] = {
                "remainTime": remain_time,
                "action": action
            }
            _LOGGER.debug(f"发现定时任务: 剩余{remain_time}小时, 动作: {action}")
        else:
            _LOGGER.debug("没有定时任务")

        return timers

    async def get_last_timer(self):
        """获取最新的定时任务"""
        timer_data = {
            "deviceId": self.fixed_device_id,  # 使用固定设备ID
            "payload": {
                "deviceId": self.real_device_id,
                "sourceType": 20,
                "partnerId": "10005",
                "taskType": 1,
                "customerId": self.customer_id
            },
            "accessToken": self.access_token,
            "appVersion": "6.4.0",
            "header": {
                "languageId": 0,
                "messageId": self._generate_message_id(),
                "timestamp": int(time.time() * 1000)
            }
        }

        return await self._send_timer_command(self.timer_get_last_url, timer_data)

    async def _send_timer_command(self, url, timer_data):
        """发送定时命令"""
        from aiohttp import ClientTimeout
        
        # 如果access_token不存在，尝试刷新
        if not self.access_token:
            _LOGGER.warning("access_token不存在，尝试刷新...")
            refresh_result = await self.refresh()
            if not refresh_result or not self.access_token:
                _LOGGER.error("无法获取access_token")
                return None
        
        timer_data["accessToken"] = self.access_token
        data_str = json.dumps(timer_data, separators=(",", ":"))
        x_sign_for = getXsignFor(data_str)
        headers_with_sign = dict(self.headers)
        headers_with_sign['X-Sign-For'] = x_sign_for
        
        timeout = ClientTimeout(total=30, connect=10)
        try:
            async with self.session.post(url, headers=headers_with_sign, data=data_str, timeout=timeout) as response:
                result = await response.json()
                _LOGGER.debug(f"定时命令响应: {result}")
                if "payload" in result and "status" in result["payload"]:
                    if result["payload"]["status"] == "SUCCESS":
                        return result["payload"]
                    else:
                        _LOGGER.error(f"定时命令失败: {result['payload']['status']}")
                return result
        except Exception as e:
            _LOGGER.error(f"定时命令异常: {type(e).__name__}: {str(e)}")
            return None

    async def refresh(self):
        """刷新token"""
        refresh_data = {
            'refreshToken': self.refresh_token,
            'appKey': '2',
            'format': '1',
        }
        try:
            async with self.session.post(self.refresh_url,
                                         headers=self.refresh_headers,
                                         data=refresh_data) as response:
                result = await response.json()
                if "data" in result and "token" in result["data"]:
                    self.access_token = result["data"]["token"]
                    _LOGGER.debug(f"获取访问令牌: {self.access_token}")
                    return True
                elif isinstance(result, list) and len(result) > 0 and "token" in result[0]:
                    self.access_token = result[0]["token"]
                    _LOGGER.debug(f"获取访问令牌: {self.access_token}")
                    return True
                else:
                    _LOGGER.error(f"刷新token失败，响应格式错误: {result}")
                    return False
        except Exception as e:
            _LOGGER.error(f"刷新token失败: {str(e)}")
            return False