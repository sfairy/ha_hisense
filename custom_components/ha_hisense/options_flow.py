"""
海信爱家配置选项流程模块

此模块实现OptionsFlow，允许用户在集成配置后修改选项。
通过选项流程，用户可以：
- 调整设备状态更新间隔
- 配置其他高级选项

访问方式：
集成页面 -> 海信爱家 -> 配置 -> 选项
"""
import logging
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN

# 获取日志记录器
_LOGGER = logging.getLogger(__name__)

# 默认配置值
DEFAULT_UPDATE_INTERVAL = 10  # 默认更新间隔（秒）
MIN_UPDATE_INTERVAL = 10      # 最小更新间隔（秒），防止过于频繁的请求
MAX_UPDATE_INTERVAL = 300     # 最大更新间隔（秒），5分钟


class HisenseOptionsFlowHandler(config_entries.OptionsFlow):
    """
    海信爱家选项流程处理器

    处理用户在配置完成后修改选项的请求。
    继承自Home Assistant的OptionsFlow基类。
    """

    def __init__(self, config_entry):
        """初始化选项流程处理器"""
        super().__init__()

    async def async_step_init(self, user_input=None):
        """
        初始化选项流程

        显示选项配置表单，允许用户修改更新间隔等设置。

        参数:
            user_input: 用户输入的数据，首次调用时为None

        返回:
            配置表单或保存选项的结果
        """
        errors = {}

        if user_input is not None:
            # 验证输入值
            update_interval = user_input.get("update_interval", DEFAULT_UPDATE_INTERVAL)

            if update_interval < MIN_UPDATE_INTERVAL or update_interval > MAX_UPDATE_INTERVAL:
                errors["update_interval"] = "invalid_interval"
            else:
                # 保存选项
                return self.async_create_entry(title="", data=user_input)

        # 获取当前选项值（如果已设置）
        current_interval = self.config_entry.options.get(
            "update_interval", DEFAULT_UPDATE_INTERVAL
        )

        # 显示选项表单
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "update_interval",
                        default=current_interval,
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(min=MIN_UPDATE_INTERVAL, max=MAX_UPDATE_INTERVAL)
                    ),
                }
            ),
            errors=errors,
            description_placeholders={
                "min_interval": str(MIN_UPDATE_INTERVAL),
                "max_interval": str(MAX_UPDATE_INTERVAL),
                "default_interval": str(DEFAULT_UPDATE_INTERVAL),
            },
        )


@callback
def async_get_options_flow(
    config_entry: config_entries.ConfigEntry,
) -> HisenseOptionsFlowHandler:
    """
    获取选项流程处理器

    这是Home Assistant调用的回调函数，用于获取选项流程实例。
    当用户点击"配置"->"选项"时，Home Assistant会调用此函数。

    参数:
        config_entry: 配置条目

    返回:
        HisenseOptionsFlowHandler: 选项流程处理器实例
    """
    return HisenseOptionsFlowHandler(config_entry)
