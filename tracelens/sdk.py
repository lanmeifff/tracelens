"""TraceLens Python SDK。

设计要点：
- span 树通过 contextvar 关联，`with tracer.trace(...)` / `with trace.span(...)` 自动成对。
- 后台线程按 batch/interval 批量上报，队列满时降级丢弃并计数，绝不阻塞业务。
- `flush()` / `shutdown()` / atexit 三重保障退出不丢数据。
- 上报前自动脱敏敏感字段（api_key / authorization / token / password / secret）并截断到 8KB。
"""

from __future__ import annotations

import atexit
import contextvars
import json
import os
import queue
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from tracelens.client import CollectorClient
from tracelens.redact import json_safe, redact, sanitize_payload, truncate_text

_current_trace: contextvars.ContextVar[Trace | None] = contextvars.ContextVar(
    "tracelens_current_trace", default=None
)
_current_span: contextvars.ContextVar[Span | None] = contextvars.ContextVar(
    "tracelens_current_span", default=None
)

DEFAULT_ENDPOINT = "http://127.0.0.1:8000"
DEFAULT_API_KEY = "tl_demo_key"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _json_value(value: Any) -> Any:
    """attributes/metadata 需要可 JSON 序列化，同时限制体积。"""
    if not value:
        return {}
    safe = json_safe(redact(value))
    try:
        return json.loads(truncate_text(json.dumps(safe, ensure_ascii=False)))
    except (TypeError, ValueError):
        return {"_truncated": True}


class Span:
    """一次可观测操作，例如 retrieve / llm / tool 调用。"""

    def __init__(
        self,
        name: str,
        *,
        trace_id: str,
        parent_id: str | None = None,
        kind: str = "span",
        model: str | None = None,
        input: Any = None,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        self.id = uuid.uuid4().hex
        self.trace_id = trace_id
        self.parent_id = parent_id
        self.name = name
        self.kind = kind
        self.model = model
        self.input = sanitize_payload(input) if input is not None else ""
        self.output = ""
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.cost_usd = 0.0
        self.latency_ms: int | None = None
        self.status = "ok"
        self.error: str | None = None
        self.attributes = attributes or {}
        self.started_at = _utcnow()
        self.ended_at: datetime | None = None
        self._started_perf = time.perf_counter()

    def set_input(self, value: Any) -> None:
        self.input = sanitize_payload(value)

    def set_output(self, value: Any) -> None:
        self.output = sanitize_payload(value)

    def set_usage(
        self,
        *,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        self.prompt_tokens = int(prompt_tokens)
        self.completion_tokens = int(completion_tokens)
        self.cost_usd = float(cost_usd)

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value

    def record_error(self, error: BaseException | str) -> None:
        self.status = "error"
        self.error = str(error)[:2000]

    def finish(self, status: str | None = None) -> None:
        if status is not None:
            self.status = status
        self.ended_at = _utcnow()
        elapsed = (time.perf_counter() - self._started_perf) * 1000
        self.latency_ms = max(0, int(round(elapsed)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "parent_id": self.parent_id,
            "name": self.name,
            "kind": self.kind,
            "model": self.model,
            "input": self.input,
            "output": self.output,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "cost_usd": round(self.cost_usd, 8),
            "latency_ms": self.latency_ms or 0,
            "status": self.status,
            "error": self.error,
            "attributes": _json_value(self.attributes),
            "started_at": _iso(self.started_at),
        }


class Trace:
    """一条完整调用链，包含若干 span。"""

    def __init__(
        self,
        tracer: Tracer,
        name: str,
        *,
        input: Any = None,
        attributes: dict[str, Any] | None = None,
        tags: list[str] | None = None,
    ) -> None:
        self.id = uuid.uuid4().hex
        self.name = name
        self.status = "ok"
        self.error: str | None = None
        self.input = sanitize_payload(input) if input is not None else ""
        self.output = ""
        self.metadata = attributes or {}
        self.tags = list(tags or [])
        self.spans: list[Span] = []
        self.started_at = _utcnow()
        self.ended_at: datetime | None = None
        self.latency_ms: int | None = None
        self._started_perf = time.perf_counter()
        self._finished = False
        self._tracer = tracer

    # --- 数据写入 ---------------------------------------------------------
    def set_input(self, value: Any) -> None:
        self.input = sanitize_payload(value)

    def set_output(self, value: Any) -> None:
        self.output = sanitize_payload(value)

    def set_metadata(self, key: str, value: Any) -> None:
        self.metadata[key] = value

    def add_tag(self, tag: str) -> None:
        if tag not in self.tags:
            self.tags.append(tag)

    # --- span -------------------------------------------------------------
    def span(
        self,
        name: str,
        *,
        kind: str = "span",
        model: str | None = None,
        input: Any = None,
        attributes: dict[str, Any] | None = None,
    ) -> _SpanContext:
        return _SpanContext(
            self,
            name,
            kind=kind,
            model=model,
            input=input,
            attributes=attributes,
        )

    def add_span(self, span: Span) -> None:
        self.spans.append(span)

    # --- 结束 -------------------------------------------------------------
    def finish(self, status: str | None = None, error: str | None = None) -> None:
        if self._finished:
            return
        self._finished = True
        if status is not None:
            self.status = status
        if error is not None:
            self.error = error[:2000]
            if self.status == "ok":
                self.status = "error"
        self.ended_at = _utcnow()
        self.latency_ms = max(0, int(round((time.perf_counter() - self._started_perf) * 1000)))
        self._tracer._enqueue(self.to_dict())

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "status": self.status,
            "error": self.error,
            "input": self.input,
            "output": self.output,
            "metadata": _json_value(self.metadata),
            "tags": self.tags,
            "latency_ms": self.latency_ms or 0,
            "started_at": _iso(self.started_at),
            "ended_at": _iso(self.ended_at),
            "spans": [span.to_dict() for span in self.spans],
        }


class _SpanContext:
    def __init__(
        self,
        trace: Trace,
        name: str,
        *,
        kind: str,
        model: str | None,
        input: Any,
        attributes: dict[str, Any] | None,
    ) -> None:
        self.trace = trace
        self.span = Span(
            name,
            trace_id=trace.id,
            kind=kind,
            model=model,
            input=input,
            attributes=attributes,
        )
        self._token: contextvars.Token[Span | None] | None = None

    def __enter__(self) -> Span:
        parent = _current_span.get()
        if parent is not None and parent.trace_id == self.span.trace_id:
            self.span.parent_id = parent.id
        self._token = _current_span.set(self.span)
        return self.span

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: Any
    ) -> None:
        if self._token is not None:
            _current_span.reset(self._token)
        if exc is not None:
            self.span.record_error(f"{type(exc).__name__}: {exc}")
        self.span.finish()
        self.trace.add_span(self.span)


class _TraceContext:
    def __init__(self, tracer: Tracer, trace: Trace) -> None:
        self.tracer = tracer
        self.trace = trace
        self._token: contextvars.Token[Trace | None] | None = None
        self._span_token: contextvars.Token[Span | None] | None = None

    def __enter__(self) -> Trace:
        self._token = _current_trace.set(self.trace)
        self._span_token = _current_span.set(None)
        return self.trace

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: Any
    ) -> None:
        if self._span_token is not None:
            _current_span.reset(self._span_token)
        if self._token is not None:
            _current_trace.reset(self._token)
        if exc is not None:
            self.trace.finish(status="error", error=f"{type(exc).__name__}: {exc}")
        else:
            self.trace.finish()


class Tracer:
    """线程安全的 Tracer：批量、异步、可降级地上报 trace。"""

    def __init__(
        self,
        endpoint: str | None = None,
        api_key: str | None = None,
        project: str | None = None,
        *,
        batch_size: int = 20,
        flush_interval: float = 2.0,
        max_queue_size: int = 2048,
        dry_run: bool = False,
        client: CollectorClient | None = None,
        start_worker: bool = True,
    ) -> None:
        self.endpoint = (endpoint or os.getenv("TRACELENS_ENDPOINT") or DEFAULT_ENDPOINT).rstrip(
            "/"
        )
        self.api_key = api_key or os.getenv("TRACELENS_API_KEY") or DEFAULT_API_KEY
        self.project = project or os.getenv("TRACELENS_PROJECT") or "demo"
        self.batch_size = max(1, batch_size)
        self.flush_interval = max(0.05, flush_interval)
        self.dry_run = dry_run
        self._client = client or CollectorClient(self.endpoint, self.api_key, dry_run=dry_run)
        self._owns_client = client is None
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=max_queue_size)
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._sent = 0
        self._failed = 0
        self._dropped = 0
        self._inflight = 0
        self._closed = False
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        if start_worker:
            self._worker = threading.Thread(
                target=self._run, name="tracelens-exporter", daemon=True
            )
            self._worker.start()
        atexit.register(self.shutdown)

    # --- 对外 API ---------------------------------------------------------
    def trace(
        self,
        name: str,
        *,
        input: Any = None,
        attributes: dict[str, Any] | None = None,
        tags: list[str] | None = None,
    ) -> _TraceContext:
        trace = Trace(self, name, input=input, attributes=attributes, tags=tags)
        return _TraceContext(self, trace)

    def flush(self, timeout: float = 5.0) -> dict[str, int]:
        """同步发送队列中所有待上报数据，并等待在途请求结束。"""
        deadline = time.monotonic() + max(0.1, timeout)
        while True:
            batch = self._collect_batch()
            if not batch:
                break
            self._send(batch)
            if time.monotonic() > deadline:
                break
        with self._cond:
            while self._inflight > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(remaining)
        return self.stats()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "sent": self._sent,
                "failed": self._failed,
                "dropped": self._dropped,
                "queued": self._queue.qsize(),
            }

    def shutdown(self, timeout: float = 5.0) -> None:
        """停止后台线程并尽力发送剩余数据；幂等。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stop.set()
        worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=timeout)
        self.flush(timeout=timeout)
        if self._owns_client:
            try:
                self._client.close()
            except Exception:  # pragma: no cover - 关闭失败无需影响业务
                pass

    # --- 内部 -------------------------------------------------------------
    def _enqueue(self, payload: dict[str, Any]) -> bool:
        with self._lock:
            if self._closed:
                self._dropped += 1
                return False
        try:
            self._queue.put_nowait(payload)
            return True
        except queue.Full:
            with self._lock:
                self._dropped += 1
            return False

    def _collect_batch(self) -> list[dict[str, Any]]:
        try:
            first = self._queue.get(timeout=0.05)
        except queue.Empty:
            return []
        batch = [first]
        while len(batch) < self.batch_size:
            try:
                batch.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return batch

    def _run(self) -> None:
        while True:
            stopping = self._stop.is_set()
            try:
                first = self._queue.get(timeout=0.05 if stopping else self.flush_interval)
            except queue.Empty:
                if stopping:
                    return
                continue
            batch = [first]
            while len(batch) < self.batch_size:
                try:
                    batch.append(self._queue.get_nowait())
                except queue.Empty:
                    break
            self._send(batch)
            if stopping and self._queue.empty():
                return

    def _send(self, batch: list[dict[str, Any]]) -> bool:
        with self._cond:
            self._inflight += 1
        try:
            ok = self._client.post_traces(batch)
        except Exception:  # pragma: no cover - 客户端异常一律降级
            ok = False
        with self._cond:
            if ok:
                self._sent += len(batch)
            else:
                self._failed += len(batch)
            self._inflight -= 1
            self._cond.notify_all()
        return ok


_default_tracer: Tracer | None = None
_default_lock = threading.Lock()


def get_tracer() -> Tracer:
    """获取进程级默认 Tracer（首次调用时按环境变量创建）。"""
    global _default_tracer
    if _default_tracer is None:
        with _default_lock:
            if _default_tracer is None:
                _default_tracer = Tracer()
    return _default_tracer


def configure(**kwargs: Any) -> Tracer:
    """替换默认 Tracer；旧 Tracer 会被关闭。"""
    global _default_tracer
    with _default_lock:
        old = _default_tracer
        _default_tracer = Tracer(**kwargs)
    if old is not None:
        old.shutdown()
    return _default_tracer


def trace(name: str, **kwargs: Any) -> _TraceContext:
    return get_tracer().trace(name, **kwargs)


def current_span() -> Span | None:
    return _current_span.get()


def current_trace() -> Trace | None:
    return _current_trace.get()


def flush(timeout: float = 5.0) -> dict[str, int]:
    return get_tracer().flush(timeout=timeout)
