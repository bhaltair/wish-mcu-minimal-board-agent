#!/usr/bin/env python3
"""自举入口：不用 pip install、不用设 PYTHONPATH，从任意工作目录都能跑。

    python /abs/path/to/wish.py "<需求>" --eprj3 out/board --react 2

脚本只做一件事：把同目录的 src/ 加进 sys.path，然后委托给 wish_mcu_agent.cli.main。
仓库内所有路径（模板、规则、devs 缓存、离线查看器）都按 __file__ 定位，与 cwd 无关。
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT / "src"))

from wish_mcu_agent.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
