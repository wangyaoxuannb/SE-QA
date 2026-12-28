# ── 文件说明 ────────────────────────────────────────────────
# 所在层：公共基础（配置、异常、日志、安全、依赖容器）
# 干什么：安全能力：密码哈希、JWT 签发校验、角色判定辅助。
# ────────────────────────────────────────────────────────────
"""【core】安全能力：密码哈希、JWT 签发校验、角色判定辅助。

真实生产应接入学校统一认证（OAuth2/CAS），本原型用本地账号 + JWT 替代，
在 README 的「原型 vs 生产」表中已注明。

密码哈希的两条路径：
- 装了 bcrypt 就用 bcrypt（推荐，成本因子 12）；
- 没装则退回标准库 hashlib.pbkdf2_hmac（10 万轮），保证零依赖也能注册登录。
两条路径用前缀区分（$2b$ / pbkdf2_sha256$），历史哈希永远可校验。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.config import AuthSection
from app.core.exceptions import UnauthorizedError

try:  # pragma: no cover - 取决于是否安装 bcrypt
    import bcrypt
except ImportError:  # pragma: no cover
    bcrypt = None  # type: ignore[assignment]

try:  # pragma: no cover
    import jwt  # PyJWT
except ImportError:  # pragma: no cover
    jwt = None  # type: ignore[assignment]

_PBKDF2_PREFIX = "pbkdf2_sha256$"
_PBKDF2_ROUNDS = 100_000


def hash_password(plain: str) -> str:
    """bcrypt 哈希明文密码。"""
    if not plain:
        # 空密码在 schema 层已被拦一次，这里兜底防止直接调用本函数
        raise UnauthorizedError("密码不能为空")
    if bcrypt is not None:
        return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")
    # 兜底：PBKDF2 + 随机盐，格式 pbkdf2_sha256$<rounds>$<salt_b64>$<hash_b64>
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", plain.encode("utf-8"), salt, _PBKDF2_ROUNDS)
    return (
        f"{_PBKDF2_PREFIX}{_PBKDF2_ROUNDS}$"
        f"{base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"
    )


def verify_password(plain: str, hashed: str) -> bool:
    """校验明文与哈希是否匹配。"""
    if not plain or not hashed:
        return False
    try:
        if hashed.startswith(_PBKDF2_PREFIX):
            _, rounds, salt_b64, digest_b64 = hashed.split("$", 3)
            salt = base64.b64decode(salt_b64)
            expected = base64.b64decode(digest_b64)
            actual = hashlib.pbkdf2_hmac("sha256", plain.encode("utf-8"), salt, int(rounds))
            # 用 compare_digest 做常量时间比较，避免时序侧信道
            return hmac.compare_digest(actual, expected)
        if bcrypt is not None:
            return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        # 哈希串被截断 / 格式不认识：一律视为校验失败，不抛异常给调用方
        return False
    return False


def create_access_token(subject: str, role: str, config: AuthSection) -> str:
    """签发访问令牌，payload 含 sub / role / exp。"""
    secret = _secret_key(config)
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(subject),
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=int(config.access_token_expire_minutes))).timestamp()),
    }
    if jwt is None:  # pragma: no cover
        # 无 PyJWT 时退化为「base64(payload) + HMAC 签名」的自签令牌，
        # 只为让「没装依赖也能演示鉴权」这条路通，生产必须装 PyJWT
        body = base64.urlsafe_b64encode(_json_bytes(payload)).decode().rstrip("=")
        signature = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()[:32]
        return f"demo.{body}.{signature}"
    return jwt.encode(payload, secret, algorithm=config.algorithm)


def decode_access_token(token: str, config: AuthSection) -> dict[str, Any]:
    """解析并校验令牌，失败抛 UnauthorizedError。"""
    if not token:
        raise UnauthorizedError("缺少访问令牌")
    secret = _secret_key(config)
    if jwt is None:  # pragma: no cover
        parts = token.split(".")
        if len(parts) != 3 or parts[0] != "demo":
            raise UnauthorizedError("令牌格式不正确")
        body = parts[1]
        expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(expected, parts[2]):
            raise UnauthorizedError("令牌签名校验失败")
        payload = _json_loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    else:
        try:
            payload = jwt.decode(token, secret, algorithms=[config.algorithm])
        except Exception as exc:  # PyJWT 的异常类型较多，统一转 401
            raise UnauthorizedError("令牌无效或已过期") from exc

    # exp 手工再判一次：兜底实现里没有库帮忙校验过期
    exp = payload.get("exp")
    if exp is not None and int(exp) < int(datetime.now(timezone.utc).timestamp()):
        raise UnauthorizedError("令牌已过期")
    if not payload.get("sub"):
        raise UnauthorizedError("令牌缺少用户标识")
    return payload


def role_allows(role: str, required: list[str]) -> bool:
    """判断当前角色是否满足接口要求的角色集合。"""
    if not required:
        # 未声明角色要求 = 登录即可访问
        return True
    # 管理员默认放行所有接口，避免每个接口都写一遍「或管理员」
    normalized = {str(item) for item in required}
    return role in normalized or role == "管理员"


def mask_user_id(user_id: str) -> str:
    """对外展示时脱敏用户标识。"""
    text = str(user_id or "")
    if len(text) <= 4:
        return text
    # 学号类标识保留前 4 后 2，中间打码
    return f"{text[:4]}{'*' * max(0, len(text) - 6)}{text[-2:]}"


def _secret_key(config: AuthSection) -> str:
    """从环境变量取签名密钥；缺失时给出明确报错而不是用默认弱密钥。"""
    value = os.environ.get(config.secret_key_env)
    if not value:
        # dev 环境允许退化，但必须显式开启（SEQA_ALLOW_INSECURE_KEY=1），
        # 避免顺手把「无密钥」带到答辩以外的环境
        if os.environ.get("SEQA_ALLOW_INSECURE_KEY") == "1":
            return "seqa-dev-insecure-key"
        raise UnauthorizedError(
            f"未配置签名密钥，请设置环境变量 {config.secret_key_env}"
            "（或 SEQA_ALLOW_INSECURE_KEY=1 本地演示）"
        )
    return value


def _json_bytes(payload: dict[str, Any]) -> bytes:
    """紧凑 JSON 序列化（自签令牌用）。"""
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _json_loads(raw: bytes) -> dict[str, Any]:
    """反序列化自签令牌 payload。"""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise UnauthorizedError("令牌内容无法解析") from exc
    if not isinstance(data, dict):
        raise UnauthorizedError("令牌内容格式不正确")
    return data
