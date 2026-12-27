"""
海信设备按钮实体模块

此模块实现Home Assistant的ButtonEntity，用于提供设备控制按钮。
按钮实体允许用户通过点击按钮执行特定操作。

提供的按钮：
- 强制更新按钮：立即刷新设备状态
- 刷新令牌按钮：刷新API访问令牌
"""
from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import DOMAIN
from homeassistant.const import EntityCategory
import logging

# 获取日志记录器
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    """
    设置按钮实体

    为每个设备创建强制更新和刷新令牌按钮，使用Coordinator获取数据。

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
        # 为每个设备添加按钮
        entities.append(HisenseACUpdateButton(coordinator, api, config_entry.entry_id, device_id))
        entities.append(HisenseACRefreshTokenButton(coordinator, api, config_entry.entry_id, device_id))

    async_add_entities(entities, True)


class HisenseACUpdateButton(CoordinatorEntity, ButtonEntity):
    """
    强制更新按钮实体

    点击此按钮会立即刷新设备状态，绕过正常的更新间隔。
    适用于需要立即获取最新状态的场景。
    """

    _attr_has_entity_name = True  # 使用实体名称翻译

    def __init__(self, coordinator, api, config_entry_id, device_id):
        """
        初始化强制更新按钮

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
        self._attr_unique_id = f"{device_id}_force_update_button"  # 唯一ID
        self._attr_icon = "mdi:refresh"  # 刷新图标
        self._attr_translation_key = "force_update"  # 翻译键

    @property
    def entity_category(self):
        """
        返回实体类别

        按钮属于配置类别，显示在配置区域。

        返回:
            EntityCategory: 实体类别（CONFIG）
        """
        return EntityCategory.CONFIG

    def _get_device_name(self):
        """
        根据设备类型返回设备名称

        优先使用显示名称（房间+设备类型），如果没有则使用默认名称。

        返回:
            str: 设备名称（如"儿童房空调"或"新风系统"）
        """
        # 优先使用显示名称（房间+设备类型）
        if hasattr(self._api, 'display_name') and self._api.display_name:
            return self._api.display_name
        # 如果没有显示名称，根据设备类型返回默认名称
        if hasattr(self._api, 'hvac_mode_lookup'):
            return "空调"
        else:
            return "新风系统"

    @property
    def device_info(self):
        """
        返回设备信息

        返回:
            dict: 设备信息字典，用于将实体关联到设备
        """
        return {
            "identifiers": {(DOMAIN, self._api.device_id)},
            "name": self._get_device_name(),
            "manufacturer": "Hisense",
        }

    async def async_press(self):
        """
        处理按钮按下事件

        调用协调器强制刷新设备状态。
        """
        _LOGGER.debug(f"按下强制更新按钮: {self._attr_unique_id}")
        if not await self.coordinator.async_refresh_device(
            self._device_id, preserve_state=False
        ):
            raise HomeAssistantError("强制更新设备状态失败")


class HisenseACRefreshTokenButton(CoordinatorEntity, ButtonEntity):
    """
    刷新令牌按钮实体

    点击此按钮会刷新API访问令牌。
    当令牌即将过期或出现认证错误时使用。
    """

    _attr_has_entity_name = True  # 使用实体名称翻译

    def __init__(self, coordinator, api, config_entry_id, device_id):
        """
        初始化刷新令牌按钮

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
        self._attr_unique_id = f"{device_id}_refresh_token"  # 唯一ID
        self._attr_icon = "mdi:refresh"  # 刷新图标
        self._attr_translation_key = "refresh_token"  # 翻译键

    @property
    def entity_category(self):
        """
        返回实体类别

        按钮属于配置类别。

        返回:
            EntityCategory: 实体类别（CONFIG）
        """
        return EntityCategory.CONFIG

    def _get_device_name(self):
        """
        根据设备类型返回设备名称

        通过检查hvac_mode_lookup属性判断设备类型。

        返回:
            str: 设备名称（"空调"或"新风系统"）
        """
        if hasattr(self._api, 'hvac_mode_lookup'):
            return "空调"
        else:
            return "新风系统"

    @property
    def device_info(self):
        """
        返回设备信息

        返回:
            dict: 设备信息字典
        """
        return {
            "identifiers": {(DOMAIN, self._api.device_id)},
            "name": self._get_device_name(),
            "manufacturer": "Hisense",
        }

    async def async_press(self):
        """
        处理按钮按下事件

        调用API刷新访问令牌。
        """
        _LOGGER.debug(f"按下刷新令牌按钮: {self._attr_unique_id}")
        if not await self._api.refresh(force=True):
            raise HomeAssistantError("刷新访问令牌失败")
