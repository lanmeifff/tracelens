"""Prompt API 测试：模板、版本、激活、diff、冲突。"""

from __future__ import annotations

from fastapi.testclient import TestClient


def create_prompt(client: TestClient, **overrides):
    payload = {
        "name": "support-triage",
        "description": "客服工单抽取",
        "content": "请处理：\n{{ticket}}",
    }
    payload.update(overrides)
    return client.post("/api/prompts", json=payload)


def test_create_prompt_with_initial_version(client: TestClient) -> None:
    response = create_prompt(client)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["name"] == "support-triage"
    assert data["version_count"] == 1
    assert data["active_version"] == 1
    assert data["versions"][0]["variables"] == ["ticket"]


def test_add_and_activate_version(client: TestClient) -> None:
    prompt_id = create_prompt(client).json()["data"]["id"]
    added = client.post(
        f"/api/prompts/{prompt_id}/versions",
        json={"content": "v2 内容 {{ticket}}", "notes": "add schema"},
    ).json()["data"]
    assert added["version"] == 2
    assert added["is_active"] is False

    activated = client.post(
        f"/api/prompts/{prompt_id}/activate", json={"version": 2}
    ).json()["data"]
    assert activated["is_active"] is True

    detail = client.get(f"/api/prompts/{prompt_id}").json()["data"]
    assert detail["active_version"] == 2
    assert detail["versions"][0]["is_active"] is False
    assert detail["versions"][1]["is_active"] is True


def test_prompt_detail_contains_unified_diff(client: TestClient) -> None:
    prompt_id = create_prompt(client).json()["data"]["id"]
    client.post(
        f"/api/prompts/{prompt_id}/versions",
        json={"content": "v2 内容 {{ticket}}", "notes": "new"},
    )
    detail = client.get(f"/api/prompts/{prompt_id}").json()["data"]
    diff = detail["diff"]
    assert diff["base"]["version"] == 1
    assert diff["candidate"]["version"] == 2
    kinds = {line["kind"] for line in diff["lines"]}
    assert "add" in kinds and "remove" in kinds


def test_duplicate_prompt_name_conflicts(client: TestClient) -> None:
    assert create_prompt(client).status_code == 200
    response = create_prompt(client)
    assert response.status_code == 409
    assert response.json()["code"] == 409


def test_missing_prompt_returns_404(client: TestClient) -> None:
    assert client.get("/api/prompts/999").status_code == 404
    assert (
        client.post("/api/prompts/999/versions", json={"content": "x"}).status_code == 404
    )