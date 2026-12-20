"""用 TraceLens SDK 产生真实 trace（客服工单 agent 的离线模拟）。

先启动服务并 seed：

    tracelens demo seed
    tracelens serve --port 8000
    python examples/demo_support_agent.py

脚本会通过 SDK 批量上报 trace；`tracer.flush()` 保证退出前数据全部送达。
默认 endpoint 与 demo key 可用环境变量覆盖：TRACELENS_ENDPOINT / TRACELENS_API_KEY。
"""

from __future__ import annotations

import argparse
import json
import random
import time

from tracelens import Tracer
from tracelens.demo.data import SUPPORT_TICKETS
from tracelens.demo.triage import triage_json


def run_one(tracer: Tracer, ticket: str, index: int, *, fail: bool = False) -> None:
    """模拟一次 agent 调用：检索 → LLM 抽取。"""
    with tracer.trace(
        "support_agent.answer",
        input={"ticket": ticket},
        attributes={"agent": "demo_support_agent", "ticket_no": index + 1},
        tags=["support", "example"],
    ) as trace:
        with trace.span(
            "retrieve.knowledge",
            kind="retriever",
            input={"query": ticket[:40], "top_k": 2},
        ) as span:
            time.sleep(0.01)
            span.set_output({"doc_ids": sorted(random.sample(range(1, 120), 2))})
            span.set_attribute("top_k", 2)

        with trace.span(
            "llm.triage",
            kind="llm",
            model="mock-triage-v1",
            input={"prompt_version": 3, "ticket_chars": len(ticket)},
        ) as span:
            time.sleep(0.02)
            if fail:
                raise RuntimeError("mock upstream timeout after 3 retries")
            text = triage_json(ticket)
            span.set_usage(prompt_tokens=180, completion_tokens=48, cost_usd=0.000058)
            span.set_output(json.loads(text))
            trace.set_output(json.loads(text))


def main() -> int:
    parser = argparse.ArgumentParser(description="TraceLens SDK 示例：客服工单 agent")
    parser.add_argument("--endpoint", default="http://127.0.0.1:8000")
    parser.add_argument("--api-key", default="tl_demo_key")
    parser.add_argument("--limit", type=int, default=6, help="生成多少条 trace（默认 6）")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不上报")
    args = parser.parse_args()

    tracer = Tracer(
        endpoint=args.endpoint,
        api_key=args.api_key,
        project="demo",
        batch_size=20,
        flush_interval=2.0,
        dry_run=args.dry_run,
    )
    case_count = min(max(1, args.limit), len(SUPPORT_TICKETS))
    try:
        for index in range(case_count):
            ticket = SUPPORT_TICKETS[index][0]
            failed = index == case_count - 1
            try:
                run_one(tracer, ticket, index, fail=failed)
                print(f"[{index + 1}/{case_count}] reported: {ticket[:28]}…")
            except RuntimeError as exc:
                print(f"[{index + 1}/{case_count}] simulated error recorded: {exc}")
        stats = tracer.flush()
    finally:
        tracer.shutdown()
    print(f"flush stats: {stats}")
    if not args.dry_run:
        print("open http://127.0.0.1:8000/traces to inspect the traces")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())