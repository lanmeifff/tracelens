"""CLI 测试：seed 幂等、评测门禁退出码、compare 输出。"""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from sqlalchemy import func, select

from tracelens.cli import main
from tracelens.server.db import Database
from tracelens.server.models import Dataset, DatasetCase, EvalRun, PromptVersion, Trace


@pytest.fixture()
def cli_env(tmp_path, monkeypatch) -> Iterator[str]:
    db_url = f"sqlite:///{tmp_path / 'cli.db'}"
    monkeypatch.setenv("TRACELENS_DB_URL", db_url)
    monkeypatch.setenv("TRACELENS_API_KEY", "tl_cli_key")
    yield db_url


def _counts(db_url: str) -> dict[str, int]:
    database = Database(db_url)
    session = database.session()
    try:
        return {
            "datasets": int(session.scalar(select(func.count()).select_from(Dataset)) or 0),
            "cases": int(
                session.scalar(select(func.count()).select_from(DatasetCase)) or 0
            ),
            "versions": int(
                session.scalar(select(func.count()).select_from(PromptVersion)) or 0
            ),
            "traces": int(session.scalar(select(func.count()).select_from(Trace)) or 0),
            "runs": int(session.scalar(select(func.count()).select_from(EvalRun)) or 0),
        }
    finally:
        session.close()


def test_seed_is_idempotent(cli_env: str, capsys) -> None:
    assert main(["demo", "seed"]) == 0
    first_output = capsys.readouterr().out
    assert "support_tickets" in first_output
    first = _counts(cli_env)
    assert first == {"datasets": 1, "cases": 36, "versions": 3, "traces": 24, "runs": 3}

    assert main(["demo", "seed"]) == 0
    second = _counts(cli_env)
    assert second == first


def test_eval_run_gate_exit_codes(cli_env: str, capsys) -> None:
    assert main(["demo", "seed"]) == 0
    capsys.readouterr()

    code_pass = main(
        [
            "eval",
            "run",
            "--dataset",
            "support_tickets",
            "--prompt",
            "support-triage",
            "--version",
            "3",
            "--min-pass-rate",
            "0.8",
        ]
    )
    output = capsys.readouterr().out
    assert code_pass == 0
    assert "PASS" in output
    assert "pass rate" in output

    code_fail = main(
        [
            "eval",
            "run",
            "--version",
            "1",
            "--min-pass-rate",
            "0.8",
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code_fail == 1
    assert payload["gate"]["passed"] is False
    assert payload["run"]["pass_rate"] == 0.0


def test_eval_compare_cli(cli_env: str, capsys) -> None:
    assert main(["demo", "seed"]) == 0
    capsys.readouterr()
    assert main(["eval", "compare", "--base", "1", "--candidate", "3"]) == 0
    output = capsys.readouterr().out
    assert "eval compare" in output
    assert "pass rate" in output
    assert "improved" in output


def test_eval_baseline_gate(cli_env: str, capsys) -> None:
    assert main(["demo", "seed"]) == 0
    capsys.readouterr()
    # v3 与 baseline v3 相同，允许通过
    assert main(["eval", "run", "--version", "3", "--baseline", "3"]) == 0
    capsys.readouterr()
    # v1 明显低于 baseline v3，应失败
    assert main(["eval", "run", "--version", "1", "--baseline", "3"]) == 1


def test_unknown_dataset_returns_2(cli_env: str, capsys) -> None:
    assert main(["demo", "seed"]) == 0
    capsys.readouterr()
    assert main(["eval", "run", "--dataset", "nope", "--prompt", "support-triage"]) == 2
    assert "dataset nope" in capsys.readouterr().err