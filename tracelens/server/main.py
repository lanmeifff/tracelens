"""FastAPI 应用工厂：Collector API + 控制台页面 + 统一错误响应。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from tracelens.server import services
from tracelens.server.api import dashboard, datasets, evals, prompts, traces
from tracelens.server.config import Settings, get_settings
from tracelens.server.db import Database
from tracelens.server.eval.providers import provider_label

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _fmt_dt(value: Any) -> str:
    moment = _as_datetime(value)
    return moment.strftime("%Y-%m-%d %H:%M:%S") if moment else "—"


def _fmt_ago(value: Any) -> str:
    moment = _as_datetime(value)
    if moment is None:
        return "—"
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    seconds = int((datetime.now(UTC) - moment).total_seconds())
    if seconds < 0:
        return "刚刚"
    if seconds < 60:
        return "刚刚"
    if seconds < 3600:
        return f"{seconds // 60} 分钟前"
    if seconds < 86400:
        return f"{seconds // 3600} 小时前"
    return f"{seconds // 86400} 天前"


def _fmt_ms(value: Any) -> str:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return "—"
    return f"{number / 1000:.2f} s" if number >= 1000 else f"{int(number)} ms"


def _fmt_usd(value: Any) -> str:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return "—"
    return f"${number:.6f}" if number < 0.01 else f"${number:.4f}"


def _fmt_pct(value: Any) -> str:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return "—"
    return f"{number * 100:.1f}%"


def _fmt_json(value: Any) -> str:
    import json

    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return value
    try:
        return json.dumps(value, ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        return str(value)


def _fmt_num(value: Any) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "—"


def _error_payload(code: int, message: str) -> dict[str, Any]:
    return {"code": code, "message": message, "data": None}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    database = Database(settings.db_url)
    database.create_all()

    app = FastAPI(
        title="TraceLens",
        version=settings.version,
        description="LLM 应用评测与可观测平台：Tracing SDK / Collector / 评测引擎 / 控制台",
    )
    app.state.settings = settings
    app.state.db = database

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.filters.update(
        {
            "dt": _fmt_dt,
            "ago": _fmt_ago,
            "ms": _fmt_ms,
            "usd": _fmt_usd,
            "pct": _fmt_pct,
            "json": _fmt_json,
            "num": _fmt_num,
        }
    )
    app.state.templates = templates

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.include_router(traces.router)
    app.include_router(prompts.router)
    app.include_router(datasets.router)
    app.include_router(evals.router)
    app.include_router(dashboard.router)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "code": 0,
            "message": "ok",
            "data": {
                "status": "ok",
                "version": settings.version,
                "provider": settings.provider,
                "provider_label": provider_label(settings.provider),
                "simulated": settings.simulated,
                "database": settings.db_url.split("///")[-1],
            },
        }

    @app.exception_handler(services.ServiceError)
    async def handle_service_error(_request: Request, exc: services.ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(exc.status_code, exc.message),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(exc.status_code, str(exc.detail)),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        message = f"参数校验失败：{first.get('loc', '')} {first.get('msg', '')}".strip()
        return JSONResponse(status_code=422, content=_error_payload(422, message))

    return app


app = create_app()
