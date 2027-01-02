"""命令行入口。

    生成：  python wish.py "<需求>" --eprj3 out/board --react 2
    体检：  python wish.py doctor
    验收：  python wish.py inspect out/board
    门禁：  python wish.py validate "<需求>"

设计原则：所有失败都输出「错误码 + 中文现象 + 可直接照抄的修复命令」，
不打印 traceback、不要求模型理解 EDA 细节。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import WishAgent, write_report
from .diagnose import (WishError, doctor, inspect, render_doctor,
                       render_failure, standard_command, validate, wish_cmd)
from .svg import render_html


class WishParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise WishError("BAD_USAGE", details=message)


def build_parser() -> argparse.ArgumentParser:
    p = WishParser(prog="wish-mcu-agent", description="许愿式 MCU 最小系统板生成 Agent")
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


DIAG_CMDS = {"doctor", "inspect", "validate"}


def _diagnose_dispatch(argv: list[str]) -> int:
    """诊断子命令：不经过 argparse，避免模型拼参数时掉进英文报错。"""
    cmd, rest = argv[0], [a for a in argv[1:] if a != "--json"]
    as_json = "--json" in argv[1:]
    try:
        if cmd == "doctor":
            rep = doctor(need_eda=True)
            print(render_doctor(rep, as_json=as_json))
            return 0 if rep["ok"] else 1
        if cmd == "inspect":
            if not rest:
                raise WishError("BAD_USAGE", details="inspect 需要一个工程目录，例如 wish.py inspect out/board")
            rep = inspect(rest[0])
            print(json.dumps(rep, ensure_ascii=False, indent=2) if as_json else _render_inspect(rep))
            return 0 if rep["ok"] else 1
        if cmd == "validate":
            if not rest:
                raise WishError("BAD_USAGE", details='validate 需要需求文本，例如 wish.py validate "STM32F103C8T6 最小系统板，不要串口"')
            rep = validate(" ".join(rest))
            print(json.dumps(rep, ensure_ascii=False, indent=2) if as_json else _render_validate(rep))
            return 0 if rep["ok"] else 1
    except WishError as e:
        print(render_failure(e, as_json=as_json))
        return 2
    return 0


def _render_inspect(rep: dict) -> str:
    lines = [f"== 工程：{rep['project']}",
             f"== 器件 {len(rep['designators'])} / 网络 {len(rep['nets'])} / 导线 {rep['wires']}",
             f"== 位号：{', '.join(rep['designators'])}",
             f"== 网络：{', '.join(rep['nets'])}",
             f"== 图框属性：{rep['frame_attrs'] or '（无）'}；空值 {rep['null_frame_attrs']} 个"]
    if rep["issues"]:
        lines.append("== 问题：" + "; ".join(rep["issues"]))
    lines.append(f"== 下一步（照抄这条命令）：{rep['next_action']}")
    return "\n".join(lines)


def _render_validate(rep: dict) -> str:
    lines = [f"== 门禁：{'通过' if rep['ok'] else '未通过'}",
             f"== 功能块开关：{rep['feature_switches']}"]
    if rep.get("design"):
        lines.append(f"== 设计稿：{rep['design']['components']} 器件 / {rep['design']['nets']} 网络")
    for i in rep["issues"]:
        lines.append(f"  [{i['severity']}] {i['code']}: {i['message']}")
    lines.append(f"== 下一步（照抄这条命令）：{rep['next_action']}")
    return "\n".join(lines)


def _main_generate(argv: list[str]) -> int:
    as_json = "--json" in argv
    args = build_parser().parse_args(argv)
    text = args.request or ""

    # 无参数不读 stdin（非交互环境下会挂住），直接给体检和下一步
    if not text.strip():
        rep = doctor(need_eda=not args.eprj3)
        print(render_doctor(rep, as_json=as_json))
        if not as_json:
            print(f"== 没给需求时默认只做体检；照抄这条命令生成：{standard_command()}")
        return 0 if rep["ok"] else 1

    if args.eprj3:
        from .delivery import generate

        # 自动预检：缺依赖时不进 EDA 链路，直接给确切修复动作
        rep = doctor(need_eda=True)
        if not rep["ok"]:
            code = next(iter(rep["error_codes"].values()))
            raise WishError(code, auto_fixed=rep["auto_fixed"],
                            details="; ".join(f"{c['name']}: {c['detail']}"
                                              for c in rep["checks"] if not c["ok"]),
                            retry=standard_command(text.strip()))
        # --json 时关掉进度日志，保证 stdout 是纯 JSON（模型/脚本可直接解析）
        out = generate(text, args.eprj3, react_rounds=args.react,
                       devs_cache=args.devs_cache, verbose=not as_json)
        if as_json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        elif not out.get("ok", True):
            print(render_failure(WishError(out.get("error_code", "UNKNOWN"),
                                           details=out.get("error_detail"),
                                           retry=standard_command(text.strip())), as_json=False))
            return 1
        else:
            print(f"== 下一步（照抄这条命令验收）：{wish_cmd()} inspect {args.eprj3}")
        return 0 if out.get("ok", True) else 1

    agent = WishAgent()
    result = agent.run(text)

    if as_json:
        payload = result.to_dict()
        if result.design:
            payload["design"] = result.design.to_dict()
        payload["statistics"] = result.statistics
        payload["next_action"] = standard_command(text.strip())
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
        print(f"== 下一步（照抄这条命令）：{standard_command(text.strip()) if result.ok else 'python wish.py validate \"<需求>\"'}")

    if args.design_json and result.design is not None:
        p = Path(args.design_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(result.design.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        if not as_json:
            print(f"== 设计稿：{p}")

    if args.html and result.design is not None:
        p = Path(args.html)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render_html(result.design, request_text=text.strip()), encoding="utf-8")
        if not as_json:
            print(f"== Web 原理图：{p}")

    if not args.no_report:
        path = write_report(result, args.report_dir, source_text=text.strip())
        if not as_json:
            print(f"== 报告：{path}")

    return 0 if result.ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in DIAG_CMDS:
        return _diagnose_dispatch(argv)
    try:
        return _main_generate(argv)
    except WishError as e:
        print(render_failure(e, as_json="--json" in argv))
        return 2
    except Exception as e:                                  # noqa: BLE001
        err = WishError("UNKNOWN", details=f"{type(e).__name__}: {e}",
                        retry=standard_command())
        print(render_failure(err, as_json="--json" in argv))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
