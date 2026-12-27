"""
海信爱家集成的常量定义模块

此模块定义了集成中使用的所有常量，包括域标识、配置键名等。
这些常量在整个集成中被广泛使用，确保一致性和可维护性。
"""

# 集成的域标识符，用于唯一标识此集成
DOMAIN = "ha_hisense"

# 配置项键名 - 用户登录信息
CONF_USERNAME = "username"  # 用户名配置键，存储用户的海信爱家账号
CONF_PASSWORD = "password"  # 密码配置键，存储用户的登录密码

# 新风系统风速档位定义
# speed_id 为集成内部使用的档位 ID；api_value 为海信 API 的 windSpeed 值。
# percentage 为 Home Assistant 风扇百分比，自动档不属于百分比档位（HA 中 0 表示关闭）。
FRESH_AIR_FAN_SPEEDS = {
    0: {"key": "auto", "name": "自动", "percentage": None, "api_value": "0"},
    1: {"key": "breeze", "name": "微风", "percentage": 16, "api_value": "6"},
    2: {"key": "ultra_low", "name": "超低", "percentage": 33, "api_value": "5"},
    3: {"key": "low", "name": "低风", "percentage": 50, "api_value": "3"},
    4: {"key": "medium", "name": "中风", "percentage": 66, "api_value": "2"},
    5: {"key": "high", "name": "高风", "percentage": 83, "api_value": "1"},
    6: {"key": "ultra_high", "name": "超高", "percentage": 100, "api_value": "4"},
}

FRESH_AIR_FAN_SPEED_LOOKUP = {
    speed_id: info["key"] for speed_id, info in FRESH_AIR_FAN_SPEEDS.items()
}
FRESH_AIR_FAN_SPEED_BY_KEY = {
    info["key"]: speed_id for speed_id, info in FRESH_AIR_FAN_SPEEDS.items()
}
FRESH_AIR_FAN_SPEED_API_VALUES = {
    speed_id: info["api_value"] for speed_id, info in FRESH_AIR_FAN_SPEEDS.items()
}
FRESH_AIR_FAN_SPEED_BY_API_VALUE = {
    info["api_value"]: speed_id for speed_id, info in FRESH_AIR_FAN_SPEEDS.items()
}

# 手动百分比档位，按从低到高排序
FRESH_AIR_FAN_MANUAL_SPEEDS = [
    (speed_id, info)
    for speed_id, info in FRESH_AIR_FAN_SPEEDS.items()
    if info["percentage"] is not None
]

# 下拉选择实体的显示选项：自动、微风（16%）……超高（100%）
FRESH_AIR_FAN_SPEED_OPTIONS = [
    f"{info['name']}（{info['percentage']}%）"
    if info["percentage"] is not None
    else info["name"]
    for info in FRESH_AIR_FAN_SPEEDS.values()
]
FRESH_AIR_FAN_SPEED_OPTION_BY_ID = {
    speed_id: (
        f"{info['name']}（{info['percentage']}%）"
        if info["percentage"] is not None
        else info["name"]
    )
    for speed_id, info in FRESH_AIR_FAN_SPEEDS.items()
}
FRESH_AIR_FAN_SPEED_ID_BY_OPTION = {
    option: speed_id for speed_id, option in FRESH_AIR_FAN_SPEED_OPTION_BY_ID.items()
}
