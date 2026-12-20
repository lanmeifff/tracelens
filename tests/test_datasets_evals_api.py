"""Dataset / Eval API 测试：数据集、评测执行、结果详情、run 对比。"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tracelens.demo.data import dataset_cases
from tracelens.demo.prompts import V1, V2
from tracelens.server.eval.engine import DEMO_METRICS

EVAL_CONFIG: dict[str, Any] = {
    "concurrency": 2,
    "timeout_s": 10,
    "retries": 1,
    "threshold": 0.8,
    "judge": "mock",
    "metrics": DEMO_METRICS,
}

CASES = [dataset_cases()[index] for index in (12, 17, 29)]


def create_dataset(client: TestClient, name: str = "tiny-tickets") -> dict[str, Any]:
    response = client.post(
        "/api/datasets",
        json={"name": name, "description": "3 条用例", "cases": CASES},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_create_and_list_dataset(client: TestClient) -> None:
    dataset = create_dataset(client)
    assert dataset["case_count"] == 3
    assert len(dataset["cases"]) == 3
    listing = client.get("/api/datasets").json()["data"]
    assert listing["count"] == 1
    assert client.get(f"/api/datasets/{dataset['id']}").status_code == 200


def test_add_dataset_cases(client: TestClient) -> None:
    dataset = create_dataset(client)
    response = client.post(
        f"/api/datasets/{dataset['id']}/cases",
        json={"cases": [{"input": {"ticket": "发票怎么开？"}, "expected": {"category": "其他"}}]},
    )
    data = response.json()["data"]
    assert data["added"] == 1
    assert data["total"] == 4


def test_duplicate_dataset_conflicts(client: TestClient) -> None:
    create_dataset(client)
    response = client.post(
        "/api/datasets", json={"name": "tiny-tickets", "description": "", "cases": []}
    )
    assert response.status_code == 409


def test_eval_run_and_detail(client: TestClient) -> None:
    dataset = create_dataset(client)
    prompt = client.post(
        "/api/prompts",
        json={"name": "support-triage", "content": V1},
    ).json()["data"]
    client.post(
        f"/api/prompts/{prompt['id']}/versions", json={"content": V2, "notes": "v2"}
    )

    response = client.post(
        "/api/evals",
        json={
            "dataset_id": dataset["id"],
            "prompt_id": prompt["id"],
            "version": 2,
            "provider": "mock",
            "config": EVAL_CONFIG,
        },
    )
    assert response.status_code == 200, response.text
    run = response.json()["data"]
    assert run["status"] == "completed"
    assert run["total_cases"] == 3
    assert run["pass_rate"] == 1.0
    assert run["passed_cases"] == 3
    assert run["p95_latency_ms"] >= 0
    assert run["total_cost_usd"] > 0

    detail = client.get(f"/api/evals/{run['id']}").json()["data"]
    assert len(detail["results"]) == 3
    assert detail["failed"] == []
    assert set(detail["metric_stats"]) == {"json_valid", "json_fields", "llm_judge"}

    listing = client.get("/api/evals").json()["data"]
    assert listing["count"] == 1


def test_v1_vs_v2_compare(client: TestClient) -> None:
    dataset = create_dataset(client)
    prompt = client.post(
        "/api/prompts", json={"name": "support-triage", "content": V1}
    ).json()["data"]
    client.post(
        f"/api/prompts/{prompt['id']}/versions", json={"content": V2, "notes": "v2"}
    )
    base = client.post(
        "/api/evals",
        json={
            "dataset_id": dataset["id"],
            "prompt_id": prompt["id"],
            "version": 1,
            "provider": "mock",
            "config": EVAL_CONFIG,
        },
    ).json()["data"]
    candidate = client.post(
        "/api/evals",
        json={
            "dataset_id": dataset["id"],
            "prompt_id": prompt["id"],
            "version": 2,
            "provider": "mock",
            "config": EVAL_CONFIG,
        },
    ).json()["data"]

    comparison = client.get(
        f"/api/evals/compare?base={base['id']}&cand={candidate['id']}"
    ).json()["data"]
    assert comparison["base"]["id"] == base["id"]
    assert comparison["candidate"]["id"] == candidate["id"]
    assert comparison["pass_rate_delta"] == 1.0
    assert comparison["counts"]["improved"] == 3
    assert comparison["counts"]["degraded"] == 0
    assert comparison["improved"][0]["cand_passed"] is True
    assert comparison["improved"][0]["base_passed"] is False


def test_eval_validation_errors(client: TestClient) -> None:
    missing = client.post("/api/evals", json={"provider": "mock"})
    assert missing.status_code == 400
    assert missing.json()["code"] == 400
    assert client.get("/api/evals/999").status_code == 404