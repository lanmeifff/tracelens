"""LLM-as-judge：MockJudge 离线、确定性；LLMJudge 调真实 provider 打分。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

JUDGE_RUBRIC = """你是严格、客观的 LLM 应用评测员。请依据评分标准给「模型输出」打分。

评分标准：
1. 是否正确覆盖参考要点（信息准确、不遗漏关键字段）；
2. 是否存在与参考要点矛盾的错误；
3. 是否简洁、格式符合要求（如要求 JSON 则必须是可解析 JSON）。
分数范围 0~1：1 表示完全满足，0 表示完全错误。

只输出 JSON，格式：{"score": <0~1 的数字>, "reason": "<一句话理由>"}"""


@dataclass(frozen=True)
class JudgeResult:
    score: float
    reason: str


def _flatten_keypoints(expected: Any) -> list[str]:
    keypoints: list[str] = []
    if isinstance(expected, dict):
        for value in expected.values():
            keypoints.extend(_flatten_keypoints(value))
    elif isinstance(expected, (list, tuple)):
        for value in expected:
            keypoints.extend(_flatten_keypoints(value))
    elif expected is not None:
        text = str(expected).strip()
        if text:
            keypoints.append(text)
    # 去重并保留顺序
    seen: set[str] = set()
    unique: list[str] = []
    for item in keypoints:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


class MockJudge:
    """基于 expected 关键点覆盖率的离线 judge：可复现、无需网络。"""

    name = "mock"

    def score(self, *, expected: Any, actual: str) -> JudgeResult:
        keypoints = _flatten_keypoints(expected)
        if not keypoints:
            return JudgeResult(0.0, "缺少评分要点，无法判断")
        matched = [point for point in keypoints if point in actual]
        score = len(matched) / len(keypoints)
        missed = [point for point in keypoints if point not in actual]
        reason = f"关键点覆盖 {len(matched)}/{len(keypoints)}"
        if missed:
            reason += "；缺失：" + "、".join(missed)
        return JudgeResult(round(score, 4), reason)


def build_judge_prompt(expected: Any, actual: str) -> str:
    expected_text = (
        json.dumps(expected, ensure_ascii=False) if not isinstance(expected, str) else expected
    )
    return (
        f"{JUDGE_RUBRIC}\n\n"
        f"参考要点：\n{expected_text}\n\n"
        f"模型输出：\n{actual}\n\n"
        "请给出 JSON 评分："
    )


class LLMJudge:
    """用真实模型（OpenAI 兼容接口）做 judge，必须携带 rubric prompt。"""

    name = "llm"

    def __init__(self, provider: Any) -> None:
        self.provider = provider

    def score(self, *, expected: Any, actual: str) -> JudgeResult:
        prompt = build_judge_prompt(expected, actual)
        try:
            response = self.provider.complete([{"role": "user", "content": prompt}])
        except Exception as exc:
            return JudgeResult(0.0, f"judge 调用失败：{type(exc).__name__}: {exc}")
        text = str(response.text or "").strip()
        score, reason = _parse_score(text)
        if score is None:
            return JudgeResult(0.0, f"judge 输出无法解析：{text[:200]}")
        return JudgeResult(score, reason)


def _parse_score(text: str) -> tuple[float | None, str]:
    cleaned = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.DOTALL)
    if fenced:
        cleaned = fenced.group(1).strip()
    try:
        payload = json.loads(cleaned)
    except (json.JSONDecodeError, TypeError):
        payload = None
    if isinstance(payload, dict) and "score" in payload:
        try:
            score = float(payload["score"])
        except (TypeError, ValueError):
            return None, ""
        return max(0.0, min(1.0, score)), str(payload.get("reason", ""))
    number = re.search(r"\b(?:0(?:\.\d+)?|1(?:\.0+)?)\b", cleaned)
    if number:
        return float(number.group()), cleaned[:200]
    return None, ""


def build_judge(name: str, provider: Any = None) -> Any:
    """根据配置创建 judge；mock 模式完全离线。"""
    normalized = (name or "mock").strip().lower()
    if normalized in {"mock", "simulated", ""}:
        return MockJudge()
    if normalized in {"llm", "provider", "openai"}:
        if provider is None:
            raise ValueError("llm judge 需要 provider")
        return LLMJudge(provider)
    raise ValueError(f"未知 judge 类型：{name}")
