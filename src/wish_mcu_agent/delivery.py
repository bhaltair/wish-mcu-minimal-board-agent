"""一站式交付：一句许愿 → 可编辑的嘉立创 EDA .eprj3 工程。

对外只暴露 generate() / prepare_template()，供 SKILL.md 指挥 Agent 调用，
也可直接 `python -m wish_mcu_agent "需求" --eprj3 out/board`。

流程（全部经官方 easyeda-cli 规范）：
  1. WishAgent 规则与白名单 → BoardDesign（唯一事实来源）
  2. 解压 templates/blank-e2e.zip（干净 A4 图框工程，无种子器件）
  3. 官方检测器 + --mode offline 打开工程
  4. 写工程 → 字号归一化 → ReAct 自纠正（SVG 五类检测 → 调布局参数 → 重写）
  5. 客户端原生原理图 DRC → 落盘报告 → 关闭会话
"""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from typing import Any

from . import cli_bridge as B
from . import eda_writer as W
from . import react as R
from .agent import WishAgent
from .diagnose import WishError, standard_command, wish_cmd

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "templates" / "blank-e2e.zip"
DEVS_CACHE = ROOT / "resources" / "devs.json"

_INIT_PAGE = """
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
return { ok: true, projectId: info.uuid, schematic: schs[0].name,
         page: page.name, tab, pageUuid: page.uuid };
"""

_NATIVE_DRC = """
const raw = await eda.sch_Drc.check(true, false, true);
const byRule = {};
for (const v of (Array.isArray(raw) ? raw : [])) {
  const k = (v.type || '?') + ':' + (v.rule || 'null');
  byRule[k] = (byRule[k] || 0) + 1;
}
return { ok: true, count: Array.isArray(raw) ? raw.length : 0, byRule };
"""


def prepare_template(out_dir: str | Path, name: str | None = None) -> Path:
    """解压干净工程模板到 out_dir，返回 .eprj3 路径；已有工程则直接复用。

    模板来自 eprj3-skill 生成、已清掉种子器件并保留标准 A4 图框属性的工程，
    目录结构为 <name>.eprj3 + sch/Schematic1/P1.esch2 + pcb/PCB1.epcb2。
    """
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    existing = next(out_dir.glob("*.eprj3"), None)
    if existing:
        return existing
    if not TEMPLATE.is_file():
        raise FileNotFoundError(f"工程模板不存在: {TEMPLATE}")
    with zipfile.ZipFile(TEMPLATE) as z:
        for member in z.infolist():
            if member.is_dir():
                continue
            target = out_dir / member.filename
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(member))
    index = next(out_dir.glob("*.eprj3"))
    proj_name = re.sub(r"[^A-Za-z0-9_-]", "-", name or out_dir.name) or "board"
    target_index = out_dir / f"{proj_name}.eprj3"
    if index != target_index:
        data = json.loads(index.read_text(encoding="utf-8"))
        data["name"] = proj_name
        target_index.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        index.unlink()
    return target_index


def generate(
    request: str,
    out_dir: str | Path,
    react_rounds: int = 2,
    devs_cache: str | Path | None = None,
    name: str | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """从一句许愿生成完整 EDA 工程，返回结果与 trace 文件路径。"""
    def log(*a: Any) -> None:
        if verbose:
            print(*a, flush=True)

    retry = standard_command(request)

    def guard(code: str, fn, *a, **kw):
        """把任何底层异常翻成带错误码/修复命令的结构化错误，杜绝靠猜排障。"""
        try:
            return fn(*a, **kw)
        except WishError:
            raise
        except Exception as e:                                  # noqa: BLE001
            raise WishError(code, details=f"{type(e).__name__}: {e}", retry=retry) from e

    W.reset_layout_params()
    log("== 1. 许愿 → 规则/白名单")
    res = WishAgent().run(request)
    if not res.ok or not res.design:
        raise WishError("REQUIREMENT_REJECTED",
                        details=[{"code": i.code, "message": i.message} for i in res.issues],
                        retry=f'{wish_cmd()} validate "{request}"')
    design = res.design
    log(f"   器件 {len(design.components)} / 网络 {len(design.nets)}")

    out_dir = Path(out_dir).resolve()
    eprj3 = guard("TEMPLATE_MISSING", prepare_template, out_dir, name=name)
    log(f"== 2. 官方检测器 + offline 打开 {eprj3.name}")
    det = guard("EDA_CLIENT_NOT_FOUND", B.detect_client)
    sid = guard("EDA_OPEN_FAILED", B.open_project, eprj3, mode="offline")
    try:
        r = guard("EDA_SESSION_FAILED", B.invoke, _INIT_PAGE, sid, timeout=120_000)
        if not r.get("ok") or not r["value"].get("ok"):
            raise WishError("EDA_SESSION_FAILED", details=r, retry=retry)
        ctx = r["value"]

        cache_path = Path(devs_cache) if devs_cache else DEVS_CACHE
        devs = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else None
        if devs is None:
            raise WishError("TEMPLATE_MISSING", details=f"符号几何缓存缺失：{cache_path}", retry=retry)
        log(f"   符号几何缓存 {len(devs or {})} 个；projectId={ctx['projectId']}")

        # 复用已有工程时清掉旧器件；图框组件无位号，clear_page 会保留它
        guard("EDA_SESSION_FAILED", R.clear_page, sid, ctx["projectId"], ctx["schematic"], ctx["page"])
        log("== 3. Act：写工程 → 字号归一化")
        guard("EDA_SESSION_FAILED", W.write_project, sid, ctx["projectId"], ctx["schematic"],
              ctx["page"], ctx["tab"], design, devs=devs)
        W.normalize_symbol_fonts(str(out_dir))

        log(f"== 4. ReAct 自纠正（max_rounds={react_rounds}）")
        try:
            trace = R.refine(sid, ctx["projectId"], ctx["schematic"], ctx["page"],
                             ctx["tab"], design, out_dir, max_rounds=react_rounds,
                             svg_out=out_dir / "reports" / "react.svg",
                             page_uuid=ctx["pageUuid"], devs=devs)
        except Exception as e:                                  # noqa: BLE001
            code = "SVG_EXPORT_FAILED" if "SVG" in str(e) or "node" in str(e).lower() else "EDA_SESSION_FAILED"
            raise WishError(code, details=f"{type(e).__name__}: {e}", retry=retry) from e
        for rd in trace["rounds"]:
            log(f"   round {rd['round']}: violations={rd.get('n_violations', '-')} "
                f"action={rd.get('action', 'adjust')}"
                + (f" error={rd['error']}" if rd.get("error") else ""))
        if not trace.get("ok"):
            raise WishError("REACT_NOT_CONVERGED",
                            details=[{k: r.get(k) for k in ("round", "n_violations", "action")}
                                     for r in trace["rounds"]],
                            retry=standard_command(request).replace("--react 2", f"--react {react_rounds + 2}"))

        log("== 5. 客户端原生原理图 DRC")
        drc = guard("DRC_FAILED", B.invoke, _NATIVE_DRC, sid, timeout=120_000)["value"]
        log(f"   DRC: {drc['byRule']}")

        result = {
            "ok": True,
            "request": request,
            "project": str(eprj3),
            "detect": det,
            "mode": "offline",
            "design": {"components": len(design.components), "nets": len(design.nets)},
            "react": trace,
            "drc": drc,
            "next_action": f'{wish_cmd()} inspect "{Path(out_dir).as_posix()}"',
        }
        report_dir = out_dir / "reports"
        report_dir.mkdir(parents=True, exist_ok=True)
        report_path = report_dir / "delivery.json"
        report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"== 完成：{eprj3}（报告 {report_path}）")
        result["report"] = str(report_path)
        return result
    finally:
        try:
            B.close_session(sid)
        except Exception as e:                                  # noqa: BLE001
            log(f"   （会话关闭失败，不影响工程结果：{str(e)[:150]}）")
