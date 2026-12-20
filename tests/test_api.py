"""Collector / Trace API 测试：鉴权、幂等、列表筛选、详情、统一响应结构。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.utils import make_trace


def _headers(settings) -> dict[str, str]:
    return {"X-API-Key": settings.api_key}


def test_health(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 0
    assert body["data"]["status"] == "ok"
    assert body["data"]["provider"] == "mock"
    assert body["data"]["simulated"] is True


def test_ingest_requires_api_key(client: TestClient) -> None:
    response = client.post("/v1/traces", json={"traces": [make_trace()]})
    assert response.status_code == 401
    body = response.json()
    assert body["code"] == 401
    assert body["data"] is None


def test_ingest_wrong_api_key(client: TestClient) -> None:
    response = client.post(
        "/v1/traces", json={"traces": [make_trace()]}, headers={"X-API-Key": "wrong"}
    )
    assert response.status_code == 401


def test_ingest_and_idempotent(client: TestClient, settings) -> None:
    payload = make_trace()
    first = client.post(
        "/v1/traces", json={"traces": [payload]}, headers=_headers(settings)
    )
    assert first.status_code == 200
    assert first.json()["data"] == {"accepted": 1, "ignored": 0}

    second = client.post(
        "/v1/traces", json={"traces": [payload]}, headers=_headers(settings)
    )
    assert second.json()["data"] == {"accepted": 0, "ignored": 1}


def test_list_and_detail(client: TestClient, settings) -> None:
    payload = make_trace(ticket="退款流程太慢")
    client.post("/v1/traces", json={"traces": [payload]}, headers=_headers(settings))

    listing = client.get("/api/traces").json()["data"]
    assert listing["count"] == 1
    item = listing["items"][0]
    assert item["id"] == payload["id"]
    assert item["span_count"] == 3
    assert item["status"] == "ok"

    detail = client.get(f"/api/traces/{payload['id']}").json()["data"]
    assert len(detail["spans"]) == 3
    assert len(detail["waterfall"]) == 3
    assert detail["waterfall"][0]["depth"] == 0
    assert detail["waterfall"][1]["depth"] == 1
    assert detail["waterfall"][2]["depth"] == 1
    assert detail["input"]


def test_list_filters(client: TestClient, settings) -> None:
    ok_trace = make_trace(name="ok-trace", ticket="物流进度")
    error_trace = make_trace(name="error-trace", status="error", ticket="账号被盗")
    client.post(
        "/v1/traces",
        json={"traces": [ok_trace, error_trace]},
        headers=_headers(settings),
    )
    assert client.get("/api/traces?status=error").json()["data"]["count"] == 1
    assert client.get("/api/traces?q=账号").json()["data"]["count"] == 1
    assert client.get("/api/traces?q=不存在的关键词").json()["data"]["count"] == 0


def test_trace_not_found(client: TestClient) -> None:
    response = client.get("/api/traces/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == 404
    assert body["message"]


def test_batch_ingest_multiple(client: TestClient, settings) -> None:
    traces = [make_trace(ticket=f"ticket-{index}") for index in range(4)]
    response = client.post(
        "/v1/traces", json={"traces": traces}, headers=_headers(settings)
    )
    assert response.json()["data"]["accepted"] == 4
    assert client.get("/api/traces").json()["data"]["count"] == 4