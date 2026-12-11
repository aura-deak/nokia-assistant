"""隐私密码（测试功能）：四位数字口令包裹随机密钥，密钥再加密 AI 记录。

只用标准库：PBKDF2-HMAC-SHA256 派生加密/校验子密钥；sha256(key, nonce,
counter) 拼接成流，与明文异或；HMAC-SHA256 认证。密文串统一以 passwd_
开头，读写路径据此判断加密态；HMAC 不符即视为密码错误。

解锁后的密钥缓存在内存里，20 分钟无访问自动驱逐（进程重启也随之失效）。
"""

import hashlib
import hmac
import re
import secrets
import time

PREFIX = "passwd_"
ROUNDS = 200_000
SALT_LEN = 16
NONCE_LEN = 16
TAG_LEN = 16
EVICTION = 1200          # 秒；20 分钟无活动驱逐解锁密钥

PASSWD_RE = re.compile(r"^\d{4}$")

_KEYS = {}               # uid -> (key_bytes, last_active_ts)


def valid_passwd(pw):
    return bool(PASSWD_RE.match(pw or ""))


def new_key():
    return secrets.token_bytes(32)


def _pbkdf2(pw, salt):
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, ROUNDS, dklen=64)
    return dk[:32], dk[32:]


def _subkeys(key):
    enc = hashlib.sha256(key + b"enc").digest()
    mac = hashlib.sha256(key + b"mac").digest()
    return enc, mac


def _stream(key, nonce, n):
    out = bytearray()
    counter = 0
    while len(out) < n:
        out.extend(hashlib.sha256(key + nonce + counter.to_bytes(8, "big")).digest())
        counter += 1
    return bytes(out[:n])


def _xor(data, stream):
    return bytes(a ^ b for a, b in zip(data, stream))


def _pack(raw):
    return PREFIX + raw.hex()


def _unpack(token):
    if not is_encrypted(token):
        return None
    try:
        return bytes.fromhex(token[len(PREFIX):])
    except ValueError:
        return None


def is_encrypted(value):
    return isinstance(value, str) and value.startswith(PREFIX)


def wrap_key(key, passwd):
    """用四位密码包裹随机密钥，返回可存库的 passwd_ 串。"""
    salt = secrets.token_bytes(SALT_LEN)
    ke, km = _pbkdf2(passwd, salt)
    nonce = secrets.token_bytes(NONCE_LEN)
    ct = _xor(key, _stream(ke, nonce, len(key)))
    tag = hmac.new(km, salt + nonce + ct, hashlib.sha256).digest()[:TAG_LEN]
    return _pack(salt + nonce + ct + tag)


def unwrap_key(token, passwd):
    """验证密码并取回密钥；密码错误（HMAC 不符）返回 None。"""
    raw = _unpack(token)
    if raw is None or len(raw) < SALT_LEN + NONCE_LEN + TAG_LEN + 1:
        return None
    salt = raw[:SALT_LEN]
    nonce = raw[SALT_LEN:SALT_LEN + NONCE_LEN]
    ct = raw[SALT_LEN + NONCE_LEN:-TAG_LEN]
    tag = raw[-TAG_LEN:]
    ke, km = _pbkdf2(passwd, salt)
    want = hmac.new(km, salt + nonce + ct, hashlib.sha256).digest()[:TAG_LEN]
    if not hmac.compare_digest(tag, want):
        return None
    return _xor(ct, _stream(ke, nonce, len(ct)))


def encrypt_text(key, plain):
    """加密一段文本，返回 passwd_ 开头的串。"""
    enc, mac = _subkeys(key)
    data = (plain or "").encode("utf-8")
    nonce = secrets.token_bytes(NONCE_LEN)
    ct = _xor(data, _stream(enc, nonce, len(data)))
    tag = hmac.new(mac, nonce + ct, hashlib.sha256).digest()[:TAG_LEN]
    return _pack(nonce + ct + tag)


def decrypt_text(key, token):
    """解密一条记录；非密文原样返回，校验失败返回 None。"""
    if not is_encrypted(token):
        return token
    raw = _unpack(token)
    if raw is None or len(raw) < NONCE_LEN + TAG_LEN:
        return None
    enc, mac = _subkeys(key)
    nonce = raw[:NONCE_LEN]
    ct = raw[NONCE_LEN:-TAG_LEN]
    tag = raw[-TAG_LEN:]
    want = hmac.new(mac, nonce + ct, hashlib.sha256).digest()[:TAG_LEN]
    if not hmac.compare_digest(tag, want):
        return None
    return _xor(ct, _stream(enc, nonce, len(ct))).decode("utf-8", "replace")


def remember_key(uid, key):
    _KEYS[uid] = (key, time.time())


def forget_key(uid):
    _KEYS.pop(uid, None)


def cached_key(uid):
    """取解锁中的密钥；命中即刷新活跃时间，超时则驱逐。"""
    item = _KEYS.get(uid)
    if item is None:
        return None
    key, ts = item
    now = time.time()
    if now - ts > EVICTION:
        _KEYS.pop(uid, None)
        return None
    _KEYS[uid] = (key, now)
    return key


def is_locked(passwd_a, uid):
    """已设密码且缓存里没有密钥（或已超时）即为锁定。"""
    if not passwd_a:
        return False
    return cached_key(uid) is None
