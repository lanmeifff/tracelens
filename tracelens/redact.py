"""脱敏与截断工具：SDK 上报前统一处理输入/输出，避免密钥与超长内容进入平台。"""

from __future__ import annotations

import json
import re
from typing import Any

MAX_PAYLOAD_BYTES = 8 * 1024
REDACTED = "***"
TRUNCATION_SUFFIX = "...[truncated]"

_SENSITIVE_KEY = re.compile(
    r"(api[_-]?key|authorization|token|password|secret|access[_-]?key|credential|private[_-]?key)",
    re.IGNORECASE,
)


def is_sensitive_key(key: str) -> bool:
    """判断字段名是否属于需要脱敏的敏感 key。"""
    return bool(_SENSITIVE_KEY.search(str(key)))


def redact(value: Any) -> Any:
    """递归替换敏感字段的值；不修改原对象。"""
    if isinstance(value, dict):
        return {
            str(key): (REDACTED if is_sensitive_key(str(key)) else redact(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


def truncate_text(text: str, max_bytes: int = MAX_PAYLOAD_BYTES) -> str:
    """按 UTF-8 字节数截断文本，保证不会截断出半个汉字。"""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="ignore") + TRUNCATION_SUFFIX


def sanitize_payload(value: Any, max_bytes: int = MAX_PAYLOAD_BYTES) -> str:
    """脱敏 + 序列化 + 截断，返回可直接入库/上报的字符串。"""
    safe = redact(value)
    if isinstance(safe, str):
        text = safe
    else:
        text = json.dumps(safe, ensure_ascii=False, default=str)
    return truncate_text(text, max_bytes)


def json_safe(value: Any) -> Any:
    """尽力把任意值转换为可 JSON 序列化的对象（用于 attributes/metadata）。"""
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return {}
