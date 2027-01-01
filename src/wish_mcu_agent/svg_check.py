"""SVG 原理图质量检测器（ReAct 循环的 Observe 层）。

对 viewer_export.mjs 导出的 SVG 做四类几何检查，全部用 Arial 真实字宽：
1. TEXT_OVERLAP       任意两条文字互相重叠（阈值 0.3）
2. NET_VS_TEXT        蓝色网名压到其它文字
3. NET_VS_GRAPHICS    蓝色网名压到导线/边框/符号线段
4. TEXT_VS_GRAPHICS   黑色文字（位号/型号/引脚号）压进线段/矩形（内缩 1.0 容差后仍命中才算）
5. OUT_OF_SHEET       任何图元/文字越出 A4 图框（1170×825）

已知非布局噪声不报：标题栏区域（TITLE_BLOCK）内的文字与图框线。
坐标口径：SVG 的 y = −原理图 y（viewBox "21 -804 1155 816"），检测在 SVG 坐标系内做，
越界判断换算回原理图坐标系。
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from typing import Any

from .eda_writer import SHEET_H, SHEET_W, TITLE_BLOCK, text_width

NS = "{http://www.w3.org/2000/svg}"
_SHEET_X0, _SHEET_Y0_SVG = 21.0, -804.0   # viewBox 左上（SVG 坐标）
_BLUE = "#0000ff"


def _parse(path: str) -> tuple[list[dict[str, Any]], list[tuple[tuple[float, float], tuple[float, float], str]]]:
    root = ET.parse(path).getroot()
    texts: list[dict[str, Any]] = []
    segs: list[tuple[tuple[float, float], tuple[float, float], str]] = []

    def walk(el: ET.Element, tx: float, ty: float) -> None:
        m = re.match(r"translate\(([-\d.]+)[ ,]+([-\d.]+)\)", el.get("transform") or "")
        if m:
            tx += float(m.group(1))
            ty += float(m.group(2))
        tag = el.tag.replace(NS, "")
        if tag == "text":
            s = "".join(el.itertext()).strip()
            fs = float(el.get("font-size") or 10)
            if s:
                x = tx + float(el.get("x") or 0)
                y = ty + float(el.get("y") or 0)
                w = text_width(s, fs)
                texts.append(dict(s=s, x=x, y=y, fs=fs, fill=el.get("fill") or "",
                                  x0=x, x1=x + w, y0=y - 0.78 * fs, y1=y + 0.22 * fs))
        elif tag == "polyline":
            pts = [(tx + float(a), ty + float(b))
                   for a, b in re.findall(r"([-\d.]+),([-\d.]+)", el.get("points") or "")]
            for i in range(len(pts) - 1):
                segs.append((pts[i], pts[i + 1], el.get("stroke") or ""))
        elif tag == "rect":
            x = tx + float(el.get("x") or 0)
            y = ty + float(el.get("y") or 0)
            w = float(el.get("width") or 0)
            h = float(el.get("height") or 0)
            c = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
            for i in range(4):
                segs.append((c[i], c[i + 1], el.get("stroke") or ""))
        elif tag == "ellipse":
            cx = tx + float(el.get("cx") or 0)
            cy = ty + float(el.get("cy") or 0)
            rx = float(el.get("rx") or 0)
            ry = float(el.get("ry") or 0)
            pts = [(cx + rx * math.cos(a), cy + ry * math.sin(a))
                   for a in [i * 0.4 for i in range(16)]]
            for i in range(len(pts)):
                segs.append((pts[i], pts[(i + 1) % len(pts)], el.get("stroke") or ""))
        for ch in el:
            walk(ch, tx, ty)

    walk(root, 0.0, 0.0)
    return texts, segs


def _in_title_block(t: dict[str, Any]) -> bool:
    """文字落在标题栏区域（SVG 坐标 y 取反）。已知噪声区，不报。"""
    x0, y0, x1, y1 = TITLE_BLOCK
    sy0, sy1 = -y1, -y0
    return t["x0"] >= x0 - 2 and t["x1"] <= x1 + 2 and t["y0"] >= sy0 - 2 and t["y1"] <= sy1 + 2


def _seg_hits_box(p: tuple[float, float], q: tuple[float, float],
                  bx0: float, by0: float, bx1: float, by1: float) -> bool:
    for k in range(41):
        t = k / 40
        x = p[0] + (q[0] - p[0]) * t
        y = p[1] + (q[1] - p[1]) * t
        if bx0 <= x <= bx1 and by0 <= y <= by1:
            return True
    return False


def check_svg(path: str) -> dict[str, Any]:
    """检查一张导出 SVG，返回结构化结果。ok=True 表示零违规。"""
    texts, segs = _parse(path)
    violations: list[dict[str, Any]] = []

    def add(kind: str, detail: str) -> None:
        violations.append({"kind": kind, "detail": detail})

    # ---- 1. 文字两两重叠
    for i in range(len(texts)):
        a = texts[i]
        for b in texts[i + 1:]:
            if a["x0"] == b["x0"] and a["y0"] == b["y0"] and a["s"] == b["s"]:
                continue  # 同一字重复绘制（粗+细描边）
            ox = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
            oy = min(a["y1"], b["y1"]) - max(a["y0"], b["y0"])
            if ox > 0.3 and oy > 0.3:
                add("TEXT_OVERLAP",
                    f"'{a['s']}'({a['x']:.0f},{-a['y']:.0f}) x '{b['s']}'({b['x']:.0f},{-b['y']:.0f}) "
                    f"交叠 {ox:.1f}x{oy:.1f}")

    # ---- 2/3. 蓝色网名 vs 黑字 / 图形
    blue = [t for t in texts if t["fill"] == _BLUE and not _in_title_block(t)]
    black = [t for t in texts if t["fill"] != _BLUE]
    for a in blue:
        for b in black:
            if a["x0"] < b["x1"] and b["x0"] < a["x1"] and a["y0"] < b["y1"] and b["y0"] < a["y1"]:
                add("NET_VS_TEXT", f"'{a['s']}'({a['x']:.0f},{-a['y']:.0f}) 压文字 '{b['s']}'")
        bx0, bx1 = a["x0"] + 0.5, a["x1"] - 0.5
        by0, by1 = a["y0"] + 1.2, a["y1"] - 1.0
        for (p, q, st) in segs:
            horiz = abs(p[1] - q[1]) < 0.01
            if horiz and abs(p[1] - a["y"]) < 1.6:
                continue                     # 基线正下方的自身导线不算
            if _seg_hits_box(p, q, bx0, by0, bx1, by1):
                add("NET_VS_GRAPHICS",
                    f"'{a['s']}'({a['x']:.0f},{-a['y']:.0f}) 压线段 {p}→{q} stroke={st}")
                break

    # ---- 4. 黑字 vs 图形（内缩容差 1.0，只报明显嵌入）
    for a in black:
        if _in_title_block(a):
            continue
        bx0, bx1, by0, by1 = a["x0"] + 1.0, a["x1"] - 1.0, a["y0"] + 1.0, a["y1"] - 1.0
        if bx1 <= bx0 or by1 <= by0:
            continue
        for (p, q, _st) in segs:
            if _seg_hits_box(p, q, bx0, by0, bx1, by1):
                add("TEXT_VS_GRAPHICS",
                    f"'{a['s']}'({a['x']:.0f},{-a['y']:.0f}) 嵌入线段 {p}→{q}")
                break

    # ---- 5. 越出 A4 图框（原理图坐标 y ∈ [0, 825]；SVG y = −原理图 y）
    tol = 20.0                                   # A4 外框线画在 0..1170 外 ~12，容差 20 只留真正的出框
    sheet_x0, sheet_x1 = 0.0, float(SHEET_W)
    sheet_y0, sheet_y1 = 0.0, float(SHEET_H)
    for t in texts:
        gx0, gx1 = t["x0"], t["x1"]
        gy0, gy1 = -t["y1"], -t["y0"]            # 原理图 y = −svg y
        if gx0 < sheet_x0 - tol or gx1 > sheet_x1 + tol or gy0 < sheet_y0 - tol or gy1 > sheet_y1 + tol:
            add("OUT_OF_SHEET", f"文字 '{t['s']}' 越出图框 x[{gx0:.0f},{gx1:.0f}] y[{gy0:.0f},{gy1:.0f}]")
    for (p, q, _st) in segs:
        for x, y in (p, q):
            gx, gy = x, -y
            if gx < sheet_x0 - tol or gx > sheet_x1 + tol or gy < sheet_y0 - tol or gy > sheet_y1 + tol:
                add("OUT_OF_SHEET", f"线段端点 ({gx:.0f},{gy:.0f}) 越出图框")
                break

    counts: dict[str, int] = {}
    for v in violations:
        counts[v["kind"]] = counts.get(v["kind"], 0) + 1
    return {"ok": not violations, "texts": len(texts), "segments": len(segs),
            "counts": counts, "violations": violations}


def main(argv: list[str] | None = None) -> int:
    import sys
    path = (argv or sys.argv[1:])
    if not path:
        print("用法: python -m wish_mcu_agent.svg_check <svg>")
        return 2
    r = check_svg(path[0])
    print(f"texts={r['texts']} segments={r['segments']} violations={len(r['violations'])}")
    print("counts:", r["counts"])
    for v in r["violations"][:20]:
        print(" ", v["kind"], v["detail"])
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    main()
