"""LLM Provider 抽象：MockProvider（离线确定性）与 OpenAI 兼容接口。"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from tracelens.demo.triage import extract_ticket, triage_json

SCHEMA_MARKERS = ('"category"', '"priority"', '"sentiment"', '"summary"')
BOUNDARY_MARKER = "边界规则"
MOCK_FREE_TEXT = "您好，已收到您的工单，我们会尽快核实处理并与您联系。"
MOCK_MODEL = "mock-triage-v1"

# 估算价格（USD / token），仅用于成本口径展示；MockProvider 亦按此计算。
PROMPT_PRICE = 0.15 / 1_000_000
COMPLETION_PRICE = 0.60 / 1_000_000


@dataclass(frozen=True)
class LLMResult:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    model: str = ""


class Provider(Protocol):
    name: str

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> LLMResult: ...


def estimate_tokens(text: str) -> int:
    """粗估 token 数（中文约 1.5 字/token），仅用于演示口径。"""
    return max(1, len(text) // 2)


class MockProvider:
    """离线模拟 provider：按 prompt 中是否出现 schema、边界规则改变输出行为。

    - 没有 schema（v1）→ 输出自由文本，json_valid / json_fields 失败；
    - 有 schema（v2）→ 输出结构化 JSON，但分类按 v2 关键词顺序；
    - 有边界规则（v3）→ 退款诉求优先，修正混合工单。
    """

    name = "mock"

    def __init__(self, delay_ms: int = 0, model: str = MOCK_MODEL) -> None:
        self.delay_ms = max(0, delay_ms)
        self.model = model
        self.calls = 0

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> LLMResult:
        prompt = "\n".join(str(message.get("content", "")) for message in messages)
        if self.delay_ms:
            time.sleep(self.delay_ms / 1000)
        self.calls += 1
        structured = all(marker in prompt for marker in SCHEMA_MARKERS)
        if structured:
            refund_first = BOUNDARY_MARKER in prompt
            text = triage_json(extract_ticket(prompt), refund_first=refund_first)
        else:
            text = MOCK_FREE_TEXT
        prompt_tokens = estimate_tokens(prompt)
        completion_tokens = estimate_tokens(text)
        cost = prompt_tokens * PROMPT_PRICE + completion_tokens * COMPLETION_PRICE
        return LLMResult(
            text=text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=round(cost, 8),
            model=self.model,
        )


class OpenAICompatProvider:
    """OpenAI / DeepSeek / Ollama 等 /chat/completions 兼容接口。"""

    name = "openai-compat"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.model = model or "gpt-4o-mini"
        self.timeout = timeout
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"), timeout=timeout, headers=headers, transport=transport
        )

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> LLMResult:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": kwargs.get("temperature", 0),
        }
        timeout = kwargs.get("timeout") or self.timeout
        response = self._client.post("/chat/completions", json=payload, timeout=timeout)
        response.raise_for_status()
        data = response.json()
        choices = data.get("choices") or []
        text = ""
        if choices:
            text = (choices[0].get("message") or {}).get("content") or ""
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        cost = prompt_tokens * PROMPT_PRICE + completion_tokens * COMPLETION_PRICE
        return LLMResult(
            text=text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=round(cost, 8),
            model=self.model,
        )

    def close(self) -> None:
        self._client.close()


def build_provider(name: str, settings: Any) -> Provider:
    """按名字构建 provider；mock 模式零配置。"""
    normalized = (name or "mock").strip().lower()
    if normalized in {"mock", "simulated", "demo"}:
        return MockProvider(delay_ms=getattr(settings, "mock_delay_ms", 0))
    if normalized in {"openai", "openai-compat", "deepseek", "ollama"}:
        api_key = getattr(settings, "openai_api_key", "")
        if not api_key:
            raise ValueError(
                "provider=openai-compat 需要配置 TRACELENS_OPENAI_API_KEY（本地 mock 无需配置）"
            )
        return OpenAICompatProvider(
            base_url=getattr(settings, "openai_base_url", "https://api.openai.com/v1"),
            api_key=api_key,
            model=getattr(settings, "model", "gpt-4o-mini"),
        )
    raise ValueError(f"未知 provider：{name}")


def provider_label(name: str) -> str:
    normalized = (name or "mock").strip().lower()
    return (
        f"{normalized} (simulated)" if normalized in {"mock", "simulated", "demo"} else normalized
    )


__all__ = [
    "LLMResult",
    "MockProvider",
    "OpenAICompatProvider",
    "Provider",
    "build_provider",
    "estimate_tokens",
    "provider_label",
]
