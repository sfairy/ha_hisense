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

# 新版海信爱家接口使用的客户端常量
PORTAL_APP_KEY = "commonweb"
PORTAL_APP_SECRET = "MORZRbkuiWxjp+SM4vR_GxY4pZxLZ6rn"
PORTAL_AES_IV = PORTAL_APP_SECRET[:16].encode("ascii")

_AES_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)

_AES_RCON = (0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40)


def _aes_expand_key(key: bytes):
    nk = len(key) // 4
    nr = nk + 6
    words = [list(key[i:i + 4]) for i in range(0, len(key), 4)]
    rcon_index = 1
    for i in range(nk, 4 * (nr + 1)):
        temp = words[i - 1][:]
        if i % nk == 0:
            temp = temp[1:] + temp[:1]
            temp = [_AES_SBOX[b] for b in temp]
            temp[0] ^= _AES_RCON[rcon_index]
            rcon_index += 1
        elif nk > 6 and i % nk == 4:
            temp = [_AES_SBOX[b] for b in temp]
        words.append([words[i - nk][j] ^ temp[j] for j in range(4)])
    return words, nr


def _aes_encrypt_block(block: bytes, words, nr: int) -> bytes:
    state = list(block)

    def add_round_key(round_index):
        for column in range(4):
            word = words[round_index * 4 + column]
            base = column * 4
            for row in range(4):
                state[base + row] ^= word[row]

    def xtime(value):
        return ((value << 1) ^ 0x1B) & 0xFF if value & 0x80 else (value << 1)

    add_round_key(0)
    for round_index in range(1, nr + 1):
        for i in range(16):
            state[i] = _AES_SBOX[state[i]]

        shifted = [0] * 16
        for row in range(4):
            for column in range(4):
                shifted[column * 4 + row] = state[((column + row) % 4) * 4 + row]
        state = shifted

        if round_index != nr:
            for column in range(4):
                base = column * 4
                a0, a1, a2, a3 = state[base:base + 4]
                total = a0 ^ a1 ^ a2 ^ a3
                state[base] ^= total ^ xtime(a0 ^ a1)
                state[base + 1] ^= total ^ xtime(a1 ^ a2)
                state[base + 2] ^= total ^ xtime(a2 ^ a3)
                state[base + 3] ^= total ^ xtime(a3 ^ a0)

        add_round_key(round_index)

    return bytes(state)


def encrypt_portal_value(value: str) -> str:
    """使用 AES-256-CBC 加密账号/密码（新版海信爱家登录接口要求）。"""
    raw = str(value).encode("utf-8")
    padding = 16 - len(raw) % 16
    padded = raw + bytes([padding]) * padding
    words, nr = _aes_expand_key(PORTAL_APP_SECRET.encode("ascii"))
    previous = PORTAL_AES_IV
    encrypted = bytearray()
    for offset in range(0, len(padded), 16):
        block = bytes(a ^ b for a, b in zip(padded[offset:offset + 16], previous))
        previous = _aes_encrypt_block(block, words, nr)
        encrypted.extend(previous)
    return base64.b64encode(bytes(encrypted)).decode("ascii")


def get_portal_sign(body: str) -> str:
    """计算新版海信爱家接口的 X-Sign-For 签名。"""
    digest = hashlib.md5((body + PORTAL_APP_SECRET).encode("utf-8")).digest()
    return base64.b64encode(digest).decode("ascii")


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
