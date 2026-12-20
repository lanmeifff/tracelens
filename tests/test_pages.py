"""页面冒烟测试：空状态友好 + seed 后 7 个页面真实可用。"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from tracelens.server.models import Trace


def test_empty_state_pages(client: TestClient) -> None:
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert "还没有数据" in dashboard.text

    traces = client.get("/traces")
    assert traces.status_code == 200
    assert "还没有 trace" in traces.text

    evals = client.get("/evals")
    assert evals.status_code == 200
    assert "还没有评测 run" in evals.text

    prompts = client.get("/prompts")
    assert prompts.status_code == 200
    assert "还没有 Prompt 模板" in prompts.text

    compare = client.get("/compare")
    assert compare.status_code == 200
    assert "需要至少两次完成的评测" in compare.text


def test_seeded_pages(client: TestClient, seeded, session) -> None:
    trace_id = session.scalar(select(Trace.id).order_by(Trace.id).limit(1))

    checks = {
        "/": "最近 Trace",
        "/traces": "搜索 trace",
        f"/traces/{trace_id}": "Span 瀑布流",
        "/evals": "Run 列表",
        "/evals/1": "指标通过率",
        "/compare": "Run 对比",
        "/prompts": "Unified diff",
    }
    for path, marker in checks.items():
        response = client.get(path)
        assert response.status_code == 200, path
        assert marker in response.text, path
        assert "TraceLens" in response.text

    assert "/static/app.css" in client.get("/").text
    assert client.get("/static/app.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_trace_detail_page_has_waterfall(client: TestClient, seeded, session) -> None:
    trace = session.scalar(select(Trace).order_by(Trace.id).limit(1))
    response = client.get(f"/traces/{trace.id}")
    assert response.status_code == 200
    assert "wf-bar" in response.text
    assert "support_agent.answer" in response.text


def test_unknown_trace_page_returns_404(client: TestClient, seeded) -> None:
    response = client.get("/traces/not-a-real-trace")
    assert response.status_code == 404
    assert "404" in response.text