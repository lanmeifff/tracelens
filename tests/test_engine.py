"""评测引擎测试：并发、超时、重试、聚合、渲染失败。"""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from tracelens.server.eval.engine import (
    CaseOutcome,
    CaseSpec,
    EvalConfig,
    EvalEngine,
    PromptRenderError,
    extract_variables,
    percentile,
    render_prompt,
    summarize,
)
from tracelens.server.eval.providers import LLMResult


class EchoProvider:
    name = "echo"

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> LLMResult:
        return LLMResult(text="OK", cost_usd=0.001, prompt_tokens=3, completion_tokens=1)


class SlowProvider:
    name = "slow"

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> LLMResult:
        time.sleep(0.6)
        return LLMResult(text="OK")


class FlakyProvider:
    name = "flaky"

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> LLMResult:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("temporary failure")
        return LLMResult(text="OK")


class TrackingProvider:
    name = "tracking"

    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()

    def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> LLMResult:
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        time.sleep(0.08)
        with self.lock:
            self.active -= 1
        return LLMResult(text="OK")


def simple_config(**overrides: Any) -> EvalConfig:
    data = {
        "concurrency": 2,
        "timeout_s": 5,
        "retries": 0,
        "threshold": 0.5,
        "judge": "mock",
        "metrics": [{"name": "exact_match", "weight": 1}],
    }
    data.update(overrides)
    return EvalConfig.from_dict(data)


def test_render_prompt_and_variables() -> None:
    content = "工单原文：\n{{ticket}}\n客户等级：{{level}}"
    assert extract_variables(content) == ["ticket", "level"]
    rendered = render_prompt(content, {"ticket": "退款", "level": "VIP"})
    assert "退款" in rendered
    assert "VIP" in rendered
    with pytest.raises(PromptRenderError):
        render_prompt("{{missing}}", {})


def test_basic_run_passes_cases() -> None:
    cases = [CaseSpec(case_id=1, input={"q": "a"}, expected="OK")]
    summary = EvalEngine(EchoProvider(), simple_config()).run(cases, "{{q}}")
    assert summary.total_cases == 1
    assert summary.passed_cases == 1
    assert summary.pass_rate == 1.0
    assert summary.outcomes[0].attempts == 1
    assert summary.outcomes[0].cost_usd == 0.001


def test_render_failure_is_recorded_per_case() -> None:
    cases = [CaseSpec(case_id=7, input={}, expected="OK")]
    summary = EvalEngine(EchoProvider(), simple_config()).run(cases, "{{ticket}}")
    outcome = summary.outcomes[0]
    assert outcome.passed is False
    assert outcome.error is not None and "渲染失败" in outcome.error
    assert summary.failed_cases


def test_retry_succeeds_on_second_attempt() -> None:
    provider = FlakyProvider()
    cases = [CaseSpec(case_id=1, input={"q": "a"}, expected="OK")]
    summary = EvalEngine(provider, simple_config(retries=1)).run(cases, "{{q}}")
    outcome = summary.outcomes[0]
    assert outcome.passed is True
    assert outcome.attempts == 2
    assert provider.calls == 2


def test_timeout_marks_case_failed_without_blocking() -> None:
    cases = [CaseSpec(case_id=1, input={"q": "a"}, expected="OK")]
    started = time.perf_counter()
    summary = EvalEngine(SlowProvider(), simple_config(timeout_s=0.15)).run(cases, "{{q}}")
    elapsed = time.perf_counter() - started
    outcome = summary.outcomes[0]
    assert outcome.passed is False
    assert outcome.error is not None and "timeout" in outcome.error
    assert elapsed < 1.0


def test_concurrency_is_limited() -> None:
    provider = TrackingProvider()
    cases = [CaseSpec(case_id=index, input={"q": "a"}, expected="OK") for index in range(6)]
    summary = EvalEngine(provider, simple_config(concurrency=2)).run(cases, "{{q}}")
    assert summary.passed_cases == 6
    assert 2 <= provider.max_active <= 2


def test_summarize_aggregates_p95_and_metric_stats() -> None:
    outcomes = [
        CaseOutcome(case_id=1, passed=True, score=1.0, latency_ms=10, cost_usd=0.01,
                    metrics=[{"name": "exact_match", "score": 1.0, "passed": True, "detail": ""}]),
        CaseOutcome(case_id=2, passed=False, score=0.0, latency_ms=20, cost_usd=0.02,
                    metrics=[{"name": "exact_match", "score": 0.0, "passed": False, "detail": ""}]),
        CaseOutcome(case_id=3, passed=True, score=1.0, latency_ms=30, cost_usd=0.03,
                    metrics=[{"name": "exact_match", "score": 1.0, "passed": True, "detail": ""}]),
        CaseOutcome(case_id=4, passed=True, score=1.0, latency_ms=40, cost_usd=0.04,
                    metrics=[{"name": "exact_match", "score": 1.0, "passed": True, "detail": ""}]),
        CaseOutcome(case_id=5, passed=True, score=1.0, latency_ms=100, cost_usd=0.05,
                    metrics=[{"name": "exact_match", "score": 1.0, "passed": True, "detail": ""}]),
    ]
    summary = summarize(outcomes)
    assert summary.total_cases == 5
    assert summary.passed_cases == 4
    assert summary.pass_rate == 0.8
    assert summary.p95_latency_ms == 100.0
    assert summary.avg_latency_ms == 40.0
    assert round(summary.total_cost_usd, 4) == 0.15
    assert summary.metric_stats["exact_match"]["metric_pass_rate"] == 0.8
    assert len(summary.failed_cases) == 1


def test_percentile_edges() -> None:
    assert percentile([], 0.95) == 0.0
    assert percentile([10, 20, 30], 0.5) == 20.0
    assert percentile([5], 0.95) == 5.0