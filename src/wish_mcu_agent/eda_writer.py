"""把 BoardDesign 写进嘉立创 EDA 专业版工程（需要 lceda-pro 与半离线客户端）。

流程：建/开工程 → 放器件（A4 内自动布局）→ 读引脚绝对坐标 → 按网络画正交折线 →
保存并等待落盘 → 打开画布读网表与 DRC。

已验证的坑（踩过才写）：
- 写盘与画布是两条链路：保存用 sch_SourceDocument.waitForPersistReady，
  读网表/DRC 前必须 openDocument + activateDocument + waitForDocumentReady。
- tabId 是 "<页UUID>@<工程UUID>"，不是 document UUID。
- 引脚坐标必须用 sch_SourcePrimitiveComponent.get 读回的真实值。
- 器件坐标超出 A4 图纸会报 OBJECTOUTSIDESHEET：A4 图框约 1170×825，
  自动布局按 lib_Symbol.getGeometry 的引脚外接尺寸分行，保证器件框留在图内
  （旧版固定 6 列、y=720 起，U1 外接高 230，顶端 835 会越界）。
- 连线方式：给每个引脚写一条带 net 名的短 stub（stub 从引脚坐标水平向外）。
  同名 stub 的 net 会被自动合并成一个网络——这是 EDA 的网络合并规则，不是几何连接。
  这样避免“每个网络一条水平车道”的长线方案（会跨满整张图、几何重叠/DRC 报警）。
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

from .models import BoardDesign


def run_lceda(code: str, session: str, timeout: int = 120_000) -> dict[str, Any]:
    """调用 lceda-pro invoke，返回解析后的 JSON。"""
    proc = subprocess.run(
        ["lceda-pro", "invoke", "--session", session, "--code", code, "--timeout", str(timeout)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    text = (proc.stdout or "").strip()
    last = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            last = line
    if last is None:
        raise RuntimeError(f"lceda-pro invoke 未返回 JSON: {text[:500]} {proc.stderr[:300]}")
    return json.loads(last)


# ---------------------------------------------------------------------- 布局
# A4 图框：titleBlockData 实测 Width=1170 / Height=825（图纸坐标单位 10mil）。
SHEET_W, SHEET_H = 1170, 825
MARGIN = 40        # 器件外接框离图纸边的最小距离
GAP_X, GAP_Y = 30, 24
MIN_HALF_H = 18    # 小器件（容阻）半高下限：给位号/网络名留位置
MAX_ROW_H = 240    # 单行最高 240（U1 外接高 230），超过就换行
GRID = 5           # 原理图网格 5（10mil × 5）；坐标不落网格会报 NETOBJECTONGRID
BLOCK_GAP = 20     # 两个功能区之间的间距
BLOCK_PAD = 14     # 区块边框到器件的内边距
BLOCK_TITLE_H = 24  # 区块标题行高（标题文字画在边框内顶部）

# 功能分块：每个区块一块矩形边框 + 一行区名，器件只排在自己区块内。
# 列布局沿用项目的设计结构：左列 = 电源/稳压/时钟，右列 = 主控/接口。
# (标题, 器件列表, 列号 0/1)；列内自上而下按列表顺序。
FUNCTION_BLOCKS: list[tuple[str, list[str], int]] = [
    ("A · 电源输入 USB-C 5V", ["J1", "F1", "D1", "R4", "R5", "C5"], 0),
    ("B · 稳压 3.3V", ["U2", "C6", "C7", "C12"], 0),
    ("D · 时钟 8MHz / 32.768kHz", ["Y1", "Y2", "C8", "C9", "C10", "C11"], 0),
    ("C · 主控 STM32F103C8T6", ["U1", "C1", "C2", "C3", "C4", "R1", "R2", "R3", "R7", "SW1"], 1),
    ("E · 接口 / 指示", ["U3", "J2", "J3", "R6", "D2"], 1),
]


def _snap(v: float) -> int:
    """把坐标吸附到最近的 GRID 倍数（四舍五入）。"""
    return int(round(v / GRID) * GRID)


def _measure_block(half_sizes: list[tuple[int, int]], inner_max: int) -> tuple[list[list], int, int]:
    """在给定可用宽度内折行，返回 (行列表, 块宽, 块高)。

    half_sizes[i] = (half_w, half_h)。行高 = 本行最高器件外接高；
    块宽/块高包含边框内边距与标题行。
    """
    rows: list[list[tuple[int, int]]] = []
    cur: list[tuple[int, int]] = []
    for hw, hh in half_sizes:
        hh = max(hh, MIN_HALF_H)
        row_w = sum(2 * x[0] for x in cur) + GAP_X * len(cur)
        row_h = max([2 * x[1] for x in cur] + [2 * hh])
        if cur and (row_w + 2 * hw > inner_max or row_h > MAX_ROW_H):
            rows.append(cur)
            cur = []
        cur.append((hw, hh))
    if cur:
        rows.append(cur)
    content_w = max(sum(2 * x[0] for x in r) + GAP_X * (len(r) - 1) for r in rows)
    content_h = sum(max(2 * x[1] for x in r) for r in rows) + GAP_Y * (len(rows) - 1)
    return rows, content_w + 2 * BLOCK_PAD, content_h + 2 * BLOCK_PAD + BLOCK_TITLE_H


def _place_block(rows: list[list[tuple[int, int]]], box: tuple[int, int, int, int]) -> list[tuple[int, int]]:
    """把折好的行放进区块矩形，行内居中、坐标吸附网格。"""
    x0, _, x1, y1 = box
    inner_w = x1 - x0 - 2 * BLOCK_PAD
    placed: list[tuple[int, int]] = []
    y_top = y1 - BLOCK_TITLE_H - BLOCK_PAD
    for row in rows:
        row_h = max(2 * x[1] for x in row)
        cy = _snap(y_top - row_h / 2)
        total = sum(2 * x[0] for x in row) + GAP_X * (len(row) - 1)
        cx = x0 + BLOCK_PAD + (inner_w - total) / 2
        for hw, _ in row:
            placed.append((_snap(cx + hw), cy))
            cx += 2 * hw + GAP_X
        y_top -= row_h + GAP_Y
    return placed


def block_layout(
    design: BoardDesign, half_sizes: dict[str, tuple[int, int]]
) -> tuple[list[dict[str, Any]], list[tuple[str, int, int, int, int]]]:
    """按功能分块排版。

    返回 (器件坐标, 区块边框列表)：
    - 器件坐标：[{designator, x, y, half_w, half_h}]，顺序与 design.components 一致；
    - 区块边框：[(title, x0, y0, x1, y1)]，矩形按“左下角 + 宽高”写入。
    未列入 FUNCTION_BLOCKS 的器件进“其他”块（左列底部），不漏画。
    """
    def sizes_of(des_list: list[str]) -> list[tuple[int, int]]:
        return [half_sizes[d] for d in des_list if d in half_sizes]

    assigned: dict[str, int] = {}
    col_blocks: dict[int, list[tuple[str, list[str]]]] = {0: [], 1: []}
    for title, des_list, col in FUNCTION_BLOCKS:
        members = [d for d in des_list if d in design.components]
        if not members:
            continue
        col_blocks[col].append((title, members))
        assigned.update({d: col for d in members})
    extra = [c.designator for c in design.components.values() if c.designator not in assigned]
    if extra:
        col_blocks[0].append(("其他", extra))

    # 1) 两列各占一半可用宽度：块内自动折行，尺寸按列宽约束计算
    avail = SHEET_W - 2 * MARGIN
    col_w = [(avail - BLOCK_GAP) // 2] * 2
    col_w[1] = avail - BLOCK_GAP - col_w[0]
    heights = [0, 0]
    for col in (0, 1):
        inner_max = col_w[col] - 2 * BLOCK_PAD
        for title, members in col_blocks[col]:
            sz = sizes_of(members)
            _, _, bh = _measure_block(sz, inner_max)
            heights[col] += bh
        heights[col] += BLOCK_GAP * max(0, len(col_blocks[col]) - 1)
    total_w = col_w[0] + col_w[1] + BLOCK_GAP
    total_h = max(heights)
    x0 = _snap((SHEET_W - total_w) / 2)
    col_x = [x0, x0 + col_w[0] + BLOCK_GAP]

    # 2) 逐块放置：自顶向下（y 从图纸上沿往下扣）
    coords: dict[str, tuple[int, int]] = {}
    boxes: list[tuple[str, int, int, int, int]] = []
    for col in (0, 1):
        y_top = _snap((SHEET_H + total_h) / 2)
        for title, members in col_blocks[col]:
            sz = sizes_of(members)
            rows, bw, bh = _measure_block(sz, col_w[col] - 2 * BLOCK_PAD)
            box = (col_x[col], y_top - bh, col_x[col] + col_w[col], y_top)
            boxes.append((title, *box))
            for d, (x, y) in zip([m for m in members if m in half_sizes], _place_block(rows, box)):
                coords[d] = (x, y)
            y_top -= bh + BLOCK_GAP

    if len(coords) != len(half_sizes):
        missing = set(half_sizes) - set(coords)
        raise RuntimeError(f"功能分块漏排器件: {sorted(missing)}")
    ordered = [
        {"designator": c.designator, "x": coords[c.designator][0], "y": coords[c.designator][1],
         "half_w": half_sizes[c.designator][0], "half_h": half_sizes[c.designator][1]}
        for c in design.components.values()
    ]
    return ordered, boxes


# 兼容旧调用：只给尺寸列表时的行布局（无功能分区）
def auto_layout(half_sizes: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """按器件外接尺寸做行布局（旧接口，保留给测试/调用方）。"""
    rows, _, _ = _measure_block(half_sizes, SHEET_W - 2 * MARGIN)
    box = (0, 0, SHEET_W, SHEET_H)
    return _place_block(rows, box)


# ---------------------------------------------------------------------- 器件
def _symbol_half_sizes(devs: dict[str, Any], design: BoardDesign) -> list[tuple[int, int]]:
    """从库符号几何取每个器件的外接半宽/半高（引脚范围，无引脚则退回本体）。"""
    sizes: list[tuple[int, int]] = []
    for c in design.components.values():
        d = devs[c.lcsc_id]
        pins = d.get("pins") or []
        if pins:
            xs = [p["x"] for p in pins]
            ys = [p["y"] for p in pins]
            hw, hh = max(abs(min(xs)), abs(max(xs))), max(abs(min(ys)), abs(max(ys)))
        else:
            fb = d.get("fullBBox") or {}
            hw = max(abs(fb.get("minX", 0)), abs(fb.get("maxX", 0)))
            hh = max(abs(fb.get("minY", 0)), abs(fb.get("maxY", 0)))
        sizes.append((int(hw), int(hh)))
    return sizes


def place_components(session: str, project_id: str, schematic: str, page: str, design: BoardDesign) -> list[dict[str, Any]]:
    lcsc_ids = list(dict.fromkeys(c.lcsc_id for c in design.components.values()))
    code = f"""
const ids = {json.dumps(lcsc_ids)};
const out = {{}};
for (const id of ids) {{
  try {{
    const d = await eda.lib_Device.getByLcscIds(id);
    let geo = null;
    try {{ geo = await eda.lib_Symbol.getGeometry(d.symbol.uuid, d.libraryUuid); }} catch (e) {{}}
    out[id] = {{
      name: d.name, libraryUuid: d.libraryUuid,
      pins: geo ? (geo.pins || []).map(p => ({{ x: p.x, y: p.y }})) : [],
      fullBBox: geo ? geo.fullBBox : null,
    }};
  }} catch (e) {{ out[id] = {{ error: String(e) }}; }}
}}
return out;
"""
    r = run_lceda(code, session)
    if not r.get("ok"):
        raise RuntimeError(f"器件查询失败: {r.get('error')}")
    devs: dict[str, Any] = r["value"]
    missing = [k for k, v in devs.items() if v.get("error")]
    if missing:
        raise RuntimeError(f"以下立创编号在库中查不到: {missing}")

    half_sizes = dict(zip((c.designator for c in design.components.values()),
                          _symbol_half_sizes(devs, design)))
    coords, boxes = block_layout(design, half_sizes)
    placed: list[dict[str, Any]] = []
    for c, pos in zip(design.components.values(), coords):
        x, y = pos["x"], pos["y"]
        d = devs[c.lcsc_id]
        hw, hh = half_sizes[c.designator]
        code = f"""
const r = await eda.sch_SourcePrimitiveComponent.add({{
  projectId: {json.dumps(project_id)},
  schematicName: {json.dumps(schematic)},
  pageName: {json.dumps(page)},
  libraryUuid: {json.dumps(d['libraryUuid'])},
  name: {json.dumps(d['name'])},
  x: {x}, y: {y},
  designator: {json.dumps(c.designator)},
  rotation: 0, mirror: false
}});
return r;
"""
        res = run_lceda(code, session)
        if not res.get("ok") or not res["value"].get("ok"):
            raise RuntimeError(f"放置 {c.designator} 失败: {res}")
        placed.append({"designator": c.designator, "lcsc": c.lcsc_id, "name": d["name"],
                       "primitiveId": res["value"]["value"]["primitiveId"], "x": x, "y": y,
                       "half_w": hw, "half_h": hh})
    # 区块边框 + 区名（写盘接口：矩形按“左下角 + 宽高”，文本按锚点）
    for title, bx0, by0, bx1, by1 in boxes:
        code = f"""
const r = await eda.sch_SourcePrimitiveRectangle.add({{
  projectId: {json.dumps(project_id)},
  schematicName: {json.dumps(schematic)},
  pageName: {json.dumps(page)},
  x: {bx0}, y: {by0}, width: {bx1 - bx0}, height: {by1 - by0}
}});
const t = await eda.sch_SourcePrimitiveText.add({{
  projectId: {json.dumps(project_id)},
  schematicName: {json.dumps(schematic)},
  pageName: {json.dumps(page)},
  text: {json.dumps(title)},
  x: {bx0 + BLOCK_PAD}, y: {by1 - BLOCK_TITLE_H // 2}
}});
return {{ r, t }};
"""
        res = run_lceda(code, session)
        ok = bool(res.get("ok") and res.get("value", {}).get("r", {}).get("ok")
                  and res.get("value", {}).get("t", {}).get("ok"))
        placed.append({"block": title, "x0": bx0, "y0": by0, "x1": bx1, "y1": by1, "ok": ok})
    return placed


def read_pins(session: str, project_id: str, schematic: str, page: str, placed: list[dict[str, Any]]) -> dict[str, dict[str, list[int]]]:
    """读取每个器件各引脚的绝对坐标。"""
    ids = [p["primitiveId"] for p in placed]
    code = f"""
const ids = {json.dumps(ids)};
const out = {{}};
for (const id of ids) {{
  const c = await eda.sch_SourcePrimitiveComponent.get({{ projectId: {json.dumps(project_id)}, schematicName: {json.dumps(schematic)}, pageName: {json.dumps(page)}, primitiveId: id }});
  if (!c.ok) {{ out[id] = {{ error: c }}; continue; }}
  const pins = {{}};
  for (const p of (c.value.pins || [])) pins[p.pinNumber] = [p.x, p.y];
  out[id] = {{ designator: c.value.designator, pins }};
}}
return out;
"""
    r = run_lceda(code, session)
    if not r.get("ok"):
        raise RuntimeError(f"读取引脚失败: {r.get('error')}")
    result: dict[str, dict[str, list[int]]] = {}
    for p in placed:
        info = r["value"].get(p["primitiveId"], {})
        if "error" in info:
            raise RuntimeError(f"读取 {p['designator']} 引脚失败: {info['error']}")
        result[p["designator"]] = info["pins"]
    return result


# ---------------------------------------------------------------------- 走线
STUB_LEN = 20        # 引脚向外伸出的短导线长度（SCH 坐标单位 10mil）
STUB_LEFT_MARGIN = 20  # 不越出 A4 图纸的安全边距


def _stub_for(pin_xy: list[int], comp_xy: tuple[int, int], net: str) -> list[list[int]]:
    """从引脚坐标向外画一条水平 short stub（向左或向右，按引脚在器件哪一侧）。"""
    px, py = pin_xy
    cx, _ = comp_xy
    if px < cx:
        dx = -STUB_LEN
    elif px > cx:
        dx = STUB_LEN
    else:
        dx = STUB_LEN  # 引脚在器件正中（如 F1 的两端），向右画
    return [[px, py], [px + dx, py]]


def build_stubs(design: BoardDesign, pins: dict[str, dict[str, list[int]]],
                layout: dict[str, tuple[int, int]]) -> list[dict[str, Any]]:
    """把每个已连接的引脚变成一条带网络名的短 stub。

    原理：EDA 里导线组带 net 名后，同名导线的 net 会被自动合并成同一个网络。
    已验证：给 3 个 VBUS 引脚和 5 个 VBUS_R 引脚写 stub 后，网表里确实合并为 2 个网络。
    这样避免“每个网络一条水平车道”的长线方案（会跨满整张图、几何重叠/DRC 报警）：
    每个引脚只在器件旁边引出一小段，同网名靠网络名连接即可。
    """
    # (des, pin) -> net
    pin_net: dict[tuple[str, str], str] = {}
    for net in design.nets.values():
        for port in net.ports:
            des, pin = port.split(".", 1)
            pin_net[(des, pin)] = net.name

    stubs: list[dict[str, Any]] = []
    for des, pin_map in pins.items():
        comp_xy = layout.get(des, (0, 0))
        for pin, xy in pin_map.items():
            net = pin_net.get((des, pin))
            if not net:
                continue
            stubs.append({"designator": des, "pin": pin, "net": net,
                          "line": _stub_for(xy, comp_xy, net)})
    return stubs


def add_wires(session: str, project_id: str, schematic: str, page: str, design: BoardDesign,
              pins: dict[str, dict[str, list[int]], ],
              layout: dict[str, tuple[int, int]] | None = None) -> list[dict[str, Any]]:
    results = []
    stubs = build_stubs(design, pins, layout or {})
    for s in stubs:
        code = f"""
const r = await eda.sch_SourcePrimitiveWire.add({{
  projectId: {json.dumps(project_id)},
  schematicName: {json.dumps(schematic)},
  pageName: {json.dumps(page)},
  line: {json.dumps(s["line"])},
  net: {json.dumps(s["net"])}
}});
return r;
"""
        res = run_lceda(code, session)
        ok = bool(res.get("ok") and res.get("value", {}).get("ok"))
        results.append({"net": s["net"], "designator": s["designator"], "pin": s["pin"], "line": s["line"], "ok": ok})
    return results


# ---------------------------------------------------------------------- 主流程
def write_project(session: str, project_id: str, schematic: str, page: str, tab_id: str, design: BoardDesign) -> dict[str, Any]:
    placed = place_components(session, project_id, schematic, page, design)
    parts = [p for p in placed if p.get("primitiveId")]          # 器件
    blocks = [p for p in placed if p.get("block")]              # 功能区块边框/区名
    layout = {p["designator"]: (p["x"], p["y"]) for p in parts}
    pins = read_pins(session, project_id, schematic, page, parts)
    wires = add_wires(session, project_id, schematic, page, design, pins, layout)

    saved = run_lceda(
        "const s = await eda.sch_Document.save(); "
        "const w = await eda.sch_SourceDocument.waitForPersistReady({projectId: " + json.dumps(project_id) + "}); "
        "return { s, w };",
        session,
    )
    return {"placed": parts, "blocks": blocks, "pins": pins, "wires": wires, "saved": saved}


def verify_project(session: str, page_uuid: str, project_id: str) -> dict[str, Any]:
    """打开画布读网表与 DRC。"""
    tab = f"{page_uuid}@{project_id}"
    code = f"""
const o = await eda.dmt_EditorControl.openDocument({json.dumps(page_uuid)});
const a = await eda.dmt_EditorControl.activateDocument({json.dumps(tab)});
const rd = await eda.dmt_EditorControl.waitForDocumentReady({json.dumps(tab)});
await new Promise(r => setTimeout(r, 2000));
const netlist = await eda.sch_Netlist.getNetlist('JLCEDA');
const drc = await eda.sch_Drc.check(true, false, true);
return {{ o, a, rd, netlist, drc }};
"""
    r = run_lceda(code, session, timeout=180_000)
    if not r.get("ok"):
        raise RuntimeError(f"校验失败: {r.get('error')}")
    return r["value"]


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="把设计稿写入嘉立创 EDA 工程")
    ap.add_argument("--session", required=True)
    ap.add_argument("--project", required=True)
    ap.add_argument("--schematic", default="Schematic1")
    ap.add_argument("--page", default="P1")
    ap.add_argument("--tab", required=True)
    ap.add_argument("--request", required=True)
    args = ap.parse_args(argv)

    from .agent import WishAgent

    res = WishAgent().run(args.request)
    if not res.ok or res.design is None:
        print("需求未通过校验，未写入工程：")
        for i in res.issues:
            print(f"  [{i.severity}] {i.code}: {i.message}")
        return 1
    out = write_project(args.session, args.project, args.schematic, args.page, args.tab, res.design)
    print(json.dumps({"placed": len(out["placed"]), "wires_ok": sum(1 for w in out["wires"] if w["ok"]), "wires_total": len(out["wires"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
