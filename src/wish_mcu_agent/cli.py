"""命令行入口：python -m wish_mcu_agent "需求文本" """

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import WishAgent, write_report
from .svg import render_html


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="wish-mcu-agent", description="许愿式 MCU 最小系统板生成 Agent（第一版）")
    p.add_argument("request", nargs="?", help="用一句话描述需求")
    p.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    p.add_argument("--report-dir", default="reports", help="报告输出目录")
    p.add_argument("--no-report", action="store_true", help="不写 Markdown 报告")
    p.add_argument("--show-design", action="store_true", help="打印器件与网络表")
    p.add_argument("--html", metavar="FILE", help="输出 Web 原理图 HTML（自包含，内联 SVG）")
    p.add_argument("--design-json", metavar="FILE", help="输出 design.json（器件 + 网络表，作为中间产物）")
    p.add_argument("--eprj3", metavar="DIR", help="直接生成嘉立创 EDA .eprj3 工程到指定目录（需客户端）")
    p.add_argument("--react", type=int, default=2, help="配合 --eprj3 的自纠正最大轮数")
    p.add_argument("--devs-cache", metavar="FILE", help="配合 --eprj3 的符号几何缓存路径")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    text = args.request or sys.stdin.read()
    if not text.strip():
        print("请提供需求文本，例如：")
        print('  python -m wish_mcu_agent "生成一块 STM32F103C8T6 最小系统板，USB-C 5V 供电，双层板，60x40mm，四角 M3，SWD 和串口"')
        return 2

    if args.eprj3:
        from .delivery import generate

        out = generate(text, args.eprj3, react_rounds=args.react,
                       devs_cache=args.devs_cache)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["react"]["ok"] else 1

    agent = WishAgent()
    result = agent.run(text)

    if args.json:
        payload = result.to_dict()
        if result.design:
            payload["design"] = result.design.to_dict()
        payload["statistics"] = result.statistics
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        status = "通过" if result.ok else "未通过"
        print(f"== 结论：{status}")
        if result.issues:
            print("== 问题清单")
            for i in result.issues:
                print(f"  [{i.severity}] {i.code}: {i.message}")
        if result.design and args.show_design:
            print("== 器件")
            for c in result.design.components.values():
                print(f"  {c.designator:>4}  {c.lcsc_id:<10} {c.name:<38} {c.value or ''}")
            print("== 网络")
            for n in result.design.nets.values():
                print(f"  {n.name:<12} {', '.join(n.ports)}")
        if result.statistics:
            print("== 统计")
            print(json.dumps(result.statistics, ensure_ascii=False))

    # 中间产物：design.json
    if args.design_json and result.design is not None:
        p = Path(args.design_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(result.design.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        if not args.json:
            print(f"== 设计稿：{p}")

    # Web 原理图
    if args.html and result.design is not None:
        p = Path(args.html)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render_html(result.design, request_text=text.strip()), encoding="utf-8")
        if not args.json:
            print(f"== Web 原理图：{p}")

    if not args.no_report:
        path = write_report(result, args.report_dir, source_text=text.strip())
        if not args.json:
            print(f"== 报告：{path}")

    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
