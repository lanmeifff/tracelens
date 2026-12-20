"""pytest fixtures：每个测试使用独立临时 SQLite，完全离线。"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tracelens.server.config import Settings
from tracelens.server.main import create_app


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(
        db_url=f"sqlite:///{tmp_path / 'test.db'}",
        api_key="tl_test_key",
        provider="mock",
        mock_delay_ms=0,
    )


@pytest.fixture()
def app(settings: Settings):
    application = create_app(settings)
    yield application
    application.state.db.dispose()


@pytest.fixture()
def client(app) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def session(app) -> Iterator[Session]:
    db_session = app.state.db.session()
    try:
        yield db_session
    finally:
        db_session.close()


@pytest.fixture()
def seeded(app, settings, session):
    from tracelens.demo.seed import seed_demo

    return seed_demo(session, settings)