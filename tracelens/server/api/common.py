"""API 公共工具：统一响应结构、API key 鉴权。"""

from __future__ import annotations

from typing import Any

from fastapi import Header, HTTPException, Request


def ok(data: Any = None, message: str = "ok") -> dict[str, Any]:
    """统一响应结构 {code, message, data}。"""
    return {"code": 0, "message": message, "data": data}


def require_api_key(
    request: Request, x_api_key: str | None = Header(default=None, alias="X-API-Key")
) -> str:
    settings = request.app.state.settings
    if not x_api_key or x_api_key != settings.api_key:
        raise HTTPException(status_code=401, detail="invalid or missing X-API-Key")
    return x_api_key
