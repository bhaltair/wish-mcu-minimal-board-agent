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


def auto_layout(half_sizes: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """按器件实际外接尺寸做行布局，返回与 half_sizes 同序的中心坐标。

    half_sizes[i] = (half_w, half_h)：器件符号外接框的半宽、半高（来自
    lib_Symbol.getGeometry 的引脚/本体范围）。行高 = 本行最高器件外接高，
    行内水平居中、器件间距 GAP_X；一行放不下或行高超过 MAX_ROW_H 就换行。
    U1（外接高 230）这种高器件自然独占一行，不会再顶出 A4 上沿——
    旧版固定 6 列网格（y=720 起、行距 130）会让 U1 的 y 外接到 835 > 825，
    触发 OBJECTOUTSIDESHEET。
    """
    items = [(hw, max(hh, MIN_HALF_H)) for hw, hh in half_sizes]
    rows: list[list[tuple[int, int]]] = []
    cur: list[tuple[int, int]] = []
    width = 0
    for hw, hh in items:
        add = 2 * hw + (GAP_X if cur else 0)
        row_h = max([2 * x[1] for x in cur] + [2 * hh])
        if cur and (width + add > SHEET_W - 2 * MARGIN or row_h > MAX_ROW_H):
            rows.append(cur)
            cur, width = [], 0
            add = 2 * hw
        cur.append((hw, hh))
        width += add
    if cur:
        rows.append(cur)

    # 先按行算出“理想中心”，再整体对齐到 5 的网格（y 对齐到行、x 对齐到器件）。
    # 实测：中心坐标不落网格（如 513 / 451）会让引脚和 stub 一起报 NETOBJECTONGRID。
    placed: list[tuple[int, int]] = []
    y_top = SHEET_H - MARGIN
    for row in rows:
        row_h = max(2 * x[1] for x in row)
        y_top -= row_h
        cy = _snap(y_top + row_h / 2)
        total = sum(2 * x[0] for x in row) + GAP_X * (len(row) - 1)
        x = (SHEET_W - total) / 2
        for hw, _ in row:
            placed.append((_snap(x + hw), cy))
            x += 2 * hw + GAP_X
        y_top -= GAP_Y
    return placed


def _snap(v: float) -> int:
    """把坐标吸附到最近的 GRID 倍数（四舍五入）。"""
    return int(round(v / GRID) * GRID)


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

    half_sizes = _symbol_half_sizes(devs, design)
    coords = auto_layout(half_sizes)
    placed: list[dict[str, Any]] = []
    for i, (c, (x, y)) in enumerate(zip(design.components.values(), coords)):
        d = devs[c.lcsc_id]
        hw, hh = half_sizes[i]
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
    layout = {p["designator"]: (p["x"], p["y"]) for p in placed}
    pins = read_pins(session, project_id, schematic, page, placed)
    wires = add_wires(session, project_id, schematic, page, design, pins, layout)

    saved = run_lceda(
        "const s = await eda.sch_Document.save(); "
        "const w = await eda.sch_SourceDocument.waitForPersistReady({projectId: " + json.dumps(project_id) + "}); "
        "return { s, w };",
        session,
    )
    return {"placed": placed, "pins": pins, "wires": wires, "saved": saved}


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
