"""Seed 数据正确性测试：数量、幂等、v1 < v2 < v3 的真实通过率。"""

from __future__ import annotations

from tracelens.demo.seed import seed_demo


def test_seed_creates_expected_volume(seeded, session) -> None:
    assert seeded["dataset_cases"] == 36
    assert seeded["prompts"] == 3
    assert seeded["traces"] == 24
    assert len(seeded["eval_runs"]) == 3


def test_seed_pass_rates_are_ordered(seeded, session) -> None:
    rates = {
        run["version"]: run["pass_rate"] for run in seeded["eval_runs"]
    }
    assert rates[1] < rates[2] < rates[3]
    assert rates[1] == 0.0
    assert 0.5 <= rates[2] < 0.85
    assert rates[3] >= 0.9


def test_seed_is_idempotent(seeded, session, settings) -> None:
    again = seed_demo(session, settings)
    assert again["traces"] == 24
    assert len(again["eval_runs"]) == 3
    assert [run["id"] for run in again["eval_runs"]] == [
        run["id"] for run in seeded["eval_runs"]
    ]


def test_seed_eval_runs_have_metrics_and_results(seeded, session) -> None:
    from tracelens.server import models, serializers

    run = session.get(models.EvalRun, seeded["eval_runs"][2]["id"])
    assert run is not None
    assert run.status == "completed"
    assert run.total_cases == 36
    assert run.p95_latency_ms > 0
    assert run.total_cost_usd > 0
    config = serializers.loads(run.config_json, {})
    metric_names = [metric["name"] for metric in config["metrics"]]
    assert metric_names == ["json_valid", "json_fields", "llm_judge"]
    assert len(run.results) == 36
    assert all(result.metrics_json for result in run.results)


def test_seed_traces_have_span_trees(seeded, session) -> None:
    from tracelens.server import services

    project = services.get_demo_project(session)
    traces = services.list_traces(session, project.id, limit=100)
    assert len(traces) == 24
    error_traces = [trace for trace in traces if trace.status == "error"]
    assert len(error_traces) == 2
    for trace in traces:
        assert len(trace.spans) == 3
    detail = services.get_trace_detail(session, error_traces[0].id)
    assert detail["status"] == "error"