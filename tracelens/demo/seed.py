"""Demo 数据种子：项目 / 数据集 / 3 个 Prompt 版本 / 真实跑出的 3 次评测 / traces。

所有 pass rate、延迟、成本都来自实际执行评测引擎，而不是写死的数字。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracelens.demo import agent, data, prompts
from tracelens.server import models, serializers, services
from tracelens.server.config import Settings
from tracelens.server.eval.engine import DEMO_METRICS, EvalConfig

DATASET_NAME = "support_tickets"
DATASET_DESCRIPTION = "客服工单结构化抽取评测集：36 条中文工单，覆盖 5 类问题与边界混合场景"
TRACE_COUNT = 24

EVAL_CONFIG = {
    "concurrency": 4,
    "timeout_s": 30,
    "retries": 1,
    "threshold": 0.8,
    "judge": "mock",
    "metrics": DEMO_METRICS,
}


def _ensure_dataset(session: Session, project_id: int) -> models.Dataset:
    dataset = session.scalar(
        select(models.Dataset).where(
            models.Dataset.project_id == project_id,
            models.Dataset.name == DATASET_NAME,
        )
    )
    if dataset is not None:
        return dataset
    cases = data.dataset_cases()
    dataset = models.Dataset(
        project_id=project_id, name=DATASET_NAME, description=DATASET_DESCRIPTION
    )
    session.add(dataset)
    session.flush()
    for case in cases:
        session.add(
            models.DatasetCase(
                dataset_id=dataset.id,
                input=serializers.dumps(case["input"]),
                expected=serializers.dumps(case["expected"]),
                metadata_json=serializers.dumps(case["metadata"]),
            )
        )
    session.commit()
    session.refresh(dataset)
    return dataset


def _ensure_prompt(session: Session, project_id: int) -> models.PromptTemplate:
    template = session.scalar(
        select(models.PromptTemplate).where(
            models.PromptTemplate.project_id == project_id,
            models.PromptTemplate.name == prompts.PROMPT_NAME,
        )
    )
    if template is not None and len(template.versions) >= len(prompts.VERSIONS):
        return template
    if template is None:
        template = models.PromptTemplate(
            project_id=project_id,
            name=prompts.PROMPT_NAME,
            description=prompts.PROMPT_DESCRIPTION,
        )
        session.add(template)
        session.flush()
        start = 1
    else:
        start = max((version.version for version in template.versions), default=0) + 1
    from tracelens.server.eval.engine import extract_variables

    for offset, spec in enumerate(prompts.VERSIONS):
        version_number = start + offset
        if any(item.version == version_number for item in template.versions):
            continue
        session.add(
            models.PromptVersion(
                template_id=template.id,
                version=version_number,
                content=spec["content"],
                variables_json=serializers.dumps(extract_variables(spec["content"])),
                is_active=False,
                notes=spec["notes"],
            )
        )
    session.commit()
    session.refresh(template)
    return template


def _ensure_traces(session: Session, project: models.Project) -> int:
    existing = services.count_traces(session, project.id)
    if existing:
        return existing
    payloads = agent.build_demo_traces(count=TRACE_COUNT)
    services.ingest_traces(session, project, payloads)
    return services.count_traces(session, project.id)


def _ensure_evals(
    session: Session,
    settings: Settings,
    project_id: int,
    dataset: models.Dataset,
    template: models.PromptTemplate,
) -> list[models.EvalRun]:
    runs: list[models.EvalRun] = []
    for version in sorted(template.versions, key=lambda item: item.version):
        if version.version > 3:
            continue
        existing = session.scalar(
            select(models.EvalRun).where(
                models.EvalRun.dataset_id == dataset.id,
                models.EvalRun.prompt_version_id == version.id,
                models.EvalRun.status == "completed",
            )
        )
        if existing is not None:
            runs.append(existing)
            continue
        run = services.create_eval_run(
            session,
            # 给 mock provider 加一点模拟延迟，让 demo 的 P95/延迟数据是真实测量值
            settings.model_copy(update={"mock_delay_ms": 25}),
            dataset=dataset,
            prompt_version=version,
            provider_name="mock",
            config=EvalConfig.from_dict(EVAL_CONFIG),
        )
        runs.append(run)
    # 激活 v3
    active = next((version for version in template.versions if version.is_active), None)
    if active is None or active.version != 3:
        services.activate_prompt_version(session, template.id, 3)
    return runs


def seed_demo(session: Session, settings: Settings) -> dict[str, Any]:
    """幂等 seed：缺什么补什么，已有完整数据时直接返回现状。"""
    project = services.get_demo_project(session, settings.api_key)
    dataset = _ensure_dataset(session, project.id)
    template = _ensure_prompt(session, project.id)
    trace_count = _ensure_traces(session, project)
    runs = _ensure_evals(session, settings, project.id, dataset, template)
    pass_rates = {
        f"v{run.prompt_version.version}": run.pass_rate
        for run in runs
        if run.prompt_version is not None
    }
    return {
        "project": project.name,
        "dataset": dataset.name,
        "dataset_cases": len(dataset.cases),
        "prompts": len(template.versions),
        "traces": trace_count,
        "eval_runs": [
            {
                "id": run.id,
                "version": run.prompt_version.version if run.prompt_version else None,
                "status": run.status,
                "pass_rate": run.pass_rate,
            }
            for run in runs
        ],
        "pass_rates": pass_rates,
    }


def reset_database(session: Session) -> None:
    """清空所有业务表（CLI --reset 时使用，保证 schema 保留）。"""
    for model in (
        models.EvalResult,
        models.EvalRun,
        models.DatasetCase,
        models.Dataset,
        models.PromptVersion,
        models.PromptTemplate,
        models.Span,
        models.Trace,
        models.Project,
    ):
        session.query(model).delete()
    session.commit()


__all__ = [
    "DATASET_NAME",
    "EVAL_CONFIG",
    "TRACE_COUNT",
    "reset_database",
    "seed_demo",
]
