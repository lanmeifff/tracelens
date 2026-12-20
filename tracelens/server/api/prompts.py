"""Prompt 模板 / 版本 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from tracelens.server import serializers, services
from tracelens.server.api.common import ok
from tracelens.server.db import get_session
from tracelens.server.schemas import PromptActivateIn, PromptCreate, PromptVersionCreate

router = APIRouter()


@router.post("/api/prompts")
def create_prompt(payload: PromptCreate, session: Session = Depends(get_session)) -> dict[str, Any]:
    project = services.get_demo_project(session)
    template = services.create_prompt_template(
        session,
        project.id,
        name=payload.name,
        description=payload.description,
        content=payload.content,
        variables=payload.variables,
    )
    return ok(serializers.prompt_template_dict(template, with_content=True), message="created")


@router.get("/api/prompts")
def list_prompts(session: Session = Depends(get_session)) -> dict[str, Any]:
    project = services.get_demo_project(session)
    templates = services.list_prompt_templates(session, project.id)
    return ok(
        {
            "items": [serializers.prompt_template_dict(template) for template in templates],
            "count": len(templates),
        }
    )


@router.get("/api/prompts/{template_id}")
def get_prompt(template_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    template = services.get_prompt_template(session, template_id)
    data = serializers.prompt_template_dict(template, with_content=True)
    diff = services.prompt_diff(session, template.id)
    data["diff"] = {"lines": diff["lines"], "base": diff["base"], "candidate": diff["candidate"]}
    return ok(data)


@router.post("/api/prompts/{template_id}/versions")
def add_version(
    template_id: int,
    payload: PromptVersionCreate,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    version = services.add_prompt_version(
        session, template_id, content=payload.content, notes=payload.notes
    )
    if payload.activate:
        version = services.activate_prompt_version(session, template_id, version.version)
    return ok(serializers.prompt_version_dict(version), message="created")


@router.post("/api/prompts/{template_id}/activate")
def activate_version(
    template_id: int,
    payload: PromptActivateIn,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    version = services.activate_prompt_version(session, template_id, payload.version)
    return ok(serializers.prompt_version_dict(version), message="activated")
