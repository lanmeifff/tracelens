"""指标函数单元测试。"""

from __future__ import annotations

from tracelens.server.eval.judge import MockJudge
from tracelens.server.eval.metrics import (
    METRICS,
    contains,
    evaluate_metrics,
    exact_match,
    json_fields,
    json_valid,
    numeric_tolerance,
    regex,
)


def test_metrics_registered() -> None:
    assert set(METRICS) == {
        "exact_match",
        "contains",
        "regex",
        "json_valid",
        "json_fields",
        "numeric_tolerance",
        "llm_judge",
    }


def test_exact_match_normalizes() -> None:
    score, _ = exact_match("  退款。 ", "退款")
    assert score == 1.0
    score, detail = exact_match("物流", "退款")
    assert score == 0.0
    assert "不一致" in detail


def test_exact_match_structured() -> None:
    expected = {"category": "退款"}
    assert exact_match('{"category":"退款"}', expected)[0] == 1.0


def test_contains() -> None:
    assert contains("客户要求退款处理", "退款")[0] == 1.0
    assert contains("客户咨询物流进度", "退款")[0] == 0.0
    assert contains("退款 物流", ["退款", "物流"])[0] == 1.0


def test_regex() -> None:
    assert regex("P1", None, patterns=[r"P[012]"])[0] == 1.0
    assert regex("P9", None, patterns=[r"P[012]"])[0] == 0.0
    assert regex("x", None, patterns=[])[0] == 0.0


def test_json_valid() -> None:
    assert json_valid('{"a": 1}')[0] == 1.0
    assert json_valid("not json")[0] == 0.0
    assert json_valid("")[0] == 0.0


def test_json_fields_partial_score() -> None:
    expected = {"category": "退款", "priority": "P1"}
    score, detail = json_fields('{"category": "退款", "priority": "P2"}', expected)
    assert score == 0.5
    assert "priority" in detail
    score, _ = json_fields('{"category": "退款", "priority": "P1"}', {"category": "退款"})
    assert score == 1.0


def test_json_fields_errors() -> None:
    assert json_fields("bad json", {"a": 1})[0] == 0.0
    assert json_fields('["a"]', {"a": 1})[0] == 0.0
    assert json_fields('{"a": 1}', "not-dict")[0] == 0.0


def test_numeric_tolerance() -> None:
    assert numeric_tolerance("10.005", 10.0, tolerance=0.01)[0] == 1.0
    assert numeric_tolerance("10.5", 10.0, tolerance=0.01)[0] == 0.0
    assert numeric_tolerance('{"score": 3.14}', 3.14, key="score")[0] == 1.0
    assert numeric_tolerance("no number", 1)[0] == 0.0


def test_llm_judge_with_mock_judge() -> None:
    expected = {"category": "退款", "priority": "P1"}
    score, detail = METRICS["llm_judge"](
        '{"category": "退款", "priority": "P1"}', expected, judge=MockJudge()
    )
    assert score == 1.0
    assert "关键点覆盖" in detail


def test_evaluate_metrics_weighted_average() -> None:
    configs = [
        {"name": "json_valid", "weight": 1},
        {"name": "json_fields", "weight": 2, "fields": ["category"]},
    ]
    expected = {"category": "退款"}
    details, total = evaluate_metrics('{"category": "退款"}', expected, configs, threshold=0.8)
    assert len(details) == 2
    assert total == 1.0
    assert all(item["passed"] for item in details)

    details, total = evaluate_metrics("free text", expected, configs, threshold=0.8)
    assert total == 0.0
    assert not any(item["passed"] for item in details)


def test_unknown_metric_scores_zero() -> None:
    details, total = evaluate_metrics("x", "x", [{"name": "nope"}])
    assert details[0]["score"] == 0.0
    assert total == 0.0