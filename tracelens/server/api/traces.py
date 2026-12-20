"""Collector / Trace 查询 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from tracelens.server import serializers, services
from tracelens.server.api.common import ok, require_api_key
from tracelens.server.db import get_session
from tracelens.server.schemas import TraceBatchIn

router = APIRouter()


@router.post("/v1/traces")
def ingest_traces(
    payload: TraceBatchIn,
    request: Request,
    session: Session = Depends(get_session),
    api_key: str = Depends(require_api_key),
) -> dict[str, Any]:
    project = services.get_project_by_key(session, api_key)
    if project is None:
        project = services.get_demo_project(session, api_key)
    result = services.ingest_traces(session, project, list(payload.traces))
    return ok(result, message="accepted")


@router.get("/api/traces")
def list_traces(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    project = services.get_demo_project(session)
    traces = services.list_traces(
        session, project.id, limit=limit, status=status or None, q=q or None
    )
    return ok({"items": [serializers.trace_brief(trace) for trace in traces], "count": len(traces)})


@router.get("/api/traces/{trace_id}")
def get_trace(
    trace_id: str, request: Request, session: Session = Depends(get_session)
) -> dict[str, Any]:
    return ok(services.get_trace_detail(session, trace_id))
