"""SDK 单元测试：span 树、异常、批量上报、flush、降级、脱敏、线程安全。"""

from __future__ import annotations

import json
import threading
from typing import Any

import pytest

from tracelens import Tracer
from tracelens.redact import MAX_PAYLOAD_BYTES, REDACTED, TRUNCATION_SUFFIX


class FakeClient:
    def __init__(self) -> None:
        self.batches: list[list[dict[str, Any]]] = []
        self.closed = False

    def post_traces(self, traces: list[dict[str, Any]]) -> bool:
        self.batches.append(list(traces))
        return True

    def close(self) -> None:
        self.closed = True


def make_tracer(**kwargs: Any) -> tuple[Tracer, FakeClient]:
    client = FakeClient()
    tracer = Tracer(
        endpoint="http://collector.test",
        api_key="tl_test",
        client=client,
        flush_interval=0.05,
        **kwargs,
    )
    return tracer, client


def sent_traces(client: FakeClient) -> list[dict[str, Any]]:
    return [trace for batch in client.batches for trace in batch]


def test_trace_span_tree_and_parent_child() -> None:
    tracer, client = make_tracer()
    try:
        with tracer.trace("root", input={"q": "hi"}) as trace:
            with trace.span("retrieve", kind="retriever") as span:
                span.set_output({"doc_ids": [1, 2]})
            with trace.span("llm", kind="llm", model="m") as llm:
                llm.set_usage(prompt_tokens=10, completion_tokens=5, cost_usd=0.001)
                with trace.span("tool", kind="tool") as nested:
                    nested.set_output("done")
        tracer.flush()
        payload = sent_traces(client)[0]
        spans = {span["name"]: span for span in payload["spans"]}
        assert len(spans) == 3
        assert spans["retrieve"]["parent_id"] is None
        assert spans["llm"]["parent_id"] is None
        assert spans["tool"]["parent_id"] == spans["llm"]["id"]
        assert spans["llm"]["prompt_tokens"] == 10
        assert spans["llm"]["cost_usd"] == 0.001
        assert json.loads(payload["input"]) == {"q": "hi"}
    finally:
        tracer.shutdown()


def test_span_exception_is_recorded() -> None:
    tracer, client = make_tracer()
    try:
        with tracer.trace("root") as trace:
            with pytest.raises(ValueError):
                with trace.span("boom"):
                    raise ValueError("bad thing")
            assert trace.status == "ok"
        tracer.flush()
        payload = sent_traces(client)[0]
        assert payload["status"] == "ok"
        span = payload["spans"][0]
        assert span["status"] == "error"
        assert "ValueError: bad thing" in span["error"]
    finally:
        tracer.shutdown()


def test_trace_exception_marks_trace_error() -> None:
    tracer, client = make_tracer()
    try:
        with pytest.raises(RuntimeError):
            with tracer.trace("root"):
                raise RuntimeError("agent crashed")
        tracer.flush()
        payload = sent_traces(client)[0]
        assert payload["status"] == "error"
        assert "RuntimeError" in payload["error"]
    finally:
        tracer.shutdown()


def test_flush_sends_all_queued_traces() -> None:
    tracer, client = make_tracer()
    try:
        for index in range(3):
            with tracer.trace(f"t{index}") as trace:
                with trace.span("s") as span:
                    span.set_output(index)
        stats = tracer.flush()
        assert stats["sent"] == 3
        assert len(sent_traces(client)) == 3
    finally:
        tracer.shutdown()


def test_batches_respect_batch_size() -> None:
    tracer, client = make_tracer(batch_size=2, start_worker=False)
    try:
        for index in range(5):
            with tracer.trace(f"t{index}"):
                pass
        tracer.flush()
        assert [len(batch) for batch in client.batches] == [2, 2, 1]
    finally:
        tracer.shutdown()


def test_queue_full_degrades_and_counts_dropped() -> None:
    tracer, _client = make_tracer(start_worker=False, max_queue_size=1)
    try:
        for index in range(3):
            with tracer.trace(f"t{index}"):
                pass
        stats = tracer.stats()
        assert stats["dropped"] == 2
        assert stats["queued"] == 1
    finally:
        tracer.shutdown()


def test_redaction_and_truncation_on_report() -> None:
    tracer, client = make_tracer()
    try:
        with tracer.trace(
            "root",
            input={"api_key": "sk-secret", "ticket": "退款", "blob": "x" * 20_000},
        ) as trace:
            trace.add_tag("demo")
        tracer.flush()
        payload = sent_traces(client)[0]
        assert REDACTED in payload["input"]
        assert "sk-secret" not in payload["input"]
        assert payload["input"].endswith(TRUNCATION_SUFFIX)
        assert len(payload["input"].encode("utf-8")) <= MAX_PAYLOAD_BYTES + 32
        assert payload["tags"] == ["demo"]
    finally:
        tracer.shutdown()


def test_thread_safety_many_traces() -> None:
    tracer, client = make_tracer()
    try:
        def worker(worker_id: int) -> None:
            for index in range(3):
                with tracer.trace(f"w{worker_id}-{index}") as trace:
                    with trace.span("llm", kind="llm") as span:
                        span.set_usage(prompt_tokens=worker_id, completion_tokens=index)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        tracer.flush()
        assert len(sent_traces(client)) == 12
    finally:
        tracer.shutdown()


def test_manual_finish_is_idempotent() -> None:
    tracer, client = make_tracer()
    try:
        with tracer.trace("root") as trace:
            trace.finish(status="ok")
        tracer.flush()
        assert len(sent_traces(client)) == 1
    finally:
        tracer.shutdown()


def test_dry_run_does_not_require_server() -> None:
    tracer = Tracer(
        endpoint="http://127.0.0.1:9",
        api_key="tl_test",
        dry_run=True,
        flush_interval=0.05,
    )
    try:
        with tracer.trace("root"):
            pass
        stats = tracer.flush()
        assert stats["sent"] == 1
        assert stats["failed"] == 0
    finally:
        tracer.shutdown()