"""评测 API：启动评测、查询结果、run 对比。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from tracelens.server import serializers, services
from tracelens.server.api.common import ok
from tracelens.server.db import get_session
from tracelens.server.schemas import EvalRunCreate

router = APIRouter()


@router.post("/api/evals")
def start_eval(
    payload: EvalRunCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    settings = request.app.state.settings
    project = services.get_demo_project(session)
    dataset = services.resolve_dataset(
        session, project.id, dataset_id=payload.dataset_id, name=payload.dataset
    )
    prompt_version = services.resolve_prompt_version(
        session,
        project.id,
        prompt_id=payload.prompt_id,
        prompt_name=payload.prompt,
        version=payload.version,
    )
    run = services.create_eval_run(
        session,
        settings,
        dataset=dataset,
        prompt_version=prompt_version,
        provider_name=payload.provider,
        model=payload.model,
        config=payload.config,
    )
    return ok(serializers.eval_run_dict(run), message=run.status)


@router.get("/api/evals/compare")
def compare_evals(
    base: int = Query(...), cand: int = Query(...), session: Session = Depends(get_session)
) -> dict[str, Any]:
    return ok(services.compare_runs(session, base, cand))


@router.get("/api/evals")
def list_evals(
    limit: int = Query(default=50, ge=1, le=200),
    dataset_id: int | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    project = services.get_demo_project(session)
    runs = services.list_eval_runs(session, project.id, limit=limit, dataset_id=dataset_id)
    return ok({"items": [serializers.eval_run_dict(run) for run in runs], "count": len(runs)})


@router.get("/api/evals/{run_id}")
def get_eval(run_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    data = services.eval_run_page_data(session, run_id)
    data.pop("baseline", None)
    data.pop("pass_rate_delta", None)
    data.pop("threshold", None)
    return ok(data)
