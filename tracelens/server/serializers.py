"""ORM → dict 序列化，API 与页面共用，避免响应结构不一致。"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from tracelens.server import models


def loads(text: str | None, default: Any = None) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return default


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def dt_iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _preview(text: str, limit: int = 160) -> str:
    payload = loads(text, None)
    if isinstance(payload, dict):
        for value in payload.values():
            if isinstance(value, str) and value.strip():
                text = value.strip()
                break
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "…"


def span_dict(span: models.Span) -> dict[str, Any]:
    return {
        "id": span.id,
        "parent_id": span.parent_id,
        "name": span.name,
        "kind": span.kind,
        "model": span.model,
        "input": span.input,
        "output": span.output,
        "prompt_tokens": span.prompt_tokens,
        "completion_tokens": span.completion_tokens,
        "cost_usd": round(span.cost_usd, 8),
        "latency_ms": span.latency_ms,
        "status": span.status,
        "error": span.error,
        "attributes": loads(span.attributes_json, {}),
        "started_at": dt_iso(span.started_at),
    }


def trace_brief(trace: models.Trace) -> dict[str, Any]:
    llm_span = next((span for span in trace.spans if span.kind == "llm"), None)
    return {
        "id": trace.id,
        "name": trace.name,
        "status": trace.status,
        "started_at": dt_iso(trace.started_at),
        "ended_at": dt_iso(trace.ended_at),
        "latency_ms": trace.latency_ms,
        "span_count": len(trace.spans),
        "tags": loads(trace.tags, []),
        "cost_usd": round(sum(span.cost_usd for span in trace.spans), 8),
        "total_tokens": sum(span.prompt_tokens + span.completion_tokens for span in trace.spans),
        "model": llm_span.model if llm_span else None,
        "input_preview": _preview(trace.input),
        "output_preview": _preview(trace.output),
    }


def trace_detail(trace: models.Trace) -> dict[str, Any]:
    data = trace_brief(trace)
    data.update(
        {
            "input": trace.input,
            "output": trace.output,
            "metadata": loads(trace.metadata_json, {}),
            "spans": [span_dict(span) for span in trace.spans],
        }
    )
    return data


def prompt_version_dict(
    version: models.PromptVersion, *, with_content: bool = True
) -> dict[str, Any]:
    data = {
        "id": version.id,
        "version": version.version,
        "is_active": version.is_active,
        "notes": version.notes,
        "variables": loads(version.variables_json, []),
        "created_at": dt_iso(version.created_at),
    }
    if with_content:
        data["content"] = version.content
    return data


def prompt_template_dict(
    template: models.PromptTemplate, *, with_content: bool = False
) -> dict[str, Any]:
    versions = [
        prompt_version_dict(version, with_content=with_content) for version in template.versions
    ]
    active = next((version for version in versions if version["is_active"]), None)
    return {
        "id": template.id,
        "name": template.name,
        "description": template.description,
        "created_at": dt_iso(template.created_at),
        "versions": versions,
        "version_count": len(versions),
        "active_version": active["version"] if active else None,
    }


def dataset_case_dict(case: models.DatasetCase) -> dict[str, Any]:
    return {
        "id": case.id,
        "input": loads(case.input, {}),
        "expected": loads(case.expected, None),
        "metadata": loads(case.metadata_json, {}),
    }


def dataset_dict(dataset: models.Dataset, *, with_cases: bool = False) -> dict[str, Any]:
    data = {
        "id": dataset.id,
        "name": dataset.name,
        "description": dataset.description,
        "created_at": dt_iso(dataset.created_at),
        "case_count": len(dataset.cases),
    }
    if with_cases:
        data["cases"] = [dataset_case_dict(case) for case in dataset.cases]
    return data


def eval_run_dict(run: models.EvalRun, *, include_config: bool = True) -> dict[str, Any]:
    data = {
        "id": run.id,
        "dataset_id": run.dataset_id,
        "dataset": run.dataset.name if run.dataset else None,
        "prompt_version_id": run.prompt_version_id,
        "prompt": run.prompt_version.template.name if run.prompt_version else None,
        "prompt_version": run.prompt_version.version if run.prompt_version else None,
        "provider": run.provider,
        "provider_label": _provider_label(run.provider),
        "model": run.model,
        "status": run.status,
        "pass_rate": round(run.pass_rate, 4),
        "total_cases": run.total_cases,
        "passed_cases": run.passed_cases,
        "avg_latency_ms": round(run.avg_latency_ms, 2),
        "p95_latency_ms": round(run.p95_latency_ms, 2),
        "total_cost_usd": round(run.total_cost_usd, 8),
        "started_at": dt_iso(run.started_at),
        "finished_at": dt_iso(run.finished_at),
        "error": run.error,
    }
    if include_config:
        data["config"] = loads(run.config_json, {})
    return data


def eval_result_dict(result: models.EvalResult) -> dict[str, Any]:
    case = result.case
    return {
        "id": result.id,
        "case_id": result.case_id,
        "input": loads(case.input, {}) if case else {},
        "expected": loads(case.expected, None) if case else None,
        "output": result.output,
        "passed": result.passed,
        "score": round(result.score, 4),
        "latency_ms": result.latency_ms,
        "cost_usd": round(result.cost_usd, 8),
        "error": result.error,
        "judge_reason": result.judge_reason,
        "metrics": loads(result.metrics_json, []),
    }


def _provider_label(name: str) -> str:
    normalized = (name or "mock").strip().lower()
    return (
        f"{normalized} (simulated)" if normalized in {"mock", "simulated", "demo"} else normalized
    )
