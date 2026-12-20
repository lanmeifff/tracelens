"""评测指标：可注册的指标函数集合。

每个指标返回 (score: 0~1 的浮点数, detail: 说明)。case 的最终得分是各指标
score 的加权平均，`passed` 由加权平均 >= 阈值决定；每指标明细会落库。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

MetricFn = Callable[..., tuple[float, str]]
METRICS: dict[str, MetricFn] = {}


def register(name: str) -> Callable[[MetricFn], MetricFn]:
    def decorator(fn: MetricFn) -> MetricFn:
        METRICS[name] = fn
        return fn

    return decorator


def normalize_text(value: Any) -> str:
    """归一化：小写、去空白与标点（保留中英文数字）。"""
    text = (
        value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    )
    return "".join(char for char in text.lower() if char.isalnum())


@register("exact_match")
def exact_match(output: Any, expected: Any, **_options: Any) -> tuple[float, str]:
    left, right = normalize_text(output or ""), normalize_text(expected)
    if left == right:
        return 1.0, "完全匹配"
    return 0.0, "输出与预期不一致"


@register("contains")
def contains(output: Any, expected: Any, **_options: Any) -> tuple[float, str]:
    phrases = expected if isinstance(expected, list) else [expected]
    phrases = [str(item) for item in phrases if item is not None]
    if not phrases:
        return 0.0, "expected 为空"
    text = normalize_text(output or "")
    matched = [phrase for phrase in phrases if normalize_text(phrase) in text]
    return len(matched) / len(phrases), f"命中 {len(matched)}/{len(phrases)} 个关键片段"


@register("regex")
def regex(
    output: Any, expected: Any, *, patterns: list[str] | None = None, **_options: Any
) -> tuple[float, str]:
    candidates = patterns or ([expected] if isinstance(expected, str) else [])
    candidates = [str(pattern) for pattern in candidates if pattern]
    if not candidates:
        return 0.0, "未提供正则表达式"
    text = str(output or "")
    matched = [pattern for pattern in candidates if re.search(pattern, text)]
    return len(matched) / len(candidates), f"命中 {len(matched)}/{len(candidates)} 条正则"


@register("json_valid")
def json_valid(output: Any, _expected: Any = None, **_options: Any) -> tuple[float, str]:
    try:
        json.loads(str(output or "").strip())
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        return 0.0, f"不是合法 JSON：{exc}"
    return 1.0, "合法 JSON"


def _field_equal(actual: Any, expected: Any) -> bool:
    if isinstance(expected, (dict, list)):
        return actual == expected
    return str(actual).strip() == str(expected).strip()


@register("json_fields")
def json_fields(
    output: Any,
    expected: Any,
    *,
    fields: list[str] | None = None,
    **_options: Any,
) -> tuple[float, str]:
    if not isinstance(expected, dict):
        return 0.0, "expected 必须是 dict"
    try:
        parsed = json.loads(str(output or "").strip())
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        return 0.0, f"无法解析输出 JSON：{exc}"
    if not isinstance(parsed, dict):
        return 0.0, "输出 JSON 不是对象"
    keys = fields or list(expected.keys())
    keys = [key for key in keys if key in expected]
    if not keys:
        return 0.0, "没有可比较字段"
    matched = 0
    mismatches: list[str] = []
    for key in keys:
        if _field_equal(parsed.get(key), expected[key]):
            matched += 1
        else:
            mismatches.append(f"{key}: 期望 {expected[key]!r} / 实际 {parsed.get(key)!r}")
    detail = "全部字段匹配" if not mismatches else "; ".join(mismatches)
    return matched / len(keys), detail


@register("numeric_tolerance")
def numeric_tolerance(
    output: Any,
    expected: Any,
    *,
    tolerance: float = 1e-6,
    key: str | None = None,
    **_options: Any,
) -> tuple[float, str]:
    if not isinstance(expected, (int, float)) or isinstance(expected, bool):
        return 0.0, "expected 必须是数字"
    actual: Any = None
    if key:
        try:
            actual = json.loads(str(output or "").strip()).get(key)
        except (json.JSONDecodeError, AttributeError, TypeError):
            actual = None
    else:
        try:
            actual = float(str(output).strip())
        except (TypeError, ValueError):
            found = re.search(r"-?\d+(?:\.\d+)?", str(output or ""))
            actual = float(found.group()) if found else None
    if actual is None:
        return 0.0, "输出中没有可解析的数字"
    try:
        difference = abs(float(actual) - float(expected))
    except (TypeError, ValueError):
        return 0.0, "输出数字无法比较"
    if difference <= tolerance:
        return 1.0, f"误差 {difference:g} ≤ 容差 {tolerance:g}"
    return 0.0, f"误差 {difference:g} > 容差 {tolerance:g}"


@register("llm_judge")
def llm_judge(
    output: Any,
    expected: Any,
    *,
    judge: Any = None,
    **_options: Any,
) -> tuple[float, str]:
    if judge is None:
        return 0.0, "未配置 judge"
    result = judge.score(expected=expected, actual=str(output or ""))
    return float(max(0.0, min(1.0, result.score))), str(result.reason)


def evaluate_metrics(
    output: Any,
    expected: Any,
    configs: list[dict[str, Any]],
    *,
    judge: Any = None,
    threshold: float = 0.8,
) -> tuple[list[dict[str, Any]], float]:
    """执行指标列表，返回 (指标明细, 加权总分)。"""
    details: list[dict[str, Any]] = []
    weighted_sum = 0.0
    weight_total = 0.0
    for config in configs:
        name = str(config.get("name", ""))
        weight = float(config.get("weight", 1.0))
        options = {key: value for key, value in config.items() if key not in {"name", "weight"}}
        fn = METRICS.get(name)
        if fn is None:
            score, detail = 0.0, f"未知指标 {name}"
        else:
            try:
                score, detail = fn(output, expected, judge=judge, **options)
            except Exception as exc:  # 指标异常不中断整轮评测
                score, detail = 0.0, f"指标执行异常：{type(exc).__name__}: {exc}"
        details.append(
            {
                "name": name,
                "score": round(float(score), 4),
                "passed": float(score) >= threshold,
                "weight": weight,
                "detail": detail,
            }
        )
        weighted_sum += float(score) * weight
        weight_total += weight
    total = weighted_sum / weight_total if weight_total else 0.0
    return details, round(total, 4)
