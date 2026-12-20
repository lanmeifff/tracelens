"""脱敏与截断单元测试。"""

from __future__ import annotations

import json

from tracelens.redact import (
    MAX_PAYLOAD_BYTES,
    REDACTED,
    TRUNCATION_SUFFIX,
    is_sensitive_key,
    json_safe,
    redact,
    sanitize_payload,
    truncate_text,
)


def test_sensitive_keys_are_masked() -> None:
    payload = {
        "api_key": "sk-real-secret",
        "Authorization": "Bearer abc",
        "access_token": "tok",
        "password": "p@ss",
        "client_secret": "shh",
        "nested": {"openai_api_key": "sk-xxx", "ticket": "退款"},
    }
    safe = redact(payload)
    for key in ("api_key", "Authorization", "access_token", "password", "client_secret"):
        assert safe[key] == REDACTED
    assert safe["nested"]["openai_api_key"] == REDACTED
    assert safe["nested"]["ticket"] == "退款"
    assert "sk-" not in json.dumps(safe)


def test_non_sensitive_values_untouched() -> None:
    payload = {"ticket": "物流太慢", "count": 2, "ok": True, "tags": ["a", "b"]}
    assert redact(payload) == payload


def test_is_sensitive_key() -> None:
    assert is_sensitive_key("X-API-Key")
    assert is_sensitive_key("my_token")
    assert not is_sensitive_key("ticket")


def test_sanitize_payload_redacts_and_serializes() -> None:
    text = sanitize_payload({"api_key": "sk-1", "ticket": "退款"})
    assert REDACTED in text
    assert "退款" in text
    assert isinstance(json.loads(text), dict)


def test_truncate_text_respects_8kb_and_utf8() -> None:
    long_text = "测试内容" * 5000
    truncated = truncate_text(long_text)
    assert truncated.endswith(TRUNCATION_SUFFIX)
    assert len(truncated.encode("utf-8")) <= MAX_PAYLOAD_BYTES + len(
        TRUNCATION_SUFFIX.encode("utf-8")
    )
    truncated.encode("utf-8").decode("utf-8")  # 不抛异常即未截断坏字符


def test_sanitize_payload_truncates_large_input() -> None:
    text = sanitize_payload({"text": "x" * 20_000})
    assert text.endswith(TRUNCATION_SUFFIX)
    assert len(text.encode("utf-8")) <= MAX_PAYLOAD_BYTES + len(
        TRUNCATION_SUFFIX.encode("utf-8")
    )


def test_json_safe_handles_odd_values() -> None:
    assert json_safe({"a": (1, 2)}) == {"a": [1, 2]}
    assert json_safe({1: "x"}) == {"1": "x"}