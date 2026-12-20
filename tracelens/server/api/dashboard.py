"""服务端渲染控制台页面（Jinja2）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from tracelens.server import services
from tracelens.server.db import get_session

router = APIRouter()


def _context(request: Request, active: str, **extra: Any) -> dict[str, Any]:
    settings = request.app.state.settings
    context: dict[str, Any] = {
        "request": request,
        "active": active,
        "settings": settings,
        "provider": settings.provider,
        "simulated": settings.simulated,
        "version": settings.version,
    }
    context.update(extra)
    return context


def _render(request: Request, template_name: str, active: str, **extra: Any) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(
        request, template_name, _context(request, active, **extra)
    )


@router.get("/", response_class=HTMLResponse)
def dashboard_page(request: Request, session: Session = Depends(get_session)) -> HTMLResponse:
    project = services.get_demo_project(session)
    return _render(
        request, "dashboard.html", "dashboard", data=services.dashboard_data(session, project.id)
    )


@router.get("/traces", response_class=HTMLResponse)
def traces_page(
    request: Request,
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
) -> HTMLResponse:
    project = services.get_demo_project(session)
    traces = services.list_traces(
        session, project.id, limit=limit, status=status or None, q=q or None
    )
    from tracelens.server import serializers

    return _render(
        request,
        "traces.html",
        "traces",
        traces=[serializers.trace_brief(trace) for trace in traces],
        status=status or "",
        q=q or "",
        limit=limit,
        total=services.count_traces(session, project.id),
    )


@router.get("/traces/{trace_id}", response_class=HTMLResponse)
def trace_detail_page(
    request: Request, trace_id: str, session: Session = Depends(get_session)
) -> HTMLResponse:
    try:
        detail = services.get_trace_detail(session, trace_id)
    except services.NotFoundError as exc:
        return request.app.state.templates.TemplateResponse(
            request,
            "error.html",
            _context(request, "traces", message=exc.message),
            status_code=404,
        )
    return _render(request, "trace_detail.html", "traces", trace=detail)


@router.get("/evals", response_class=HTMLResponse)
def evals_page(request: Request, session: Session = Depends(get_session)) -> HTMLResponse:
    project = services.get_demo_project(session)
    data = services.evals_page_data(session, project.id)
    datasets = services.dataset_page_data(session, project.id)
    return _render(
        request,
        "evals.html",
        "evals",
        runs=data["runs"],
        trend=data["trend"],
        datasets=datasets["datasets"],
    )


@router.get("/evals/{run_id}", response_class=HTMLResponse)
def eval_detail_page(
    request: Request, run_id: int, session: Session = Depends(get_session)
) -> HTMLResponse:
    try:
        data = services.eval_run_page_data(session, run_id)
    except services.NotFoundError as exc:
        return request.app.state.templates.TemplateResponse(
            request,
            "error.html",
            _context(request, "evals", message=exc.message),
            status_code=404,
        )
    return _render(request, "eval_detail.html", "evals", **data)


@router.get("/compare", response_class=HTMLResponse)
def compare_page(
    request: Request,
    base: int | None = Query(default=None),
    cand: int | None = Query(default=None),
    session: Session = Depends(get_session),
) -> HTMLResponse:
    project = services.get_demo_project(session)
    data = services.compare_page_data(session, project.id, base=base, cand=cand)
    return _render(request, "compare.html", "compare", **data)


@router.get("/prompts", response_class=HTMLResponse)
def prompts_page(
    request: Request,
    template: int | None = Query(default=None),
    base: int | None = Query(default=None),
    cand: int | None = Query(default=None),
    session: Session = Depends(get_session),
) -> HTMLResponse:
    project = services.get_demo_project(session)
    data = services.prompt_page_data(
        session, project.id, template_id=template, base_version=base, cand_version=cand
    )
    return _render(request, "prompts.html", "prompts", **data)
