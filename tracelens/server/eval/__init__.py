"""评测引擎子包。"""

from tracelens.server.eval.engine import (
    CaseOutcome,
    CaseSpec,
    EvalConfig,
    EvalEngine,
    EvalSummary,
    PromptRenderError,
    render_prompt,
)
from tracelens.server.eval.judge import JudgeResult, LLMJudge, MockJudge, build_judge
from tracelens.server.eval.metrics import METRICS, evaluate_metrics
from tracelens.server.eval.providers import (
    LLMResult,
    MockProvider,
    OpenAICompatProvider,
    build_provider,
)

__all__ = [
    "METRICS",
    "CaseOutcome",
    "CaseSpec",
    "EvalConfig",
    "EvalEngine",
    "EvalSummary",
    "JudgeResult",
    "LLMJudge",
    "LLMResult",
    "MockJudge",
    "MockProvider",
    "OpenAICompatProvider",
    "PromptRenderError",
    "build_judge",
    "build_provider",
    "evaluate_metrics",
    "render_prompt",
]
