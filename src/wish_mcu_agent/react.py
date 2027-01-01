"""ReAct 自纠正循环：Act（写工程）→ Observe（导 SVG + 四层检测）→ Reason（违规→参数调整）→ 再 Act。

布局生成是确定性的，但参数与符号几何、网名宽度的相互作用无法一次算对
（历史上踩过：stub 太短、标题贴框、本体出框、行高不够）。本模块把这些
“画出来才知道”的问题变成自动闭环：

- Observe：svg_check.check_svg 对导出 SVG 报 5 类违规（文字重叠 / 网名压文字 /
  网名压图形 / 黑字压图形 / 越出图框）；
- Reason：plan_fixes 按违规类型映射到布局参数的单向调整（只增不减净空，
  越界时反向收缩），同方向调整两次无改善则停（防震荡）；
- Act：清空页面 → 用新参数重写工程 → 归一化符号字号 → 重新导出检测。

每轮的参数、违规明细、采取的动作都记进 trace，最终随报告落盘——
评审看到的不只是“通过了”，还有“自己修了几轮、为什么”。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from . import eda_writer as W
from .models import BoardDesign
from .svg_check import check_svg

_TOOLS = Path(__file__).resolve().parents[2] / "tools" / "viewer_export.mjs"


# ------------------------------------------------------------------ EDA 会话操作
def activate_page(session: str, page_uuid: str, project_id: str, tab: str) -> dict[str, Any]:
    """激活原理图页（画布 API 前置条件）。工程刚打开时信息可能为空，轮询等它。"""
    code = """
let info = null;
try { await eda.dmt_Project.waitForReady(); } catch (e) {}
for (let i = 0; i < 60; i++) {
  try { const p = await eda.dmt_Project.getCurrentProjectInfo(); if (p && p.uuid) { info = p; break; } } catch (e) {}
  await new Promise(r => setTimeout(r, 500));
}
if (!info) return { err: "no project info" };
const o = await eda.dmt_EditorControl.openDocument("PAGEUUID");
const a = await eda.dmt_EditorControl.activateDocument("TABID");
const rd = await eda.dmt_EditorControl.waitForDocumentReady("TABID");
await new Promise(r => setTimeout(r, 1500));
return { o: !!o, a: a, rd: rd, name: info.name };
""".replace("PAGEUUID", page_uuid).replace("TABID", tab)
    r = W.run_lceda(code, session, timeout=120_000)
    if not r.get("ok"):
        raise RuntimeError(f"激活原理图页失败: {r.get('error')}")
    return r["value"]


def clear_page(session: str, project_id: str, schematic: str, page: str,
               designators: set[str] | None = None) -> dict[str, int]:
    """清空当前页图元，为下一轮重写腾地方。

    导线/矩形/文本全删；器件只删 designators 集合内的——页面上的图框/标题栏
    组件没有位号，必须保留：它被删后客户端保存时会连 A4 图框符号文档
    （Drawing-Symbol_A4）一起丢，导出的 SVG 从此没有边框和标题栏（实测踩坑）。
    """
    keep = json.dumps(sorted(designators or set()))
    code = """
const out = {};
const KEEP = new Set(KEEPJSON);
for (const api of ["sch_PrimitiveWire", "sch_PrimitiveRectangle", "sch_PrimitiveText"]) {
  const ids = await eda[api].getAllPrimitiveId();
  let errs = 0;
  for (const id of ids) { try { await eda[api].delete(id); } catch (e) { errs++; } }
  out[api] = { total: ids.length, errs: errs };
}
{
  const ids = await eda.sch_PrimitiveComponent.getAllPrimitiveId();
  let deleted = 0, errs = 0, kept = 0;
  for (const id of ids) {
    let des = null;
    try {
      const c = await eda.sch_SourcePrimitiveComponent.get({
        projectId: PROJECTID, schematicName: SCHEMNAME, pageName: PAGENAME, primitiveId: id
      });
      des = c && c.value && c.value.designator || null;
    } catch (e) { kept++; continue; }        // 读不到位号的（图框/标题栏组件）保留
    if (des && KEEP.has(des)) {
      try { await eda.sch_PrimitiveComponent.delete(id); deleted++; } catch (e) { errs++; }
    } else { kept++; }
  }
  out.sch_PrimitiveComponent = { total: ids.length, deleted: deleted, kept: kept, errs: errs };
}
return out;
""".replace("KEEPJSON", keep).replace("PROJECTID", json.dumps(project_id)) \
      .replace("SCHEMNAME", json.dumps(schematic)).replace("PAGENAME", json.dumps(page))
    r = W.run_lceda(code, session, timeout=300_000)
    if not r.get("ok"):
        raise RuntimeError(f"清空页面失败: {r.get('error')}")
    v = r["value"]
    errs = sum(x.get("errs", 0) for x in v.values())
    if errs:
        raise RuntimeError(f"清空页面有 {errs} 个图元删除失败: {v}")
    return {k.split("Primitive")[-1].lower(): x.get("total", x.get("deleted", 0)) for k, x in v.items()}


def export_svg(project_dir: str | Path, out_path: str | Path) -> str:
    """用官方离线查看器把工程导出为 SVG，返回路径。"""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["node", str(_TOOLS), "--project", str(project_dir), "--out", str(out_path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0 or not out_path.exists():
        raise RuntimeError(f"SVG 导出失败: {(proc.stdout or '')[-300:]} {(proc.stderr or '')[-300:]}")
    return str(out_path)


# ------------------------------------------------------------------ Reason：违规 → 参数
def plan_fixes(report: dict[str, Any]) -> dict[str, float]:
    """按违规类型给出本轮参数调整。规则都是单向的：要么加净空、要么收缩版面。"""
    c = report.get("counts", {})
    fixes: dict[str, float] = {}

    if c.get("OUT_OF_SHEET"):
        # 版面放不下：收缩占位与间距（收缩到仍然安全的下限）
        fixes["STUB_LEN"] = max(25.0, W.P("STUB_LEN") - 10)
        fixes["ROW_GAP"] = max(6.0, W.P("ROW_GAP") - 2)
        fixes["BLOCK_GAP"] = max(6.0, W.P("BLOCK_GAP") - 2)
        fixes["GAP_X"] = max(12.0, W.P("GAP_X") - 5)
        return fixes

    if c.get("TEXT_OVERLAP") or c.get("NET_VS_TEXT"):
        # 文字互压：行距与最小半高加大，给位号/型号留位
        fixes["ROW_GAP"] = W.P("ROW_GAP") + 6
        fixes["MIN_HALF_H"] = W.P("MIN_HALF_H") + 2

    if c.get("NET_VS_GRAPHICS"):
        # 网名压到图形：stub 加长、网名与引脚号/型号的间隙加大
        fixes["STUB_LEN"] = W.P("STUB_LEN") + 10
        fixes["STUB_NUM_GAP"] = W.P("STUB_NUM_GAP") + 2
        fixes["NAME_BESIDE_GAP"] = W.P("NAME_BESIDE_GAP") + 2

    if c.get("TEXT_VS_GRAPHICS"):
        # 黑字嵌入图形：多半是型号文字与区块边框/相邻行线段——根因是行高不够，
        # 杠杆是扩行（ROW_GAP/MIN_HALF_H/SWITCH_EXTRA_H），不是把文字推得更远
        # （NAME_BELOW_CLEAR/SWITCH_VALUE_DROP 增大只会把字推进下方边框/网名，实测越调越糟）
        fixes["ROW_GAP"] = W.P("ROW_GAP") + 4
        fixes["MIN_HALF_H"] = W.P("MIN_HALF_H") + 4
        fixes["SWITCH_EXTRA_H"] = W.P("SWITCH_EXTRA_H") + 4
        fixes["BLOCK_TITLE_DY"] = W.P("BLOCK_TITLE_DY") + 3

    return fixes


def _shrink_for_layout_error() -> dict[str, float]:
    """write 阶段布局断言失败（区块压标题栏/越图纸）：按越界收缩。"""
    return {
        "STUB_LEN": max(25.0, W.P("STUB_LEN") - 10),
        "ROW_GAP": max(6.0, W.P("ROW_GAP") - 2),
        "BLOCK_GAP": max(6.0, W.P("BLOCK_GAP") - 2),
        "MIN_HALF_H": max(14.0, W.P("MIN_HALF_H") - 2),
    }


# ------------------------------------------------------------------ 主循环
def refine(
    session: str,
    project_id: str,
    schematic: str,
    page: str,
    tab: str,
    design: BoardDesign,
    project_dir: str | Path,
    max_rounds: int = 4,
    svg_out: str | Path | None = None,
    page_uuid: str | None = None,
    devs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """对已写入一轮的工程跑自纠正循环，返回 trace（每轮参数/违规/动作）。

    前置：调用方已完成第 0 轮写入（write_project + normalize_symbol_fonts），
    本函数从“导出检测第 0 轮结果”开始；发现违规就清页重写。
    """
    project_dir = str(project_dir)
    page_uuid = page_uuid or tab.split("@")[0]
    svg_base = Path(svg_out) if svg_out else Path(project_dir) / "reports" / "react.svg"
    trace: dict[str, Any] = {"max_rounds": max_rounds, "rounds": [], "ok": False}

    for rnd in range(max_rounds + 1):
        entry: dict[str, Any] = {"round": rnd, "params": {k: W.P(k) for k in sorted(W.LAYOUT) or ["defaults"]}}
        try:
            if rnd > 0:
                activate_page(session, page_uuid, project_id, tab)
                cleared = clear_page(session, project_id, schematic, page,
                                     set(design.components))
                entry["cleared"] = cleared
                W.write_project(session, project_id, schematic, page, tab, design, devs=devs)
                W.normalize_symbol_fonts(project_dir)
            svg = export_svg(project_dir, svg_base.with_name(f"{svg_base.stem}-r{rnd}{svg_base.suffix}"))
            report = check_svg(svg)
            entry["svg"] = svg
            entry["counts"] = report["counts"]
            entry["n_violations"] = len(report["violations"])
            entry["violations"] = report["violations"][:10]
        except RuntimeError as e:
            if rnd == 0:
                raise
            # 写入/导出失败：多半是布局断言（压标题栏/越图纸）→ 收缩后重试
            entry["error"] = str(e)
            entry["action"] = "shrink-retry"
            trace["rounds"].append(entry)
            W.set_layout_params(**_shrink_for_layout_error())
            continue

        if not report["violations"]:
            entry["action"] = "pass"
            trace["rounds"].append(entry)
            trace["ok"] = True
            break

        fixes = plan_fixes(report)
        if not fixes:
            entry["action"] = "no-rule"
            trace["rounds"].append(entry)
            break
        prev = trace["rounds"][-1].get("applied") if trace["rounds"] else None
        if fixes == prev:
            entry["action"] = "stalled"
            entry["proposed"] = fixes
            trace["rounds"].append(entry)
            break
        entry["applied"] = fixes
        trace["rounds"].append(entry)
        W.set_layout_params(**fixes)

    trace["final_params"] = {k: W.P(k) for k in sorted(W.LAYOUT) or ["defaults"]}
    return trace
