"""自诊断与结构化错误：把排障从「模型推理」变成「查表 + 照抄命令」。

设计目的：任何模型（包括指令遵循较弱的国产模型）只需执行 doctor、读
next_action、照抄命令，不需要理解 EDA、不需要读 traceback、不需要猜。

对外三件事：
  doctor()   → 一键体检，每项 ok/detail/fix；能自愈的自动修并记入 auto_fixed
  inspect()  → 离线读 .eprj3，列器件/网络/图框属性，完全不依赖客户端
  WishError  → 统一错误码 + 中文现象 + 可直接复制的修复命令 + 重跑命令
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
WISH_PY = ROOT / "wish.py"

# ---------------------------------------------------------------- 错误码表（唯一事实来源）
# fix 中 {wish} 会被替换成 wish.py 的绝对路径，保证在任何 cwd 下都能照抄执行。
ERRORS: dict[str, dict[str, str]] = {
    "EDA_CLIENT_NOT_FOUND": {
        "what": "没找到嘉立创 EDA 专业版 / EasyEDA Pro 客户端的可执行文件。",
        "fix": '安装「嘉立创 EDA 专业版」客户端；或设置环境变量 EASYEDA_CLI_BIN 指向 lceda-pro.exe 后重跑 doctor',
    },
    "EDA_CLIENT_NOT_RUNNING": {
        "what": "客户端可执行文件在，但 CLI 连不上（最常见原因：客户端没启动，或启动的是在线模式）。",
        "fix": "启动「嘉立创 EDA 专业版」客户端并保持窗口打开，然后重跑 doctor",
    },
    "EDA_OPEN_FAILED": {
        "what": "open --mode offline 打开本地工程失败。",
        "fix": '确认客户端已启动、工程路径无中文与空格；然后执行 python "{wish}" doctor',
    },
    "EDA_SESSION_FAILED": {
        "what": "CLI 会话已建立，但在客户端内执行脚本失败（工程未装载、页树为空或 API 版本不符）。",
        "fix": '关闭客户端后重新打开，执行 python "{wish}" doctor 确认全绿，再重跑生成命令',
    },
    "TEMPLATE_MISSING": {
        "what": "缺少自带工程模板 templates/blank-e2e.zip 或 resources/devs.json。",
        "fix": "仓库不完整，重新 git clone 本 Skill 仓库（模板与几何缓存必须随仓库保留）",
    },
    "NODE_MISSING": {
        "what": "找不到 node，无法用离线查看器导出 SVG，ReAct 自纠正会失效。",
        "fix": "安装 Node.js 18 或更高版本，然后执行 node --version 确认",
    },
    "BROWSER_MISSING": {
        "what": "找不到 Chrome / Edge，headless SVG 导出无法启动。",
        "fix": "安装 Chrome 或 Edge 浏览器（保持默认安装位置即可）",
    },
    "VIEWER_MISSING": {
        "what": "缺少离线查看器资源（web/easyeda-viewer.html 或 tools/viewer_export.mjs）。",
        "fix": "仓库不完整，重新 git clone 本 Skill 仓库",
    },
    "RULES_MISSING": {
        "what": "缺少 rules/*.yaml 白名单或规则文件。",
        "fix": "仓库不完整，重新 git clone 本 Skill 仓库",
    },
    "SVG_EXPORT_FAILED": {
        "what": "工程已写出，但 SVG 导出失败，五类图面检测拿不到输入。",
        "fix": '执行 python "{wish}" doctor 看 VIEWER / NODE / BROWSER 三项，按对应 fix 处理后重跑生成命令',
    },
    "REQUIREMENT_REJECTED": {
        "what": "需求没通过白名单/规则门禁，Agent 已按设计拒绝生成，不会硬凑。",
        "fix": '先用 python "{wish}" validate "<需求>" 看具体是哪条规则不通过，再改需求',
    },
    "REACT_NOT_CONVERGED": {
        "what": "ReAct 跑满轮数仍有图面违规，未达到零违规验收口径。",
        "fix": '把 --react 调大后重跑（例如 --react 4）；若仍不收敛，把 reports/delivery.json 交给维护者',
    },
    "DRC_FAILED": {
        "what": "客户端原生原理图 DRC 调用失败或结果异常。",
        "fix": '执行 python "{wish}" doctor 确认客户端连接，再重跑生成命令',
    },
    "BAD_USAGE": {
        "what": "命令行参数不对。",
        "fix": '执行 python "{wish}" --help 查看用法，或执行 python "{wish}" doctor 看下一步',
    },
    "UNKNOWN": {
        "what": "出现未归类的内部错误。",
        "fix": '执行 python "{wish}" doctor 做体检；仍失败则把完整错误码与 reports/delivery.json 交给维护者',
    },
}


def wish_cmd() -> str:
    """返回 wish.py 的绝对路径（正斜杠 + 引号），保证 bash / cmd 下都能照抄。"""
    return f'python "{WISH_PY.as_posix()}"'


def _fix(code: str) -> str:
    return ERRORS.get(code, ERRORS["UNKNOWN"])["fix"].replace("{wish}", WISH_PY.as_posix())


class WishError(RuntimeError):
    """带错误码、中文现象、可照抄修复命令的异常；CLI 层不打印 traceback。"""

    def __init__(self, code: str, *, details: Any = None,
                 auto_fixed: list[str] | None = None, retry: str | None = None):
        self.code = code if code in ERRORS else "UNKNOWN"
        self.details = details
        self.auto_fixed = auto_fixed or []
        self.retry = retry
        spec = ERRORS[self.code]
        self.what_happened = spec["what"]
        self.how_to_fix = _fix(self.code)
        super().__init__(f"{self.code}: {self.what_happened}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "code": self.code,
            "what_happened": self.what_happened,
            "how_to_fix": self.how_to_fix,
            "auto_fixed": self.auto_fixed,
            "details": self.details,
            "next_action": self.retry or self.how_to_fix,
        }


def standard_command(request: str = "生成一块 STM32F103C8T6 最小系统板，USB-C 5V 供电，需要 SWD 和串口") -> str:
    return f'{wish_cmd()} "{request}" --eprj3 out/board --react 2'


def render_failure(err: WishError, as_json: bool = False) -> str:
    """给人和给模型都能读的失败输出：错误码 → 现象 → 照抄修复 → 照抄重跑。"""
    if as_json:
        return json.dumps(err.to_dict(), ensure_ascii=False, indent=2)
    lines = [
        f"== 错误码：{err.code}",
        f"== 现象：{err.what_happened}",
    ]
    if err.details:
        lines.append(f"== 细节：{str(err.details)[:400]}")
    if err.auto_fixed:
        lines.append(f"== 已自动处理：{'; '.join(err.auto_fixed)}")
    lines.append(f"== 照抄这条命令修复：{err.how_to_fix}")
    if err.retry:
        lines.append(f"== 修好后照抄这条命令重跑：{err.retry}")
    lines.append("== 排障无需推理：先跑 " + wish_cmd() + " doctor，按它的「下一步」照抄即可")
    return "\n".join(lines)


# ---------------------------------------------------------------- 体检项
def _check(id_: str, name: str, ok: bool, detail: str, code: str | None = None) -> dict[str, Any]:
    return {"id": id_, "name": name, "ok": ok, "detail": detail,
            "fix": "" if ok else _fix(code or "UNKNOWN")}


def _browser_found() -> tuple[bool, str]:
    cand = [
        os.environ.get("CHROME_PATH"),
        os.environ.get("EDGE_PATH"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/microsoft-edge",
    ]
    for p in cand:
        if p and Path(p).is_file():
            return True, p
    for n in ("google-chrome", "chromium", "microsoft-edge", "chrome"):
        p = shutil.which(n)
        if p:
            return True, p
    return False, "未找到"


def doctor(need_eda: bool = True) -> dict[str, Any]:
    """一键体检。need_eda=False 时跳过客户端连接检查（只看设计稿链路）。"""
    checks: list[dict[str, Any]] = []
    auto_fixed: list[str] = []

    checks.append(_check("python", "Python 版本", sys.version_info >= (3, 10),
                         f"{sys.version.split()[0]}（需 3.10+）"))

    node = shutil.which("node")
    node_detail = node or "未找到"
    if node:
        try:
            p = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10)
            node_detail = (p.stdout or "").strip() or node
        except (OSError, subprocess.SubprocessError):
            pass
    checks.append(_check("node", "Node.js", bool(node), node_detail, "NODE_MISSING"))

    ok_browser, br = _browser_found()
    checks.append(_check("browser", "Chrome / Edge", ok_browser, br, "BROWSER_MISSING"))

    assets = {
        "template": ROOT / "templates" / "blank-e2e.zip",
        "devs": ROOT / "resources" / "devs.json",
        "viewer_html": ROOT / "web" / "easyeda-viewer.html",
        "viewer_js": ROOT / "tools" / "viewer_export.mjs",
    }
    for key, code, label in (("template", "TEMPLATE_MISSING", "工程模板"),
                             ("devs", "TEMPLATE_MISSING", "符号几何缓存"),
                             ("viewer_html", "VIEWER_MISSING", "离线查看器 HTML"),
                             ("viewer_js", "VIEWER_MISSING", "SVG 导出脚本")):
        p = assets[key]
        checks.append(_check(key, label, p.is_file(),
                             f"{p.name} ({p.stat().st_size} bytes)" if p.is_file() else f"缺失：{p}", code))

    rules = sorted((ROOT / "rules").glob("*.yaml"))
    checks.append(_check("rules", "白名单 / 规则文件", len(rules) >= 4,
                         f"{len(rules)} 个 yaml：{', '.join(p.name for p in rules)}", "RULES_MISSING"))

    # 可自愈项 1：headless Chrome 残留 profile 锁
    profile = ROOT / ".chrome-profile"
    if profile.is_dir():
        try:
            shutil.rmtree(profile)
            auto_fixed.append("清理了残留的 .chrome-profile（headless 浏览器锁）")
        except OSError as e:
            checks.append(_check("chrome_profile", "浏览器临时目录", False,
                                 f"无法清理：{e}", "SVG_EXPORT_FAILED"))

    # 可自愈项 2：检测器缓存失效时清缓存重试
    client_ok = False
    client_detail = "跳过（本次不需要 EDA 客户端）"
    if need_eda:
        try:
            from . import cli_bridge as B
            B._BIN_CACHE = None
            det = B.detect_client()
            client_detail = f"{det.get('executable')} / {det.get('version') or '版本未知'}"
            client_ok = bool(det.get("executable"))
            try:
                mode = B.mode_query()
                client_detail += (f" / mode={mode}"
                                  + ("（生成时自动用 --mode offline 打开本地工程，无需手动切换）"
                                     if mode.upper() == "ONLINE" else ""))
            except Exception as e:                       # noqa: BLE001
                client_ok = False
                client_detail += f" / 连接失败：{str(e)[:160]}"
                B._BIN_CACHE = None
                auto_fixed.append("清除了失效的 CLI 检测器缓存")
        except Exception as e:                           # noqa: BLE001
            client_detail = f"未检测到：{str(e)[:200]}"
        checks.append(_check("eda_client", "EDA 客户端 / CLI", client_ok, client_detail,
                             "EDA_CLIENT_NOT_RUNNING" if client_ok is False and "未检测到" not in client_detail
                             else "EDA_CLIENT_NOT_FOUND"))

    failed = [c["id"] for c in checks if not c["ok"]]
    codes = {c["id"]: ("NODE_MISSING" if c["id"] == "node" else
                       "BROWSER_MISSING" if c["id"] == "browser" else
                       "VIEWER_MISSING" if c["id"] in ("viewer_html", "viewer_js") else
                       "TEMPLATE_MISSING" if c["id"] in ("template", "devs") else
                       "RULES_MISSING" if c["id"] == "rules" else
                       "EDA_CLIENT_NOT_RUNNING" if c["id"] == "eda_client" else "UNKNOWN")
             for c in checks if not c["ok"]}
    if failed:
        first = failed[0]
        next_action = _fix(codes[first])
    else:
        next_action = standard_command()

    return {
        "ok": not failed,
        "checks": checks,
        "failed": failed,
        "error_codes": codes,
        "auto_fixed": auto_fixed,
        "next_action": next_action,
    }


def render_doctor(rep: dict[str, Any], as_json: bool = False) -> str:
    if as_json:
        return json.dumps(rep, ensure_ascii=False, indent=2)
    lines = ["== 体检：" + ("全部通过" if rep["ok"] else f"{len(rep['failed'])} 项未通过")]
    for c in rep["checks"]:
        lines.append(f"  [{'OK' if c['ok'] else '!!'}] {c['name']}：{c['detail']}")
        if not c["ok"]:
            lines.append(f"        修复：{c['fix']}")
    if rep["auto_fixed"]:
        lines.append("== 已自动处理：" + "; ".join(rep["auto_fixed"]))
    lines.append(f"== 下一步（照抄这条命令）：{rep['next_action']}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 离线 inspect
_DES = re.compile(r"^[A-Z]{1,2}\d+$")
_FRAME_KEYS = ("Page Size", "Border", "Title Block")


def inspect(target: str | Path) -> dict[str, Any]:
    """离线读 .eprj3 工程：不需要客户端、不联网、不改文件。"""
    root = Path(target).resolve()
    if root.is_file() and root.suffix == ".eprj3":
        root = root.parent
    indexes = sorted(root.glob("*.eprj3"))
    if not indexes:
        raise WishError("EDA_OPEN_FAILED", details=f"目录里没有 .eprj3：{root}")
    sch_files = sorted(root.glob("sch/**/*.esch2"))
    if not sch_files:
        raise WishError("TEMPLATE_MISSING", details=f"没找到原理图页文件：{root}/sch/**/*.esch2")

    designators: set[str] = set()
    nets: set[str] = set()
    counts: dict[str, int] = {}
    frame_attrs: dict[str, str] = {}
    null_frame_attrs = 0
    for f in sch_files:
        doc = None
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if "||" not in line:
                continue
            head, body = line.split("||", 1)
            try:
                hd = json.loads(head)
                bd = json.loads(body.rstrip().rstrip("|"))
            except (ValueError, TypeError):
                continue
            if not isinstance(hd, dict) or not isinstance(bd, dict):
                continue
            t = hd.get("type", "?")
            if t == "DOCHEAD":
                doc = bd.get("docType")
                continue
            # 只统计原理图页段：库符号/封装/设备文档里的占位属性不算图面内容
            if doc != "SCH_PAGE":
                continue
            counts[t] = counts.get(t, 0) + 1
            if t == "ATTR":
                k, v = str(bd.get("key", "")), bd.get("value")
                if k == "Designator" and isinstance(v, str) and _DES.fullmatch(v):
                    designators.add(v)
                elif k == "NET" and isinstance(v, str) and v:
                    nets.add(v)
                elif k in _FRAME_KEYS:
                    if v in (None, ""):
                        null_frame_attrs += 1
                    else:
                        frame_attrs[k] = str(v)

    issues: list[str] = []
    if null_frame_attrs:
        issues.append(f"图框属性有 {null_frame_attrs} 个空值，会导致 DRC 报 OBJECTOUTSIDESHEET")
    if not designators:
        issues.append("没有读到任何器件位号，工程可能是空模板")
    return {
        "ok": not issues,
        "project": str(indexes[0]),
        "page_files": [str(f) for f in sch_files],
        "components": counts.get("COMPONENT", 0),
        "designators": sorted(designators),
        "nets": sorted(nets),
        "wires": counts.get("WIRE", 0),
        "frame_attrs": frame_attrs,
        "null_frame_attrs": null_frame_attrs,
        "issues": issues,
        "next_action": (standard_command() if issues
                        else f'{wish_cmd()} inspect "{root.as_posix()}"  # 工程已合格，可复核'),
    }


def validate(request: str) -> dict[str, Any]:
    """只跑需求解析 + 规则门禁 + 设计，不碰客户端、不写工程。"""
    from .agent import WishAgent
    from .requirements import feature_switches

    res = WishAgent().run(request)
    issues = [{"code": i.code, "severity": i.severity, "message": i.message} for i in res.issues]
    payload: dict[str, Any] = {
        "ok": res.ok,
        "request": request,
        "feature_switches": feature_switches(request),
        "issues": issues,
    }
    if res.design:
        payload["design"] = {"components": len(res.design.components),
                             "nets": len(res.design.nets),
                             "designators": sorted(res.design.components)}
    payload["next_action"] = (standard_command(request) if res.ok
                              else "需求未通过门禁；按上面 issues 里的 code 改需求，不要强行走 --eprj3")
    return payload
