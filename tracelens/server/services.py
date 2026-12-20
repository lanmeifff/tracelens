"""Service 层：Web API、CLI、seed 共用同一套业务逻辑，避免重复实现。"""

from __future__ import annotations

import difflib
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from tracelens.server import models, serializers
from tracelens.server.config import Settings
from tracelens.server.eval.engine import CaseSpec, EvalConfig, EvalEngine, summarize
from tracelens.server.eval.judge import build_judge
from tracelens.server.eval.providers import build_provider
from tracelens.server.models import utcnow


class ServiceError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class NotFoundError(ServiceError):
    def __init__(self, message: str) -> None:
        super().__init__(message, 404)


class ConflictError(ServiceError):
    def __init__(self, message: str) -> None:
        super().__init__(message, 409)


# ---------------------------------------------------------------- 项目 / Trace
def get_demo_project(session: Session, api_key: str | None = None) -> models.Project:
    project = session.scalar(select(models.Project).order_by(models.Project.id))
    if project is None:
        project = models.Project(name="demo", api_key=api_key or "tl_demo_key")
        session.add(project)
        session.commit()
        session.refresh(project)
    return project


def get_project_by_key(session: Session, api_key: str) -> models.Project | None:
    return session.scalar(select(models.Project).where(models.Project.api_key == api_key))


def _parse_datetime(value: Any) -> datetime:
    if value is None:
        return utcnow()
    if isinstance(value, datetime):
        moment = value
    else:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment


def _coerce_payload(data: Any) -> dict[str, Any]:
    if isinstance(data, dict):
        return data
    if hasattr(data, "model_dump"):
        return data.model_dump()
    raise TypeError(f"无法识别的 trace payload: {type(data)!r}")


def ingest_traces(session: Session, project: models.Project, traces: list[Any]) -> dict[str, int]:
    """批量写入 trace；trace_id 已存在则忽略（幂等）。"""
    accepted = 0
    ignored = 0
    for raw in traces:
        data = _coerce_payload(raw)
        trace_id = str(data.get("id") or "")
        if not trace_id:
            ignored += 1
            continue
        if session.get(models.Trace, trace_id) is not None:
            ignored += 1
            continue
        started_at = _parse_datetime(data.get("started_at"))
        ended_at = _parse_datetime(data.get("ended_at")) if data.get("ended_at") else None
        trace = models.Trace(
            id=trace_id,
            project_id=project.id,
            name=str(data.get("name") or "trace"),
            status=str(data.get("status") or "ok"),
            started_at=started_at,
            ended_at=ended_at,
            latency_ms=int(data.get("latency_ms") or 0),
            input=str(data.get("input") or ""),
            output=str(data.get("output") or ""),
            metadata_json=serializers.dumps(data.get("metadata") or {}),
            tags=serializers.dumps(data.get("tags") or []),
        )
        session.add(trace)
        span_end = started_at
        for span_data in data.get("spans") or []:
            span_started = (
                _parse_datetime(span_data.get("started_at"))
                if span_data.get("started_at")
                else started_at
            )
            span = models.Span(
                id=str(span_data.get("id") or f"{trace_id}-{len(trace.spans)}"),
                trace_id=trace_id,
                parent_id=span_data.get("parent_id"),
                name=str(span_data.get("name") or "span"),
                kind=str(span_data.get("kind") or "span"),
                model=span_data.get("model"),
                input=str(span_data.get("input") or ""),
                output=str(span_data.get("output") or ""),
                prompt_tokens=int(span_data.get("prompt_tokens") or 0),
                completion_tokens=int(span_data.get("completion_tokens") or 0),
                cost_usd=float(span_data.get("cost_usd") or 0.0),
                latency_ms=int(span_data.get("latency_ms") or 0),
                status=str(span_data.get("status") or "ok"),
                error=span_data.get("error"),
                attributes_json=serializers.dumps(span_data.get("attributes") or {}),
                started_at=span_started,
            )
            session.add(span)
            span_end = max(span_end, span_started + timedelta(milliseconds=span.latency_ms))
        if not trace.latency_ms:
            trace.latency_ms = max(0, int((span_end - started_at).total_seconds() * 1000))
        if trace.ended_at is None:
            trace.ended_at = started_at + timedelta(milliseconds=trace.latency_ms)
        accepted += 1
    session.commit()
    return {"accepted": accepted, "ignored": ignored}


def list_traces(
    session: Session,
    project_id: int,
    *,
    limit: int = 50,
    status: str | None = None,
    q: str | None = None,
) -> list[models.Trace]:
    stmt = (
        select(models.Trace)
        .where(models.Trace.project_id == project_id)
        .order_by(models.Trace.started_at.desc())
        .limit(max(1, min(limit, 200)))
    )
    if status:
        stmt = stmt.where(models.Trace.status == status)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                models.Trace.name.like(like),
                models.Trace.input.like(like),
                models.Trace.output.like(like),
            )
        )
    return list(session.scalars(stmt))


def count_traces(session: Session, project_id: int) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(models.Trace)
            .where(models.Trace.project_id == project_id)
        )
        or 0
    )


def get_trace_detail(session: Session, trace_id: str) -> dict[str, Any]:
    trace = session.get(models.Trace, trace_id)
    if trace is None:
        raise NotFoundError(f"trace {trace_id} 不存在")
    data = serializers.trace_detail(trace)
    data["waterfall"] = build_waterfall(trace)
    return data


def build_waterfall(trace: models.Trace) -> list[dict[str, Any]]:
    spans = list(trace.spans)
    if not spans:
        return []
    by_id = {span.id: span for span in spans}
    depths: dict[str, int] = {}

    def depth_of(span: models.Span, guard: int = 0) -> int:
        if span.id in depths:
            return depths[span.id]
        if guard > 10 or not span.parent_id or span.parent_id not in by_id:
            depths[span.id] = 0
            return 0
        value = depth_of(by_id[span.parent_id], guard + 1) + 1
        depths[span.id] = value
        return value

    origin = trace.started_at
    max_end = 0.0
    for span in spans:
        offset = max(0.0, (span.started_at - origin).total_seconds() * 1000)
        max_end = max(max_end, offset + max(span.latency_ms, 1))
    total = float(max(trace.latency_ms or 0, int(max_end), 1))
    rows: list[dict[str, Any]] = []
    for span in spans:
        offset_ms = max(0.0, (span.started_at - origin).total_seconds() * 1000)
        width_ms = float(max(span.latency_ms, 1))
        offset_pct = min(99.0, round(offset_ms / total * 100, 2))
        width_pct = max(1.0, min(100.0 - offset_pct, round(width_ms / total * 100, 2)))
        rows.append(
            {
                "span": serializers.span_dict(span),
                "depth": depth_of(span),
                "offset_pct": offset_pct,
                "width_pct": width_pct,
            }
        )
    return rows


# ---------------------------------------------------------------- Prompt
def create_prompt_template(
    session: Session,
    project_id: int,
    *,
    name: str,
    description: str = "",
    content: str,
    variables: list[str] | None = None,
) -> models.PromptTemplate:
    exists = session.scalar(
        select(models.PromptTemplate).where(
            models.PromptTemplate.project_id == project_id,
            models.PromptTemplate.name == name,
        )
    )
    if exists is not None:
        raise ConflictError(f"prompt {name} 已存在")
    from tracelens.server.eval.engine import extract_variables

    template = models.PromptTemplate(project_id=project_id, name=name, description=description)
    session.add(template)
    session.flush()
    session.add(
        models.PromptVersion(
            template_id=template.id,
            version=1,
            content=content,
            variables_json=serializers.dumps(variables or extract_variables(content)),
            is_active=True,
            notes="initial version",
        )
    )
    session.commit()
    session.refresh(template)
    return template


def add_prompt_version(
    session: Session, template_id: int, *, content: str, notes: str = ""
) -> models.PromptVersion:
    template = session.get(models.PromptTemplate, template_id)
    if template is None:
        raise NotFoundError(f"prompt {template_id} 不存在")
    from tracelens.server.eval.engine import extract_variables

    next_version = max((version.version for version in template.versions), default=0) + 1
    version = models.PromptVersion(
        template_id=template.id,
        version=next_version,
        content=content,
        variables_json=serializers.dumps(extract_variables(content)),
        is_active=False,
        notes=notes,
    )
    session.add(version)
    session.commit()
    session.refresh(version)
    return version


def activate_prompt_version(
    session: Session, template_id: int, version_number: int
) -> models.PromptVersion:
    template = session.get(models.PromptTemplate, template_id)
    if template is None:
        raise NotFoundError(f"prompt {template_id} 不存在")
    target = next(
        (version for version in template.versions if version.version == version_number), None
    )
    if target is None:
        raise NotFoundError(f"prompt {template_id} 不存在版本 v{version_number}")
    for version in template.versions:
        version.is_active = version.id == target.id
    session.commit()
    session.refresh(target)
    return target


def list_prompt_templates(session: Session, project_id: int) -> list[models.PromptTemplate]:
    return list(
        session.scalars(
            select(models.PromptTemplate)
            .where(models.PromptTemplate.project_id == project_id)
            .order_by(models.PromptTemplate.id)
        )
    )


def get_prompt_template(session: Session, template_id: int) -> models.PromptTemplate:
    template = session.get(models.PromptTemplate, template_id)
    if template is None:
        raise NotFoundError(f"prompt {template_id} 不存在")
    return template


def prompt_diff(
    session: Session,
    template_id: int,
    *,
    base_version: int | None = None,
    cand_version: int | None = None,
) -> dict[str, Any]:
    template = get_prompt_template(session, template_id)
    versions = {version.version: version for version in template.versions}
    cand_number = cand_version or max(versions, default=0)
    if not versions:
        raise NotFoundError("prompt 还没有任何版本")
    if cand_number not in versions:
        raise NotFoundError(f"版本 v{cand_number} 不存在")
    lower = [number for number in versions if number < cand_number]
    base_number = base_version or (max(lower) if lower else cand_number)
    if base_number not in versions:
        raise NotFoundError(f"版本 v{base_number} 不存在")
    base = versions[base_number]
    cand = versions[cand_number]
    raw_diff = list(
        difflib.unified_diff(
            base.content.splitlines(),
            cand.content.splitlines(),
            fromfile=f"v{base.version}",
            tofile=f"v{cand.version}",
            lineterm="",
        )
    )
    lines: list[dict[str, str]] = []
    for line in raw_diff:
        if line.startswith(("+++", "---")):
            kind = "header"
        elif line.startswith("+"):
            kind = "add"
        elif line.startswith("-"):
            kind = "remove"
        else:
            kind = "context"
        lines.append({"kind": kind, "text": line})
    return {
        "template_id": template.id,
        "template_name": template.name,
        "base": serializers.prompt_version_dict(base),
        "candidate": serializers.prompt_version_dict(cand),
        "lines": lines,
        "additions": sum(1 for line in lines if line["kind"] == "add"),
        "removals": sum(1 for line in lines if line["kind"] == "remove"),
    }


def prompt_page_data(
    session: Session,
    project_id: int,
    *,
    template_id: int | None = None,
    base_version: int | None = None,
    cand_version: int | None = None,
) -> dict[str, Any]:
    templates = list_prompt_templates(session, project_id)
    if not templates:
        return {"templates": [], "template": None, "diff": None}
    selected = template_id or templates[0].id
    template = get_prompt_template(session, selected)
    diff = prompt_diff(session, template.id, base_version=base_version, cand_version=cand_version)
    return {
        "templates": [
            serializers.prompt_template_dict(item, with_content=True) for item in templates
        ],
        "template": serializers.prompt_template_dict(template, with_content=True),
        "diff": diff,
    }


# ---------------------------------------------------------------- Dataset
def create_dataset(
    session: Session,
    project_id: int,
    *,
    name: str,
    description: str = "",
    cases: list[dict[str, Any]] | None = None,
) -> models.Dataset:
    exists = session.scalar(
        select(models.Dataset).where(
            models.Dataset.project_id == project_id, models.Dataset.name == name
        )
    )
    if exists is not None:
        raise ConflictError(f"dataset {name} 已存在")
    dataset = models.Dataset(project_id=project_id, name=name, description=description)
    session.add(dataset)
    session.flush()
    _add_cases(session, dataset, cases or [])
    session.commit()
    session.refresh(dataset)
    return dataset


def _add_cases(session: Session, dataset: models.Dataset, cases: list[dict[str, Any]]) -> int:
    added = 0
    for case in cases:
        session.add(
            models.DatasetCase(
                dataset_id=dataset.id,
                input=serializers.dumps(case.get("input", {})),
                expected=serializers.dumps(case.get("expected")),
                metadata_json=serializers.dumps(case.get("metadata") or {}),
            )
        )
        added += 1
    return added


def add_dataset_cases(
    session: Session, dataset_id: int, cases: list[dict[str, Any]]
) -> dict[str, int]:
    dataset = session.get(models.Dataset, dataset_id)
    if dataset is None:
        raise NotFoundError(f"dataset {dataset_id} 不存在")
    if not cases:
        raise ServiceError("cases 不能为空")
    added = _add_cases(session, dataset, cases)
    session.commit()
    session.refresh(dataset)
    return {"added": added, "total": len(dataset.cases)}


def list_datasets(session: Session, project_id: int) -> list[models.Dataset]:
    return list(
        session.scalars(
            select(models.Dataset)
            .where(models.Dataset.project_id == project_id)
            .order_by(models.Dataset.id)
        )
    )


def get_dataset(session: Session, dataset_id: int) -> models.Dataset:
    dataset = session.get(models.Dataset, dataset_id)
    if dataset is None:
        raise NotFoundError(f"dataset {dataset_id} 不存在")
    return dataset


def resolve_dataset(
    session: Session, project_id: int, *, dataset_id: int | None, name: str | None
) -> models.Dataset:
    if dataset_id is not None:
        return get_dataset(session, dataset_id)
    if not name:
        raise ServiceError("需要提供 dataset_id 或 dataset")
    dataset = session.scalar(
        select(models.Dataset).where(
            models.Dataset.project_id == project_id, models.Dataset.name == name
        )
    )
    if dataset is None:
        raise NotFoundError(f"dataset {name} 不存在")
    return dataset


def resolve_prompt_version(
    session: Session,
    project_id: int,
    *,
    prompt_id: int | None,
    prompt_name: str | None,
    version: int | None,
) -> models.PromptVersion:
    if prompt_id is not None:
        template = get_prompt_template(session, prompt_id)
    elif prompt_name:
        template = session.scalar(
            select(models.PromptTemplate).where(
                models.PromptTemplate.project_id == project_id,
                models.PromptTemplate.name == prompt_name,
            )
        )
        if template is None:
            raise NotFoundError(f"prompt {prompt_name} 不存在")
    else:
        raise ServiceError("需要提供 prompt_id 或 prompt")
    if not template.versions:
        raise NotFoundError(f"prompt {template.name} 没有任何版本")
    if version is not None:
        target = next((item for item in template.versions if item.version == version), None)
        if target is None:
            raise NotFoundError(f"prompt {template.name} 不存在版本 v{version}")
        return target
    active = next((item for item in template.versions if item.is_active), None)
    return active or template.versions[-1]


# ---------------------------------------------------------------- Eval
def create_eval_run(
    session: Session,
    settings: Settings,
    *,
    dataset: models.Dataset,
    prompt_version: models.PromptVersion,
    provider_name: str | None = None,
    model: str | None = None,
    config: EvalConfig | dict[str, Any] | None = None,
) -> models.EvalRun:
    cfg = config if isinstance(config, EvalConfig) else EvalConfig.from_dict(config)
    provider_name = provider_name or settings.provider
    try:
        provider = build_provider(provider_name, settings)
        judge = build_judge(cfg.judge, provider)
    except ValueError as exc:
        raise ServiceError(str(exc)) from exc
    cases = list(dataset.cases)
    run = models.EvalRun(
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        prompt_version_id=prompt_version.id,
        provider=provider_name,
        model=model or getattr(provider, "model", None) or settings.model,
        status="running",
        total_cases=len(cases),
        config_json=serializers.dumps(cfg.to_dict()),
        started_at=utcnow(),
    )
    session.add(run)
    session.commit()
    session.refresh(run)

    specs = [
        CaseSpec(
            case_id=case.id,
            input=serializers.loads(case.input, {}),
            expected=serializers.loads(case.expected, None),
        )
        for case in cases
    ]
    try:
        summary = EvalEngine(provider, cfg, judge).run(specs, prompt_version.content)
    except Exception as exc:  # 全局失败也要留下可排查记录
        run.status = "failed"
        run.error = f"{type(exc).__name__}: {exc}"
        run.finished_at = utcnow()
        session.commit()
        return run
    for outcome in summary.outcomes:
        session.add(
            models.EvalResult(
                run_id=run.id,
                case_id=outcome.case_id,
                output=outcome.output,
                passed=outcome.passed,
                score=outcome.score,
                latency_ms=outcome.latency_ms,
                cost_usd=outcome.cost_usd,
                error=outcome.error,
                judge_reason=outcome.judge_reason,
                metrics_json=serializers.dumps(outcome.metrics),
            )
        )
    run.status = "completed"
    run.pass_rate = summary.pass_rate
    run.total_cases = summary.total_cases
    run.passed_cases = summary.passed_cases
    run.avg_latency_ms = summary.avg_latency_ms
    run.p95_latency_ms = summary.p95_latency_ms
    run.total_cost_usd = summary.total_cost_usd
    run.finished_at = utcnow()
    session.commit()
    session.refresh(run)
    return run


def list_eval_runs(
    session: Session, project_id: int, *, limit: int = 50, dataset_id: int | None = None
) -> list[models.EvalRun]:
    stmt = (
        select(models.EvalRun)
        .where(models.EvalRun.project_id == project_id)
        .order_by(models.EvalRun.id.desc())
        .limit(max(1, min(limit, 200)))
    )
    if dataset_id is not None:
        stmt = stmt.where(models.EvalRun.dataset_id == dataset_id)
    return list(session.scalars(stmt))


def get_eval_run(session: Session, run_id: int) -> models.EvalRun:
    run = session.get(models.EvalRun, run_id)
    if run is None:
        raise NotFoundError(f"eval run {run_id} 不存在")
    return run


def metric_stats_from_results(results: list[models.EvalResult]) -> dict[str, dict[str, float]]:
    names: list[str] = []
    for result in results:
        for metric in serializers.loads(result.metrics_json, []):
            if metric["name"] not in names:
                names.append(metric["name"])
    stats: dict[str, dict[str, float]] = {}
    for name in names:
        scores: list[float] = []
        passed = 0
        for result in results:
            metrics = serializers.loads(result.metrics_json, [])
            match = next((item for item in metrics if item["name"] == name), None)
            if match is None:
                continue
            scores.append(float(match["score"]))
            if match.get("passed"):
                passed += 1
        stats[name] = {
            "avg_score": round(sum(scores) / len(scores), 4) if scores else 0.0,
            "metric_pass_rate": round(passed / len(results), 4) if results else 0.0,
            "count": len(scores),
        }
    return stats


def eval_run_page_data(session: Session, run_id: int) -> dict[str, Any]:
    run = get_eval_run(session, run_id)
    results = list(run.results)
    baseline = session.scalar(
        select(models.EvalRun)
        .where(
            models.EvalRun.dataset_id == run.dataset_id,
            models.EvalRun.status == "completed",
            models.EvalRun.id < run.id,
        )
        .order_by(models.EvalRun.id.desc())
    )
    delta = None
    if baseline is not None and run.status == "completed":
        delta = round(run.pass_rate - baseline.pass_rate, 4)
    failed = [serializers.eval_result_dict(result) for result in results if not result.passed]
    return {
        "run": serializers.eval_run_dict(run),
        "results": [serializers.eval_result_dict(result) for result in results],
        "failed": failed,
        "metric_stats": metric_stats_from_results(results),
        "baseline": serializers.eval_run_dict(baseline) if baseline else None,
        "pass_rate_delta": delta,
        "threshold": serializers.loads(run.config_json, {}).get("threshold", 0.8),
    }


def _result_map(run: models.EvalRun) -> dict[int, models.EvalResult]:
    return {result.case_id: result for result in run.results}


def compare_runs(session: Session, base_id: int, cand_id: int) -> dict[str, Any]:
    base = get_eval_run(session, base_id)
    cand = get_eval_run(session, cand_id)
    base_results = _result_map(base)
    cand_results = _result_map(cand)
    case_ids = sorted(set(base_results) | set(cand_results))
    improved: list[dict[str, Any]] = []
    degraded: list[dict[str, Any]] = []
    unchanged: list[dict[str, Any]] = []
    for case_id in case_ids:
        base_result = base_results.get(case_id)
        cand_result = cand_results.get(case_id)
        case = (base_result.case if base_result else None) or (
            cand_result.case if cand_result else None
        )
        base_passed = bool(base_result.passed) if base_result else False
        cand_passed = bool(cand_result.passed) if cand_result else False
        entry = {
            "case_id": case_id,
            "input": serializers.loads(case.input, {}) if case else {},
            "expected": serializers.loads(case.expected, None) if case else None,
            "base_output": base_result.output if base_result else "",
            "cand_output": cand_result.output if cand_result else "",
            "base_passed": base_passed,
            "cand_passed": cand_passed,
            "base_score": round(base_result.score, 4) if base_result else 0.0,
            "cand_score": round(cand_result.score, 4) if cand_result else 0.0,
            "base_error": base_result.error if base_result else None,
            "cand_error": cand_result.error if cand_result else None,
        }
        if cand_passed and not base_passed:
            improved.append(entry)
        elif base_passed and not cand_passed:
            degraded.append(entry)
        else:
            unchanged.append(entry)
    base_dict = serializers.eval_run_dict(base)
    cand_dict = serializers.eval_run_dict(cand)
    return {
        "base": base_dict,
        "candidate": cand_dict,
        "pass_rate_delta": round(cand.pass_rate - base.pass_rate, 4),
        "avg_latency_delta_ms": round(cand.avg_latency_ms - base.avg_latency_ms, 2),
        "p95_latency_delta_ms": round(cand.p95_latency_ms - base.p95_latency_ms, 2),
        "cost_delta_usd": round(cand.total_cost_usd - base.total_cost_usd, 8),
        "total_cases": len(case_ids),
        "improved": improved,
        "degraded": degraded,
        "unchanged": unchanged,
        "counts": {
            "improved": len(improved),
            "degraded": len(degraded),
            "unchanged": len(unchanged),
        },
    }


def compare_page_data(
    session: Session,
    project_id: int,
    *,
    base: int | None = None,
    cand: int | None = None,
) -> dict[str, Any]:
    runs = [
        serializers.eval_run_dict(run)
        for run in list_eval_runs(session, project_id, limit=100)
        if run.status == "completed"
    ]
    runs.reverse()
    if len(runs) < 2:
        return {"runs": runs, "comparison": None, "base_id": None, "cand_id": None}
    base_id = base or runs[-2]["id"]
    cand_id = cand or runs[-1]["id"]
    comparison = compare_runs(session, base_id, cand_id)
    return {
        "runs": runs,
        "comparison": comparison,
        "base_id": base_id,
        "cand_id": cand_id,
    }


# ---------------------------------------------------------------- Dashboard
def dashboard_data(session: Session, project_id: int) -> dict[str, Any]:
    trace_count = count_traces(session, project_id)
    span_count = int(
        session.scalar(
            select(func.count())
            .select_from(models.Span)
            .join(models.Trace, models.Trace.id == models.Span.trace_id)
            .where(models.Trace.project_id == project_id)
        )
        or 0
    )
    runs = list_eval_runs(session, project_id, limit=8)
    completed = [run for run in runs if run.status == "completed"]
    latest = completed[0] if completed else None
    previous = completed[1] if len(completed) > 1 else None
    trace_cost = float(
        session.scalar(
            select(func.coalesce(func.sum(models.Span.cost_usd), 0.0))
            .select_from(models.Span)
            .join(models.Trace, models.Trace.id == models.Span.trace_id)
            .where(models.Trace.project_id == project_id)
        )
        or 0.0
    )
    eval_cost = float(
        session.scalar(
            select(func.coalesce(func.sum(models.EvalRun.total_cost_usd), 0.0)).where(
                models.EvalRun.project_id == project_id
            )
        )
        or 0.0
    )
    delta = None
    if latest is not None and previous is not None:
        delta = round(latest.pass_rate - previous.pass_rate, 4)
    trend = [
        {
            "id": run.id,
            "pass_rate": run.pass_rate,
            "dataset": run.dataset.name if run.dataset else "",
        }
        for run in reversed(completed)
    ]
    return {
        "trace_count": trace_count,
        "span_count": span_count,
        "eval_run_count": int(
            session.scalar(
                select(func.count())
                .select_from(models.EvalRun)
                .where(models.EvalRun.project_id == project_id)
            )
            or 0
        ),
        "dataset_count": len(list_datasets(session, project_id)),
        "prompt_count": len(list_prompt_templates(session, project_id)),
        "total_cost": round(trace_cost + eval_cost, 8),
        "latest_run": serializers.eval_run_dict(latest) if latest else None,
        "pass_rate_delta": delta,
        "pass_rate_trend": trend,
        "recent_traces": [
            serializers.trace_brief(trace) for trace in list_traces(session, project_id, limit=6)
        ],
        "recent_runs": [serializers.eval_run_dict(run) for run in runs[:6]],
    }


def dataset_page_data(session: Session, project_id: int) -> dict[str, Any]:
    return {
        "datasets": [
            serializers.dataset_dict(dataset, with_cases=True)
            for dataset in list_datasets(session, project_id)
        ]
    }


def evals_page_data(session: Session, project_id: int) -> dict[str, Any]:
    runs = [serializers.eval_run_dict(run) for run in list_eval_runs(session, project_id)]
    completed = [run for run in runs if run["status"] == "completed"]
    trend = list(reversed(completed[:8]))
    return {"runs": runs, "trend": trend}


def build_comparison_summary(outcomes: list[Any], *, pass_threshold: float = 0.8) -> dict[str, Any]:
    summary = summarize(outcomes, pass_threshold=pass_threshold)
    return {
        "pass_rate": summary.pass_rate,
        "passed_cases": summary.passed_cases,
        "total_cases": summary.total_cases,
        "avg_latency_ms": summary.avg_latency_ms,
        "p95_latency_ms": summary.p95_latency_ms,
        "total_cost_usd": summary.total_cost_usd,
    }
