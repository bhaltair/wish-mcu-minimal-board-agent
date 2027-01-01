"""用官方 easyeda-cli skill 跑完整「许愿 → 生成 → ReAct → 校验」E2E。

工程模板来自 easyeda-eprj3 skill（带标准 A4 图框），编辑器操作全部经
wish_mcu_agent.cli_bridge（对齐官方 easyeda-cli SKILL.md：检测器、offline 模式、
--code-file、等待屏障、会话回收）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wish_mcu_agent import cli_bridge as B  # noqa: E402
from wish_mcu_agent import eda_writer as W  # noqa: E402
from wish_mcu_agent import react as R       # noqa: E402
from wish_mcu_agent.agent import WishAgent  # noqa: E402
from wish_mcu_agent.svg_check import check_svg  # noqa: E402

DEFAULT_REQ = "生成一块 STM32F103C8T6 最小系统板，USB-C 5V 供电，双层板，板框 60x40mm，四角 M3 安装孔，需要 SWD 和串口"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--project-dir", required=True)
    p.add_argument("--request", default=DEFAULT_REQ)
    p.add_argument("--react", type=int, default=2, help="自纠正最大轮数")
    p.add_argument("--seed-designators", default="J1,R1,D1", help="模板工程中需清掉的种子位号")
    p.add_argument("--devs-cache", default=str(ROOT.parent / "devs.json"),
                   help="本地符号几何缓存（补齐客户端离线库缺失的 LCSC 编号）")
    args = p.parse_args()

    project_dir = Path(args.project_dir)
    eprj3 = next(project_dir.glob("*.eprj3"), None)
    if not eprj3:
        raise SystemExit(f"工程中找不到 .eprj3: {project_dir}")

    print("== 1. 许愿 → 规则/白名单", flush=True)
    res = WishAgent().run(args.request)
    if not res.ok or not res.design:
        raise SystemExit(f"需求未通过: {[i.message for i in res.issues]}")
    design = res.design
    print(f"   器件 {len(design.components)} / 网络 {len(design.nets)}", flush=True)

    print("== 2. 官方检测器 + 打开工程（offline）", flush=True)
    det = B.detect_client()
    print(f"   {det['edition']} {det['version']} mode={B.mode_query()}", flush=True)
    sid = B.open_project(eprj3, mode="offline")
    print(f"   session={sid}", flush=True)

    try:
        print("== 3. 初始化页 + 读取官方符号几何", flush=True)
        init = R.activate_page.__doc__  # noqa: F841
        r = B.invoke("""
let info = null, pages = null;
for (let i = 0; i < 40; i++) {
  await eda.dmt_Project.waitForReady();
  pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
  info = await eda.dmt_Project.getCurrentProjectInfo();
  if (Array.isArray(pages) && pages.length && info && info.uuid) break;
  await new Promise(r => setTimeout(r, 500));
}
if (!info || !Array.isArray(pages) || !pages.length) return { ok: false, err: 'project not loaded' };
const schs = await eda.dmt_Schematic.getAllSchematicsInfo();
const page = pages.find(x => x.name === 'P1') || pages[0];
const tab = await eda.dmt_EditorControl.openDocument(page.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(tab);
await eda.dmt_EditorControl.activateDocument(tab);
return { ok: true, projectId: info.uuid, schematic: schs[0].name, page: page.name, tab, pageUuid: page.uuid };
""", sid, timeout=120_000)
        if not r.get("ok") or not r["value"].get("ok"):
            raise RuntimeError(f"工程初始化失败: {r}")
        ctx = r["value"]
        print(f"   projectId={ctx['projectId']} tab={ctx['tab']}", flush=True)

        devs = json.loads(Path(args.devs_cache).read_text(encoding="utf-8")) if Path(args.devs_cache).is_file() else None
        print(f"== 4. Act：清模板种子 → 写许愿工程（符号几何缓存 {len(devs or {})} 个）", flush=True)
        seeds = {s for s in args.seed_designators.split(",") if s}
        if seeds:
            R.clear_page(sid, ctx["projectId"], ctx["schematic"], ctx["page"], seeds)
        W.write_project(sid, ctx["projectId"], ctx["schematic"], ctx["page"],
                        ctx["tab"], design, devs=devs)
        W.normalize_symbol_fonts(str(project_dir))

        print(f"== 5. ReAct 自纠正（max_rounds={args.react}）", flush=True)
        trace = R.refine(sid, ctx["projectId"], ctx["schematic"], ctx["page"],
                         ctx["tab"], design, project_dir, max_rounds=args.react,
                         svg_out=project_dir / "reports" / "react.svg",
                         page_uuid=ctx["pageUuid"], devs=devs)
        for rd in trace["rounds"]:
            print(f"   round {rd['round']}: violations={rd['n_violations']} action={rd['action']}", flush=True)

        print("== 6. 官方 CLI 原生 DRC", flush=True)
        drc = B.invoke("""
const raw = await eda.sch_Drc.check(true, false, true);
const byRule = {};
for (const v of (Array.isArray(raw) ? raw : [])) { const k = (v.type||'?')+':'+(v.rule||'null'); byRule[k]=(byRule[k]||0)+1; }
return { ok: true, byRule, count: Array.isArray(raw) ? raw.length : 0 };
""", sid, timeout=120_000)
        print(f"   DRC: {drc['value']['byRule']}", flush=True)

        out = {
            "request": args.request,
            "detect": det,
            "mode": "offline",
            "session": sid,
            "design": {"components": len(design.components), "nets": len(design.nets)},
            "react": trace,
            "drc": drc["value"],
        }
        (project_dir / "reports" / "e2e-official-cli.json").parent.mkdir(parents=True, exist_ok=True)
        (project_dir / "reports" / "e2e-official-cli.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print("== 完成，trace 已落盘", flush=True)
        return 0 if trace["ok"] else 1
    finally:
        B.close_session(sid)


if __name__ == "__main__":
    raise SystemExit(main())
