"""Provider 行为测试：mock 的输出机制必须真实影响评测结果。"""

from __future__ import annotations

import json

import pytest

from tracelens.demo.prompts import V1, V2, V3
from tracelens.server.config import Settings
from tracelens.server.eval.providers import (
    MockProvider,
    build_provider,
    provider_label,
)

TICKET = "快递显示已签收，但我没有收到包裹，申请退款。"


def messages_for(prompt: str) -> list[dict[str, str]]:
    return [{"role": "user", "content": prompt.replace("{{ticket}}", TICKET)}]


def test_mock_provider_v1_returns_free_text() -> None:
    result = MockProvider().complete(messages_for(V1))
    with pytest.raises(json.JSONDecodeError):
        json.loads(result.text)
    assert result.prompt_tokens > 0
    assert result.cost_usd > 0


def test_mock_provider_v2_structured_but_wrong_category() -> None:
    result = MockProvider().complete(messages_for(V2))
    payload = json.loads(result.text)
    assert set(payload) == {"category", "priority", "sentiment", "summary"}
    # v2 按「物流 > 质量 > 账号 > 退款」匹配，混合工单被判成物流
    assert payload["category"] == "物流"


def test_mock_provider_v3_prioritizes_refund() -> None:
    result = MockProvider().complete(messages_for(V3))
    payload = json.loads(result.text)
    assert payload["category"] == "退款"
    assert payload["priority"] == "P1"


def test_mock_provider_delay_is_respected() -> None:
    import time

    provider = MockProvider(delay_ms=30)
    started = time.perf_counter()
    provider.complete(messages_for(V3))
    assert (time.perf_counter() - started) >= 0.02


def test_build_provider_mock_and_labels() -> None:
    settings = Settings(provider="mock")
    provider = build_provider("mock", settings)
    assert isinstance(provider, MockProvider)
    assert provider_label("mock") == "mock (simulated)"


def test_build_provider_errors() -> None:
    with pytest.raises(ValueError):
        build_provider("nope", Settings())
    with pytest.raises(ValueError):
        build_provider("openai", Settings(openai_api_key=""))