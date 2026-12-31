"""编排层：需求文本 → 需求解析 → 设计生成 → 规则检查 → 报告。

不依赖嘉立创 EDA 客户端，可在任何 Python 环境直接运行；
EDA 写出由 eda_writer 模块负责（需要 lceda-pro）。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .design import DesignError, generate_design
from .models import BoardDesign, BoardRequest, GenerationResult, ValidationIssue
from .requirements import parse_request
from .rules_check import audit
from .whitelist import Whitelist


class WishAgent:
    def __init__(self, whitelist_path: str | Path | None = None):
        self.wl = Whitelist(whitelist_path)

    # ------------------------------------------------------------------ 解析
    def parse(self, text: str) -> GenerationResult:
        req, issues = parse_request(text)
        result = GenerationResult(ok=len([i for i in issues if i.severity == "error"]) == 0, request=req)
        result.issues.extend(issues)
        return result

    # ------------------------------------------------------------------ 设计
    def design(self, req: BoardRequest) -> GenerationResult:
        result = GenerationResult(ok=True, request=req)
        try:
            d, issues = generate_design(req, self.wl)
            result.design = d
            result.issues.extend(issues)
        except DesignError as e:
            result.ok = False
            result.add(ValidationIssue(code="DESIGN_ERROR", severity="error", message=str(e)))
            return result
        audit(result)
        result.statistics = self.stats(result.design)
        return result

    # ------------------------------------------------------------------ 一步到位
    def run(self, text: str) -> GenerationResult:
        parsed = self.parse(text)
        if not parsed.ok:
            # 需求阶段有 error：不生成工程，直接返回追问清单
            parsed.statistics = {"blocked": "requirements"}
            return parsed
        assert parsed.request is not None
        return self.design(parsed.request)

    # ------------------------------------------------------------------ 统计
    def stats(self, d: BoardDesign) -> dict[str, Any]:
        basic = 0
        extended = 0
        unknown = 0
        # 同一立创编号只算一次（C2691448 排针被 SWD/UART 两个位号共用）
        seen: set[str] = set()
        for c in d.components.values():
            if c.lcsc_id in seen:
                continue
            seen.add(c.lcsc_id)
            item = self.wl._by_lcsc.get(c.lcsc_id)
            cls = (item or {}).get("class", "")
            if cls == "Basic":
                basic += 1
            elif cls == "Extended":
                extended += 1
            else:
                unknown += 1
        return {
            "components": len(d.components),
            "unique_lcsc_parts": len(seen),
            "nets": len(d.nets),
            "basic_parts": basic,
            "extended_parts": extended,
            "unknown_class": unknown,
            "mcu_pins_used": sum(1 for n in d.nets.values() if any(p.startswith("U1.") for p in n.ports)),
        }


# ---------------------------------------------------------------------- 报告
def write_report(result: GenerationResult, out_dir: str | Path, source_text: str = "") -> Path:
    """把一次运行写成 Markdown 报告，返回路径。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = out / f"report-{ts}.md"
    lines: list[str] = []
    lines.append("# 最小系统板生成报告")
    lines.append("")
    lines.append(f"- 时间：{datetime.now().isoformat(timespec='seconds')}")
    lines.append(f"- 结论：{'通过' if result.ok else '未通过'}")
    if source_text:
        lines.append(f"- 原始需求：{source_text}")
    lines.append("")

    if result.request:
        r = result.request.to_dict()
        lines.append("## 需求确认单")
        lines.append("")
        lines.append("| 字段 | 值 |")
        lines.append("|---|---|")
        for k, v in r.items():
            if v in (None, [], ""):
                continue
            lines.append(f"| {k} | {v} |")
        lines.append("")

    if result.issues:
        lines.append("## 问题清单")
        lines.append("")
        lines.append("| 严重度 | 规则 | 说明 |")
        lines.append("|---|---|---|")
        for i in result.issues:
            lines.append(f"| {i.severity} | {i.code} | {i.message} |")
        lines.append("")

    if result.design:
        d = result.design
        lines.append("## 器件清单（BOM 草稿）")
        lines.append("")
        lines.append("| 位号 | 型号 | 立创编号 | 值 | 封装 |")
        lines.append("|---|---|---|---|---|")
        for c in d.components.values():
            lines.append(f"| {c.designator} | {c.name} | {c.lcsc_id} | {c.value or ''} | {c.footprint or ''} |")
        lines.append("")
        lines.append("## 网络表")
        lines.append("")
        lines.append("| 网络 | 连接点 |")
        lines.append("|---|---|")
        for n in d.nets.values():
            lines.append(f"| {n.name} | {', '.join(n.ports)} |")
        lines.append("")
        if result.statistics:
            lines.append("## 统计")
            lines.append("")
            lines.append("```json")
            lines.append(json.dumps(result.statistics, ensure_ascii=False, indent=2))
            lines.append("```")
            lines.append("")

    lines.append("## 未做的检查（必须如实声明）")
    lines.append("")
    lines.append("- 未做电气仿真（电源纹波、晶振起振、信号完整性）")
    lines.append("- 未做 PCB 布局布线，未生成 Gerber")
    lines.append("- 未打样、未上电测试")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
