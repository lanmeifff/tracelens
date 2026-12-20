"""Pydantic v2 请求模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class SpanIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    parent_id: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(default="span", max_length=40)
    model: str | None = Field(default=None, max_length=120)
    input: str = ""
    output: str = ""
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0.0)
    latency_ms: int = Field(default=0, ge=0)
    status: str = Field(default="ok", max_length=20)
    error: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime | None = None


class TraceIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    status: str = Field(default="ok", max_length=20)
    input: str = ""
    output: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    latency_ms: int = Field(default=0, ge=0)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    spans: list[SpanIn] = Field(default_factory=list)


class TraceBatchIn(BaseModel):
    traces: list[TraceIn] = Field(default_factory=list, max_length=500)


class PromptCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    content: str = Field(min_length=1)
    variables: list[str] | None = None


class PromptVersionCreate(BaseModel):
    content: str = Field(min_length=1)
    notes: str = ""
    activate: bool = False


class PromptActivateIn(BaseModel):
    version: int = Field(ge=1)


class CaseIn(BaseModel):
    input: dict[str, Any] | str
    expected: Any = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class DatasetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    cases: list[CaseIn] = Field(default_factory=list)


class DatasetCasesIn(BaseModel):
    cases: list[CaseIn] = Field(min_length=1)


class EvalRunCreate(BaseModel):
    dataset_id: int | None = None
    dataset: str | None = None
    prompt_id: int | None = None
    prompt: str | None = None
    version: int | None = Field(default=None, ge=1)
    provider: str | None = None
    model: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
