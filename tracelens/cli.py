"""命令行入口：eval run / eval compare / demo seed / serve（argparse）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from tracelens.demo.prompts import PROMPT_NAME
from tracelens.demo.seed import DATASET_NAME, EVAL_CONFIG, seed_demo
from tracelens.server import serializers, services
from tracelens.server.config import Settings
from tracelens.server.db import Database
from tracelens.server.eval.engine import DEFAULT_METRICS, DEMO_METRICS, EvalConfig
from tracelens.server.eval.providers import provider_label


def _settings() -> Settings:
    return Settings()


def _open_db(settings: Settings) -> Database:
    database = Database(settings.db_url)
    database.create_all()
    return database


def _sqlite_path(db_url: str) -> Path | None:
    if not db_url.startswith("sqlite:///"):
        return None
    raw = db_url[len("sqlite:///") :]
    return Path(raw).expanduser().resolve()


def _reset_sqlite(db_url: str) -> None:
    path = _sqlite_path(db_url)
    if path is None:
        return
    for candidate in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        if candidate.exists():
            candidate.unlink()


def _gate_line(ok: bool, text: str) -> str:
    return f"gate    : {text} -> {'PASS' if ok else 'FAIL'}"


def cmd_demo_seed(args: argparse.Namespace) -> int:
    settings = _settings()
    if args.reset:
        _reset_sqlite(settings.db_url)
    database = _open_db(settings)
    session = database.session()
    try:
        summary = seed_demo(session, settings)
    finally:
        session.close()
    path = _sqlite_path(settings.db_url)
    print("TraceLens demo seed 完成")
    if path is not None:
        print(f"database: {path}")
    print(
        f"dataset : {summary['dataset']} ({summary['dataset_cases']} cases)\n"
        f"prompts : {summary['prompts']} versions\n"
        f"traces  : {summary['traces']}\n"
        f"evals   : {len(summary['eval_runs'])} runs"
    )
    for run in summary["eval_runs"]:
        print(
            f"  - run #{run['id']} v{run['version']}: "
            f"pass rate {run['pass_rate'] * 100:.1f}% ({run['status']})"
        )
    if summary["pass_rates"]:
        values = ", ".join(
            f"v{key[1:]}={value * 100:.1f}%" for key, value in summary["pass_rates"].items()
        )
        print(f"pass rates: {values}")
    print("\n下一步：tracelens serve --port 8000  →  http://127.0.0.1:8000")
    return 0


def cmd_eval_run(args: argparse.Namespace) -> int:
    settings = _settings()
    database = _open_db(settings)
    session = database.session()
    try:
        project = services.get_demo_project(session, settings.api_key)
        dataset = services.resolve_dataset(session, project.id, dataset_id=None, name=args.dataset)
        prompt_version = services.resolve_prompt_version(
            session,
            project.id,
            prompt_id=None,
            prompt_name=args.prompt,
            version=args.version,
        )
        metrics = DEMO_METRICS if dataset.name == DATASET_NAME else DEFAULT_METRICS
        config = EvalConfig.from_dict(
            {
                "concurrency": args.concurrency,
                "timeout_s": args.timeout_s,
                "retries": args.retries,
                "threshold": args.threshold,
                "judge": args.judge,
                "metrics": metrics,
            }
        )
        run = services.create_eval_run(
            session,
            settings,
            dataset=dataset,
            prompt_version=prompt_version,
            provider_name=args.provider,
            model=args.model,
            config=config,
        )
        dataset_name = dataset.name
        prompt_label = f"{prompt_version.template.name} v{prompt_version.version}"
    finally:
        session.close()

    if run.status != "completed":
        print(f"eval run #{run.id} failed: {run.error}", file=sys.stderr)
        return 1

    gate_ok = True
    gate_notes: list[str] = []
    if args.min_pass_rate is not None:
        passed = run.pass_rate >= args.min_pass_rate
        gate_ok = gate_ok and passed
        gate_notes.append(f"min-pass-rate {args.min_pass_rate:.2f}")
    if args.baseline is not None:
        session = database.session()
        try:
            baseline = services.get_eval_run(session, args.baseline)
        finally:
            session.close()
        tolerance = 0.02
        passed = run.pass_rate >= baseline.pass_rate - tolerance
        gate_ok = gate_ok and passed
        gate_notes.append(
            f"baseline #{baseline.id} ({baseline.pass_rate * 100:.1f}%, tol {tolerance:.2f})"
        )

    payload = {
        "run": serializers.eval_run_dict(run),
        "gate": {"passed": gate_ok, "notes": gate_notes},
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if gate_ok else 1

    print(f"=== TraceLens eval run #{run.id} ===")
    print(f"dataset : {dataset_name} ({run.total_cases} cases)")
    print(f"prompt  : {prompt_label}")
    print(f"provider: {provider_label(run.provider)} / model {run.model}")
    print(f"status  : {run.status}")
    print(f"pass rate: {run.pass_rate * 100:.1f}% ({run.passed_cases}/{run.total_cases})")
    print(f"latency : avg {run.avg_latency_ms:.0f} ms · p95 {run.p95_latency_ms:.0f} ms")
    print(f"cost    : ${run.total_cost_usd:.6f}")
    for note in gate_notes:
        print(_gate_line(gate_ok, note))
    return 0 if gate_ok else 1


def cmd_eval_compare(args: argparse.Namespace) -> int:
    settings = _settings()
    database = _open_db(settings)
    session = database.session()
    try:
        result = services.compare_runs(session, args.base, args.candidate)
    finally:
        session.close()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    base = result["base"]
    cand = result["candidate"]
    print(f"=== TraceLens eval compare #{base['id']} -> #{cand['id']} ===")
    print(
        f"pass rate : {base['pass_rate'] * 100:.1f}% -> {cand['pass_rate'] * 100:.1f}% "
        f"({result['pass_rate_delta'] * 100:+.1f} pts)"
    )
    print(
        f"latency   : {base['avg_latency_ms']:.0f} ms -> {cand['avg_latency_ms']:.0f} ms "
        f"({result['avg_latency_delta_ms']:+.1f} ms)"
    )
    print(
        f"cost      : ${base['total_cost_usd']:.6f} -> ${cand['total_cost_usd']:.6f} "
        f"({result['cost_delta_usd']:+.6f})"
    )
    print(
        f"cases     : improved {result['counts']['improved']} · "
        f"degraded {result['counts']['degraded']} · "
        f"unchanged {result['counts']['unchanged']}"
    )
    for entry in result["improved"][:10]:
        print(
            f"  + case #{entry['case_id']} improved "
            f"({entry['base_score']} -> {entry['cand_score']})"
        )
    for entry in result["degraded"][:10]:
        print(
            f"  - case #{entry['case_id']} degraded "
            f"({entry['base_score']} -> {entry['cand_score']})"
        )
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    settings = _settings()
    host = args.host or settings.host
    port = args.port or settings.port
    import uvicorn

    if args.reload:
        uvicorn.run("tracelens.server.main:app", host=host, port=port, reload=True)
        return 0
    from tracelens.server.main import create_app

    uvicorn.run(create_app(settings), host=host, port=port, log_level="info")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tracelens",
        description="TraceLens — LLM 应用评测与可观测平台（Tracing SDK + Collector + Eval）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="演示数据")
    demo_sub = demo.add_subparsers(dest="demo_command", required=True)
    seed = demo_sub.add_parser("seed", help="生成 demo 项目/数据集/Prompt/评测/traces（幂等）")
    seed.add_argument("--reset", action="store_true", help="清空数据库后重建")
    seed.set_defaults(func=cmd_demo_seed)

    eval_parser = sub.add_parser("eval", help="评测")
    eval_sub = eval_parser.add_subparsers(dest="eval_command", required=True)

    run = eval_sub.add_parser("run", help="运行一次数据集评测（带回归门禁）")
    run.add_argument("--dataset", default=DATASET_NAME)
    run.add_argument("--prompt", default=PROMPT_NAME)
    run.add_argument("--version", type=int, default=None)
    run.add_argument("--provider", default=None, help="mock / openai-compat")
    run.add_argument("--model", default=None)
    run.add_argument("--concurrency", type=int, default=int(EVAL_CONFIG["concurrency"]))
    run.add_argument("--threshold", type=float, default=0.8)
    run.add_argument("--timeout", dest="timeout_s", type=float, default=30.0)
    run.add_argument("--retries", type=int, default=1)
    run.add_argument("--judge", default="mock", help="mock / llm")
    run.add_argument("--min-pass-rate", type=float, default=None, help="低于该通过率 exit 1")
    run.add_argument("--baseline", type=int, default=None, help="不低于 baseline（容差 0.02）")
    run.add_argument("--json", action="store_true", help="以 JSON 输出")
    run.set_defaults(func=cmd_eval_run)

    compare = eval_sub.add_parser("compare", help="对比两次评测 run")
    compare.add_argument("--base", type=int, required=True)
    compare.add_argument("--candidate", type=int, required=True)
    compare.add_argument("--json", action="store_true", help="以 JSON 输出")
    compare.set_defaults(func=cmd_eval_compare)

    serve = sub.add_parser("serve", help="启动 Web 控制台")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--reload", action="store_true")
    serve.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except services.ServiceError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
