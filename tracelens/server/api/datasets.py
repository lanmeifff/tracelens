"""数据集 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from tracelens.server import serializers, services
from tracelens.server.api.common import ok
from tracelens.server.db import get_session
from tracelens.server.schemas import DatasetCasesIn, DatasetCreate

router = APIRouter()


@router.post("/api/datasets")
def create_dataset(
    payload: DatasetCreate, session: Session = Depends(get_session)
) -> dict[str, Any]:
    project = services.get_demo_project(session)
    dataset = services.create_dataset(
        session,
        project.id,
        name=payload.name,
        description=payload.description,
        cases=[case.model_dump() for case in payload.cases],
    )
    return ok(serializers.dataset_dict(dataset, with_cases=True), message="created")


@router.get("/api/datasets")
def list_datasets(session: Session = Depends(get_session)) -> dict[str, Any]:
    project = services.get_demo_project(session)
    datasets = services.list_datasets(session, project.id)
    return ok(
        {
            "items": [serializers.dataset_dict(dataset) for dataset in datasets],
            "count": len(datasets),
        }
    )


@router.get("/api/datasets/{dataset_id}")
def get_dataset(dataset_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    dataset = services.get_dataset(session, dataset_id)
    return ok(serializers.dataset_dict(dataset, with_cases=True))


@router.post("/api/datasets/{dataset_id}/cases")
def add_cases(
    dataset_id: int,
    payload: DatasetCasesIn,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    result = services.add_dataset_cases(
        session, dataset_id, [case.model_dump() for case in payload.cases]
    )
    dataset = services.get_dataset(session, dataset_id)
    return ok(
        {
            "added": result["added"],
            "total": result["total"],
            "dataset": serializers.dataset_dict(dataset),
        },
        message="created",
    )
