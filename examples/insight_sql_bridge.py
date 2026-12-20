"""把 InsightSQL 一次问答的 run 记录转换为 TraceLens span 并上报。

用法一（内置示例）：

    python examples/insight_sql_bridge.py --endpoint http://127.0.0.1:8000

用法二（导入你自己的 run 文件，JSON 为 list[dict] 或 {"runs": [...]}）：

    python examples/insight_sql_bridge.py --input my_runs.json

每条 run 至少包含 question，可选 sql / rows / latency_ms / error。
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

from tracelens import Tracer

SAMPLE_RUNS: list[dict[str, Any]] = [
    {
        "question": "上个月各渠道的销售额是多少？",
        "sql": "SELECT channel, SUM(amount) AS revenue FROM orders WHERE created_at >= "
        "'2026-11-01' GROUP BY channel ORDER BY revenue DESC",
        "rows": [
            {"channel": "线上", "revenue": 128400.0},
            {"channel": "门店", "revenue": 76300.0},
        ],
        "latency_ms": 420,
    },
    {
        "question": "复购率 TOP10 的用户有哪些？",
        "sql": "SELECT user_id, COUNT(*) AS orders FROM orders GROUP BY user_id "
        "ORDER BY orders DESC LIMIT 10",
        "rows": [{"user_id": 10023, "orders": 9}, {"user_id": 10088, "orders": 8}],
        "latency_ms": 610,
    },
    {
        "question": "为什么昨天订单量下降了 40%？",
        "error": "SQLValidationError: column order_cnt does not exist",
        "latency_ms": 180,
    },
]


def load_runs(path: str | None) -> list[dict[str, Any]]:
    if not path:
        return SAMPLE_RUNS
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        return list(payload.get("runs", []))
    return list(payload)


def report(tracer: Tracer, run: dict[str, Any], index: int) -> None:
    question = str(run.get("question", f"run-{index}"))
    failed = bool(run.get("error"))
    latency_ms = int(run.get("latency_ms", 0) or 0)
    with tracer.trace(
        "insight_sql.ask",
        input={"question": question},
        attributes={"source": "insightsql", "run_index": index},
        tags=["insightsql", "bridge"],
    ) as trace:
        with trace.span("insight_sql.nl2sql", kind="llm", model="insight-sql-agent") as span:
            span.set_output({"sql": run.get("sql", "")})
            span.set_usage(prompt_tokens=120, completion_tokens=64, cost_usd=0.000052)
            if failed:
                span.record_error(str(run["error"]))
        if not failed:
            with trace.span(
                "insight_sql.execute", kind="tool", input={"sql": run.get("sql")}
            ) as span:
                time.sleep(0.005)
                span.set_output({"rows": run.get("rows", [])})
        if failed:
            trace.finish(status="error", error=str(run["error"]))
        else:
            trace.set_output({"rows": run.get("rows", []), "latency_ms": latency_ms})


def main() -> int:
    parser = argparse.ArgumentParser(description="InsightSQL → TraceLens 桥接示例")
    parser.add_argument("--input", default=None, help="InsightSQL run JSON 文件")
    parser.add_argument("--endpoint", default="http://127.0.0.1:8000")
    parser.add_argument("--api-key", default="tl_demo_key")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    runs = load_runs(args.input)
    tracer = Tracer(
        endpoint=args.endpoint,
        api_key=args.api_key,
        project="demo",
        dry_run=args.dry_run,
    )
    try:
        for index, run in enumerate(runs):
            report(tracer, run, index)
        stats = tracer.flush()
        print(f"bridged {len(runs)} InsightSQL run(s), flush stats: {stats}")
    finally:
        tracer.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())