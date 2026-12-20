"""测试辅助：构造合法的 trace payload。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any


def make_trace(
    *,
    trace_id: str | None = None,
    name: str = "support_agent.answer",
    status: str = "ok",
    ticket: str = "快递什么时候到？",
    include_spans: bool = True,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    trace_id = trace_id or uuid.uuid4().hex
    root_id = uuid.uuid4().hex
    retrieve_id = uuid.uuid4().hex
    llm_id = uuid.uuid4().hex
    spans: list[dict[str, Any]] = []
    if include_spans:
        spans = [
            {
                "id": root_id,
                "parent_id": None,
                "name": "support_agent.answer",
                "kind": "agent",
                "input": '{"ticket": "快递什么时候到？"}',
                "output": '{"category": "物流"}',
                "latency_ms": 240,
                "status": "ok",
                "started_at": now.isoformat(),
            },
            {
                "id": retrieve_id,
                "parent_id": root_id,
                "name": "retrieve.knowledge",
                "kind": "retriever",
                "input": '{"query": "快递"}',
                "output": '{"doc_ids": [1, 2]}',
                "latency_ms": 40,
                "status": "ok",
                "started_at": (now + timedelta(milliseconds=10)).isoformat(),
            },
            {
                "id": llm_id,
                "parent_id": root_id,
                "name": "llm.triage",
                "kind": "llm",
                "model": "mock-triage-v1",
                "input": '{"prompt_version": 3}',
                "output": '{"category": "物流"}',
                "prompt_tokens": 120,
                "completion_tokens": 32,
                "cost_usd": 0.00005,
                "latency_ms": 180,
                "status": "ok" if status == "ok" else "error",
                "error": None if status == "ok" else "upstream timeout",
                "started_at": (now + timedelta(milliseconds=50)).isoformat(),
            },
        ]
    return {
        "id": trace_id,
        "name": name,
        "status": status,
        "input": f'{{"ticket": "{ticket}"}}',
        "output": '{"category": "物流"}',
        "metadata": {"source": "test"},
        "tags": ["test"],
        "latency_ms": 240,
        "started_at": now.isoformat(),
        "ended_at": (now + timedelta(milliseconds=240)).isoformat(),
        "spans": spans,
    }