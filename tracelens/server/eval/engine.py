"""评测引擎：并发执行、超时、重试、指标聚合。"""

from __future__ import annotations

import math
import re
import time
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass, field
from typing import Any

from tracelens.server.eval.metrics import evaluate_metrics
from tracelens.server.eval.providers import LLMResult

VARIABLE_PATTERN = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")

DEFAULT_METRICS: list[dict[str, Any]] = [{"name": "exact_match", "weight": 1.0}]
DEMO_METRICS: list[dict[str, Any]] = [
    {"name": "json_valid", "weight": 1.0},
    {"name": "json_fields", "weight": 2.0, "fields": ["category", "priority", "sentiment"]},
    {"name": "llm_judge", "weight": 1.0},
]


class PromptRenderError(ValueError):
    """prompt 变量缺失或无法渲染。"""


def extract_variables(content: str) -> list[str]:
    seen: list[str] = []
    for name in VARIABLE_PATTERN.findall(content):
        if name not in seen:
            seen.append(name)
    return seen


def render_prompt(content: str, inputs: dict[str, Any]) -> str:
    """用 case.input 渲染 ``{{var}}`` 占位符；缺失变量直接报错。"""
    variables = extract_variables(content)
    missing = [name for name in variables if name not in inputs]
    if missing:
        raise PromptRenderError(f"缺少变量：{', '.join(missing)}")
    rendered = VARIABLE_PATTERN.sub(lambda match: "{{" + match.group(1) + "}}", content)
    for name in variables:
        rendered = rendered.replace("{{" + name + "}}", str(inputs[name]))
    if "{{" in rendered:
        raise PromptRenderError("存在无法解析的变量占位符")
    return rendered


@dataclass(frozen=True)
class CaseSpec:
    """与 ORM 解耦的用例输入，便于单测引擎。"""

    case_id: int
    input: dict[str, Any]
    expected: Any = None


@dataclass
class CaseOutcome:
    case_id: int
    output: str = ""
    passed: bool = False
    score: float = 0.0
    latency_ms: int = 0
    cost_usd: float = 0.0
    error: str | None = None
    judge_reason: str | None = None
    metrics: list[dict[str, Any]] = field(default_factory=list)
    attempts: int = 0


@dataclass
class EvalSummary:
    outcomes: list[CaseOutcome]
    total_cases: int = 0
    passed_cases: int = 0
    pass_rate: float = 0.0
    avg_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    total_cost_usd: float = 0.0
    metric_stats: dict[str, dict[str, float]] = field(default_factory=dict)
    failed_cases: list[CaseOutcome] = field(default_factory=list)


@dataclass
class EvalConfig:
    concurrency: int = 4
    timeout_s: float = 30.0
    retries: int = 1
    threshold: float = 0.8
    judge: str = "mock"
    metrics: list[dict[str, Any]] = field(default_factory=lambda: list(DEFAULT_METRICS))

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> EvalConfig:
        data = data or {}
        metrics = data.get("metrics") or list(DEFAULT_METRICS)
        return cls(
            concurrency=max(1, int(data.get("concurrency", 4))),
            timeout_s=max(0.01, float(data.get("timeout_s", 30.0))),
            retries=max(0, int(data.get("retries", 1))),
            threshold=float(data.get("threshold", 0.8)),
            judge=str(data.get("judge", "mock")),
            metrics=[dict(item) for item in metrics],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "concurrency": self.concurrency,
            "timeout_s": self.timeout_s,
            "retries": self.retries,
            "threshold": self.threshold,
            "judge": self.judge,
            "metrics": self.metrics,
        }


def percentile(values: list[float], quantile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(quantile * len(ordered)) - 1)
    return float(ordered[min(index, len(ordered) - 1)])


class EvalEngine:
    """执行一次评测：线程池并发 + 信号量限流 + 单 case 超时。"""

    def __init__(
        self,
        provider: Any,
        config: EvalConfig,
        judge: Any = None,
    ) -> None:
        self.provider = provider
        self.config = config
        self.judge = judge

    def run(self, cases: list[CaseSpec], prompt_content: str) -> EvalSummary:
        outcomes: list[CaseOutcome | None] = [None] * len(cases)
        if not cases:
            return EvalSummary(outcomes=[])
        executor = ThreadPoolExecutor(
            max_workers=min(self.config.concurrency, len(cases)),
            thread_name_prefix="tracelens-eval",
        )
        futures: list[tuple[Future[CaseOutcome], int, float]] = []
        try:
            for index, case in enumerate(cases):
                future = executor.submit(self._execute_case, case, prompt_content)
                futures.append((future, index, time.monotonic() + self.config.timeout_s))
            for future, index, deadline in futures:
                remaining = max(0.0, deadline - time.monotonic())
                try:
                    outcomes[index] = future.result(timeout=remaining)
                except FuturesTimeoutError:
                    future.cancel()
                    outcomes[index] = CaseOutcome(
                        case_id=cases[index].case_id,
                        error=f"timeout: 超过 {self.config.timeout_s}s",
                    )
                except Exception as exc:  # 未预期异常也要落成结果
                    outcomes[index] = CaseOutcome(
                        case_id=cases[index].case_id,
                        error=f"{type(exc).__name__}: {exc}",
                    )
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
        final = [item for item in outcomes if item is not None]
        return summarize(final, pass_threshold=self.config.threshold)

    # --- 内部 -------------------------------------------------------------
    def _execute_case(self, case: CaseSpec, prompt_content: str) -> CaseOutcome:
        try:
            rendered = render_prompt(prompt_content, case.input)
        except PromptRenderError as exc:
            return CaseOutcome(case_id=case.case_id, error=f"prompt 渲染失败：{exc}")
        messages = [{"role": "user", "content": rendered}]
        last_error: str | None = None
        attempts = 0
        for attempt in range(self.config.retries + 1):
            attempts = attempt + 1
            started = time.perf_counter()
            try:
                result: LLMResult = self.provider.complete(messages, timeout=self.config.timeout_s)
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            latency_ms = int(round((time.perf_counter() - started) * 1000))
            details, score = evaluate_metrics(
                result.text,
                case.expected,
                self.config.metrics,
                judge=self.judge,
                threshold=self.config.threshold,
            )
            judge_reason = next(
                (item["detail"] for item in details if item["name"] == "llm_judge"), None
            )
            return CaseOutcome(
                case_id=case.case_id,
                output=result.text,
                passed=score >= self.config.threshold,
                score=score,
                latency_ms=latency_ms,
                cost_usd=float(result.cost_usd),
                error=None,
                judge_reason=judge_reason,
                metrics=details,
                attempts=attempts,
            )
        return CaseOutcome(
            case_id=case.case_id,
            error=f"provider 调用失败（重试 {self.config.retries} 次）：{last_error}",
            attempts=attempts,
        )


def summarize(outcomes: list[CaseOutcome], *, pass_threshold: float = 0.8) -> EvalSummary:
    total = len(outcomes)
    passed = sum(1 for item in outcomes if item.passed)
    latencies = [float(item.latency_ms) for item in outcomes if item.error is None]
    metric_names: list[str] = []
    for item in outcomes:
        for metric in item.metrics:
            if metric["name"] not in metric_names:
                metric_names.append(metric["name"])
    metric_stats: dict[str, dict[str, float]] = {}
    for name in metric_names:
        scores: list[float] = []
        pass_count = 0
        for item in outcomes:
            match = next((m for m in item.metrics if m["name"] == name), None)
            if match is None:
                continue
            scores.append(float(match["score"]))
            if float(match["score"]) >= pass_threshold:
                pass_count += 1
        metric_stats[name] = {
            "avg_score": round(sum(scores) / len(scores), 4) if scores else 0.0,
            "metric_pass_rate": round(pass_count / len(outcomes), 4) if outcomes else 0.0,
            "count": len(scores),
        }
    return EvalSummary(
        outcomes=outcomes,
        total_cases=total,
        passed_cases=passed,
        pass_rate=round(passed / total, 4) if total else 0.0,
        avg_latency_ms=round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        p95_latency_ms=round(percentile(latencies, 0.95), 2),
        total_cost_usd=round(sum(item.cost_usd for item in outcomes), 8),
        metric_stats=metric_stats,
        failed_cases=[item for item in outcomes if not item.passed],
    )
