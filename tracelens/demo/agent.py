"""Demo agent 的离线模拟：为 seed 与 examples 提供结构一致的 trace payload。

这里的耗时/用量是「模拟值」，但输出由 MockProvider 同一套规则实时计算，
不是写死的 JSON；用于演示 Trace 瀑布流与调用链结构。
"""

from __future__ import annotations

import json
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from tracelens.demo.triage import SUMMARY_BY_CATEGORY, triage
from tracelens.server.eval.providers import COMPLETION_PRICE, PROMPT_PRICE, estimate_tokens

FREE_TEXT = "您好，已收到您的工单，我们会尽快核实处理并与您联系。"


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def build_trace_payload(
    index: int,
    ticket: str,
    *,
    prompt_version: int,
    started_at: datetime,
    fail: bool = False,
) -> dict[str, Any]:
    """构造一条含 agent / retrieve / llm 三个 span 的 trace。"""
    rng = random.Random(index * 7919)
    trace_id = uuid.uuid4().hex
    root_id = uuid.uuid4().hex
    retrieve_id = uuid.uuid4().hex
    llm_id = uuid.uuid4().hex

    retrieve_ms = rng.randint(28, 120)
    llm_ms = rng.randint(160, 620)
    overhead_ms = rng.randint(6, 20)
    total_ms = retrieve_ms + llm_ms + overhead_ms

    prompt = f"工单原文：\n{ticket}"
    if prompt_version == 1:
        output = FREE_TEXT
    else:
        output = _json(triage(ticket, refund_first=prompt_version >= 3))

    prompt_tokens = estimate_tokens(prompt) + 40
    completion_tokens = estimate_tokens(output)
    llm_cost = round(prompt_tokens * PROMPT_PRICE + completion_tokens * COMPLETION_PRICE, 8)

    retrieve_start = started_at + timedelta(milliseconds=overhead_ms)
    llm_start = retrieve_start + timedelta(milliseconds=retrieve_ms)
    ended_at = llm_start + timedelta(milliseconds=llm_ms)

    llm_span: dict[str, Any] = {
        "id": llm_id,
        "parent_id": root_id,
        "name": "llm.triage",
        "kind": "llm",
        "model": "mock-triage-v1",
        "input": _json({"prompt_version": prompt_version, "prompt_chars": len(prompt)}),
        "output": output,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cost_usd": llm_cost,
        "latency_ms": llm_ms,
        "status": "ok",
        "error": None,
        "attributes": {"provider": "mock", "simulated": True},
        "started_at": llm_start.isoformat(),
    }
    retrieve_span: dict[str, Any] = {
        "id": retrieve_id,
        "parent_id": root_id,
        "name": "retrieve.knowledge",
        "kind": "retriever",
        "model": None,
        "input": _json({"query": ticket[:40]}),
        "output": _json(
            {
                "doc_ids": [rng.randint(1, 60), rng.randint(61, 120)],
                "top_score": round(rng.uniform(0.62, 0.95), 3),
            }
        ),
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cost_usd": 0.0,
        "latency_ms": retrieve_ms,
        "status": "ok",
        "error": None,
        "attributes": {"top_k": 2},
        "started_at": retrieve_start.isoformat(),
    }
    if fail:
        llm_span.update(
            {
                "status": "error",
                "error": "MockProviderError: upstream timeout after 3 retries",
                "output": "",
                "latency_ms": llm_ms + 800,
            }
        )
        ended_at = llm_start + timedelta(milliseconds=llm_ms + 800)
        total_ms = retrieve_ms + llm_ms + 800 + overhead_ms

    root_span: dict[str, Any] = {
        "id": root_id,
        "parent_id": None,
        "name": "support_agent.answer",
        "kind": "agent",
        "model": None,
        "input": _json({"ticket": ticket}),
        "output": "" if fail else output,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cost_usd": 0.0,
        "latency_ms": total_ms,
        "status": "error" if fail else "ok",
        "error": "llm.triage failed" if fail else None,
        "attributes": {"prompt_version": prompt_version},
        "started_at": started_at.isoformat(),
    }

    return {
        "id": trace_id,
        "name": "support_agent.answer",
        "status": "error" if fail else "ok",
        "input": _json({"ticket": ticket}),
        "output": "" if fail else output,
        "metadata": {
            "prompt_version": prompt_version,
            "ticket_no": index + 1,
            "provider": "mock (simulated)",
        },
        "tags": ["support", "triage", f"prompt-v{prompt_version}"],
        "latency_ms": total_ms,
        "started_at": started_at.isoformat(),
        "ended_at": ended_at.isoformat(),
        "spans": [root_span, retrieve_span, llm_span],
    }


def build_demo_traces(now: datetime | None = None, count: int = 24) -> list[dict[str, Any]]:
    """生成一批演示 trace（不同 prompt 版本、不同状态、不同耗时）。"""
    from tracelens.demo.data import SUPPORT_TICKETS

    now = now or datetime.now(UTC)
    payloads: list[dict[str, Any]] = []
    version_cycle = (3, 3, 2, 3, 1, 3, 2, 3, 3, 1, 3, 2)
    for index in range(count):
        ticket = SUPPORT_TICKETS[index % len(SUPPORT_TICKETS)][0]
        version = version_cycle[index % len(version_cycle)]
        minutes_ago = (count - index) * 17
        started_at = now - timedelta(minutes=minutes_ago)
        fail = index in {5, 16}
        payloads.append(
            build_trace_payload(
                index,
                ticket,
                prompt_version=version,
                started_at=started_at,
                fail=fail,
            )
        )
    return payloads


__all__ = ["FREE_TEXT", "build_demo_traces", "build_trace_payload", "SUMMARY_BY_CATEGORY"]
