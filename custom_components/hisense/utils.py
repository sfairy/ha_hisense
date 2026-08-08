"""
海信爱家集成的工具函数模块

此模块提供与海信爱家API通信所需的辅助函数，包括：
- X-Sign-For签名计算（用于API请求认证）
- 消息ID生成（用于请求唯一标识）
- 时间戳获取（用于请求时效性验证）
- 随机字符串生成（用于某些加密场景）
"""

import hashlib      # MD5哈希算法
import base64       # Base64编码
import json         # JSON数据处理
import uuid         # UUID生成
import time         # 时间相关函数
import random       # 随机数生成


def getXsignFor(hashstr):
    """
    计算X-Sign-For签名

    海信爱家API使用此签名进行请求认证。将输入字符串与固定密钥拼接后，
    进行MD5哈希，再进行Base64编码。

    参数:
        hashstr: 待签名的原始字符串（通常是请求参数的拼接）

    返回:
        str: Base64编码的MD5签名值

    示例:
        >>> getXsignFor("param1=value1&param2=value2")
        'sBo3I6x4eO3MyPAWYnZsGA=='
    """
    # 海信爱家API的固定签名密钥
    hashstr += 'AOSj8JBr0IpUzv5w+hURR6W4oINsI4o5'
    # 计算MD5哈希
    tmp = hashlib.md5(hashstr.encode(encoding='UTF-8'))
    # Base64编码
    base64_encoded = base64.b64encode(tmp.digest())
    return base64_encoded.decode("utf-8")


def generate_message_id():
    """
    生成消息ID

    使用UUID1格式（基于时间戳和节点ID）生成唯一标识符，
    与海信爱家App抓包数据中的格式保持一致。

    返回:
        str: UUID字符串（格式：xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx）

    示例:
        >>> generate_message_id()
        '550e8400-e29b-41d4-a716-446655440000'
    """
    return str(uuid.uuid1())


def get_timestamp():
    """
    获取当前时间戳（毫秒级）

    返回自Unix纪元（1970年1月1日）以来的毫秒数，
    用于API请求的时间戳参数。

    返回:
        int: 毫秒级时间戳

    示例:
        >>> get_timestamp()
        1773557210123
    """
    return int(time.time() * 1000)


def getCharAndNumr(randomlength=16):
    """
    生成指定长度的随机字符串

    从字母和数字字符集中随机选择字符，生成指定长度的字符串。
    主要用于生成随机nonce等场景。

    参数:
        randomlength: 随机字符串长度，默认为16位

    返回:
        str: 随机字符串，包含小写字母和数字

    示例:
        >>> getCharAndNumr(8)
        'a3f9k2m7'
    """
    random_str = ''
    # 字符集：小写字母 + 数字
    base_str = 'abcdefghigklmnopqrstuvwxyz0123456789'
    length = len(base_str) - 1
    # 循环生成随机字符
    for i in range(randomlength):
        random_str += base_str[random.randint(0, length)]
    return random_str
