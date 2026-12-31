"""把 BoardDesign 写进嘉立创 EDA 专业版工程（需要 lceda-pro 与半离线客户端）。

流程：建/开工程 → 放器件（A4 内自动布局）→ 读引脚绝对坐标 → 按网络画正交折线 →
保存并等待落盘 → 打开画布读网表与 DRC。

已验证的坑（踩过才写）：
- 写盘与画布是两条链路：保存用 sch_SourceDocument.waitForPersistReady，
  读网表/DRC 前必须 openDocument + activateDocument + waitForDocumentReady。
- tabId 是 "<页UUID>@<工程UUID>"，不是 document UUID。
- 引脚坐标必须用 sch_SourcePrimitiveComponent.get 读回的真实值。
- 器件坐标超出 A4 图纸会报 OBJECTOUTSIDESHEET，自动布局要留在图纸内。
- 不同网络的导线一旦几何重叠会被静默并入同一 WIRE 组（短路）。
  本实现给每个网络分配互不重叠的"走线车道"，避免重叠。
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
def auto_layout(i: int) -> tuple[int, int]:
    """把第 i 个器件放进 A4 图纸内（x∈[150,900], y∈[70,720]），6 列。"""
    col, row = i % 6, i // 6
    return 150 + col * 150, 720 - row * 130


# ---------------------------------------------------------------------- 器件
def place_components(session: str, project_id: str, schematic: str, page: str, design: BoardDesign) -> list[dict[str, Any]]:
    lcsc_ids = list(dict.fromkeys(c.lcsc_id for c in design.components.values()))
    code = f"""
const ids = {json.dumps(lcsc_ids)};
const out = {{}};
for (const id of ids) {{
  try {{
    const d = await eda.lib_Device.getByLcscIds(id);
    out[id] = {{ name: d.name, libraryUuid: d.libraryUuid }};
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

    placed: list[dict[str, Any]] = []
    for i, c in enumerate(design.components.values()):
        x, y = auto_layout(i)
        d = devs[c.lcsc_id]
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
        placed.append({"designator": c.designator, "lcsc": c.lcsc_id, "name": d["name"], "primitiveId": res["value"]["value"]["primitiveId"], "x": x, "y": y})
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
def route_net_lanes(design: BoardDesign, pins: dict[str, dict[str, list[int]]]) -> dict[str, list[list[list[int]]]]:
    """为每个网络生成互不重叠的正交折线。

    每个网络一条独立水平车道 y_lane（网络序号决定，彼此差 4 单位，从 60 往下排），
    每条连接都走："竖直下到车道 → 水平 → 竖直上到目标" 三段。
    不同网络车道不同 → 水平段不会重合；竖直段只在各自引脚 x 上，也不会重合。
    """
    lanes: dict[str, list[list[list[int]]]] = {}
    for idx, net in enumerate(design.nets.values()):
        lane_y = 60 - idx * 4
        coords: list[list[int]] = []
        for port in net.ports:
            des, pin = port.split(".", 1)
            if des in pins and pin in pins[des]:
                coords.append(pins[des][pin])
        if len(coords) < 2:
            continue
        lines: list[list[list[int]]] = []
        hub = coords[0]
        for c in coords[1:]:
            sx, sy = hub
            dx, dy = c
            if sx == dx or sy == dy:
                lines.append([[sx, sy], [dx, dy]])
                continue
            lines.append([[sx, sy], [sx, lane_y]])
            lines.append([[sx, lane_y], [dx, lane_y]])
            lines.append([[dx, lane_y], [dx, dy]])
        lanes[net.name] = lines
    return lanes


def add_wires(session: str, project_id: str, schematic: str, page: str, design: BoardDesign, pins: dict[str, dict[str, list[int]]]) -> list[dict[str, Any]]:
    results = []
    lanes = route_net_lanes(design, pins)
    for net_name, lines in lanes.items():
        for line in lines:
            if len(line) < 2:
                continue
            code = f"""
const r = await eda.sch_SourcePrimitiveWire.add({{
  projectId: {json.dumps(project_id)},
  schematicName: {json.dumps(schematic)},
  pageName: {json.dumps(page)},
  line: {json.dumps(line)},
  net: {json.dumps(net_name)}
}});
return r;
"""
            res = run_lceda(code, session)
            ok = bool(res.get("ok") and res.get("value", {}).get("ok"))
            results.append({"net": net_name, "line": line, "ok": ok})
    return results


# ---------------------------------------------------------------------- 主流程
def write_project(session: str, project_id: str, schematic: str, page: str, tab_id: str, design: BoardDesign) -> dict[str, Any]:
    placed = place_components(session, project_id, schematic, page, design)
    pins = read_pins(session, project_id, schematic, page, placed)
    wires = add_wires(session, project_id, schematic, page, design, pins)

    saved = run_lceda("const s = await eda.sch_Document.save(); const w = await eda.sch_SourceDocument.waitForPersistReady(); return { s, w };", session)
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
