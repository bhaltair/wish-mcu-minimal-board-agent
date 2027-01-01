"""官方 CLI 全流程 E2E 入口（薄包装，实现已收编到 wish_mcu_agent.delivery）。

用法：
  python tools/e2e_official_cli.py --project-dir <已有工程目录> [--react 2]
  python -m wish_mcu_agent "一句许愿" --eprj3 <输出目录>   # 推荐，自动建工程
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wish_mcu_agent.delivery import generate  # noqa: E402
from wish_mcu_agent.delivery import DEVS_CACHE  # noqa: E402

DEFAULT_REQ = "生成一块 STM32F103C8T6 最小系统板，USB-C 5V 供电，双层板，板框 60x40mm，四角 M3 安装孔，需要 SWD 和串口"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--project-dir", required=True)
    p.add_argument("--request", default=DEFAULT_REQ)
    p.add_argument("--react", type=int, default=2, help="自纠正最大轮数")
    p.add_argument("--seed-designators", default="", help="兼容旧参数（模板已无种子器件）")
    p.add_argument("--devs-cache", default=str(DEVS_CACHE))
    args = p.parse_args()

    out = generate(args.request, args.project_dir, react_rounds=args.react,
                   devs_cache=args.devs_cache)
    return 0 if out["react"]["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
