"""Judge 单元测试（全部离线）。"""

from __future__ import annotations

from tracelens.server.eval.judge import (
    JUDGE_RUBRIC,
    LLMJudge,
    MockJudge,
    build_judge,
    build_judge_prompt,
)
from tracelens.server.eval.providers import LLMResult


def test_mock_judge_full_coverage() -> None:
    result = MockJudge().score(
        expected={"category": "退款", "priority": "P1"},
        actual='{"category": "退款", "priority": "P1"}',
    )
    assert result.score == 1.0
    assert "2/2" in result.reason


def test_mock_judge_partial_coverage() -> None:
    result = MockJudge().score(
        expected={"category": "退款", "priority": "P1"},
        actual='{"category": "物流", "priority": "P1"}',
    )
    assert result.score == 0.5
    assert "退款" in result.reason


def test_build_judge_prompt_contains_rubric() -> None:
    prompt = build_judge_prompt({"a": 1}, "output")
    assert JUDGE_RUBRIC in prompt
    assert "output" in prompt


class FakeJudgeProvider:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls = 0

    def complete(self, messages, **kwargs) -> LLMResult:  # noqa: ANN001
        self.calls += 1
        assert "评分标准" in messages[0]["content"]
        return LLMResult(text=self.text)


def test_llm_judge_parses_json() -> None:
    judge = LLMJudge(FakeJudgeProvider('{"score": 0.75, "reason": "基本正确"}'))
    result = judge.score(expected={"a": 1}, actual="a=1")
    assert result.score == 0.75
    assert result.reason == "基本正确"


def test_llm_judge_parses_fenced_json() -> None:
    judge = LLMJudge(FakeJudgeProvider('```json\n{"score": 1, "reason": "ok"}\n```'))
    result = judge.score(expected="x", actual="x")
    assert result.score == 1.0


def test_llm_judge_invalid_output_scores_zero() -> None:
    judge = LLMJudge(FakeJudgeProvider("完全无法解析"))
    result = judge.score(expected="x", actual="x")
    assert result.score == 0.0
    assert "无法解析" in result.reason


def test_build_judge_variants() -> None:
    assert isinstance(build_judge("mock"), MockJudge)
    assert isinstance(build_judge("llm", FakeJudgeProvider("{}")), LLMJudge)
    try:
        build_judge("unknown")
    except ValueError as exc:
        assert "未知 judge" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValueError")