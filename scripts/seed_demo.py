"""等价于 `tracelens demo seed` 的脚本入口，方便直接 `python scripts/seed_demo.py`。"""

from __future__ import annotations

import argparse
import sys

from tracelens.cli import main as cli_main


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 TraceLens demo 数据")
    parser.add_argument("--reset", action="store_true", help="清空数据库后重建")
    args = parser.parse_args()
    argv = ["demo", "seed"]
    if args.reset:
        argv.append("--reset")
    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main())