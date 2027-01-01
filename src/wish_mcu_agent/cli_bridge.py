"""EasyEDA Pro / JLCEDA Pro 官方 CLI 桥接层。

遵循官方 easyeda-cli SKILL.md（https://github.com/easyeda/easyeda-cli-skill）：
- 会话开始时运行跨平台检测器，取绝对路径与版本，不靠记忆猜命令；
- 所有命令返回 JSON envelope，先查顶层 ok，再读 error.code / error.message；
- invoke 一律走 --code-file（--code 在长脚本下会 ENAMETOOLONG），用 --args 传参；
- 完整会话生命周期：open → 复用 sessionId → session close --destroy；
- 不关闭 origin:user 的会话，只关本 Agent 自己创建的；
- 本地 .eprj3 工程用 --mode offline（4.1.148 的 ONLINE 模式把路径塞进在线服务页
  URL hash 导入，本地工程恒 notLoaded；offline / half_offline 均可正常装载、查库与取几何）。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

SKILL_DIR = Path.home() / ".workbuddy" / "skills" / "easyeda-cli"
DETECTOR_PS1 = SKILL_DIR / "scripts" / "detect-easyeda-cli.ps1"
DETECTOR_SH = SKILL_DIR / "scripts" / "detect-easyeda-cli.sh"
_BIN_CACHE: dict[str, Any] | None = None


class CliError(RuntimeError):
    """CLI 命令顶层 ok:false 或进程调用失败。"""

    def __init__(self, command: str, error: Any):
        self.command = command
        self.error = error
        code = error.get("code") if isinstance(error, dict) else None
        msg = error.get("message") if isinstance(error, dict) else str(error)
        super().__init__(f"{command} 失败: {code or ''} {msg or ''}".strip())


def _run(args: list[str], timeout: int = 120_000) -> dict[str, Any]:
    proc = subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout / 1000 + 10,
    )
    text = (proc.stdout or "").strip()
    # 客户端会在 stdout 前打印 Electron 的 NODE_OPTIONS 提示行，取最后一行 JSON
    last = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            last = line
    if last is None:
        raise RuntimeError(f"CLI 未返回 JSON: {text[:500]} {proc.stderr[:300]}")
    res = json.loads(last)
    if isinstance(res, dict) and res.get("ok") is False:
        raise CliError(" ".join(args[:2]), res.get("error"))
    return res


def _fallback_detect() -> dict[str, Any]:
    """官方 easyeda-cli skill 未安装时的兜底：从 PATH / 常见安装路径找 CLI。"""
    candidates = ["lceda-pro", "easyeda-pro"]
    for name in candidates:
        found = shutil.which(name)
        if found:
            return {"executable": found, "edition": name, "version": None}
    known = [
        r"C:\Program Files\lceda-pro\lceda-pro.exe",
        r"C:\Program Files\LCEDA Pro\lceda-pro.exe",
        r"C:\Program Files (x86)\LCEDA Pro\lceda-pro.exe",
        r"C:\Program Files\EasyEDA Pro\easyeda-pro.exe",
        "/Applications/LCEDA Pro.app/Contents/MacOS/lceda-pro",
        "/Applications/EasyEDA Pro.app/Contents/MacOS/easyeda-pro",
    ]
    for path in known:
        if os.path.isfile(path):
            return {"executable": path, "edition": "lceda-pro", "version": None}
    raise RuntimeError("未检测到 EasyEDA Pro / JLCEDA Pro CLI；请安装客户端，或安装官方 easyeda-cli skill")


def detect_client() -> dict[str, Any]:
    """运行官方检测脚本，返回选中的发行版信息（executable / version / installDir）。

    Windows 用原生 PowerShell 检测器，避免 Git Bash 检测器在该环境下探测 WSL。
    结果在进程内缓存，避免 ReAct 循环里每次 invoke 都重复探测。
    """
    global _BIN_CACHE
    if _BIN_CACHE is not None:
        return _BIN_CACHE
    if os.name == "nt" and DETECTOR_PS1.is_file():
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
               "-File", str(DETECTOR_PS1)]
    elif DETECTOR_SH.is_file():
        cmd = ["bash", str(DETECTOR_SH)]
    else:
        return _fallback_detect()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120)
        out = proc.stdout or ""
        start, end = out.find("{"), out.rfind("}")
        if start < 0 or end <= start:
            raise RuntimeError(f"官方检测器未返回 JSON: {out[:400]} {proc.stderr[:300]}")
        data = json.loads(out[start:end + 1])
        if not data.get("ok"):
            raise RuntimeError("未检测到 EasyEDA Pro / JLCEDA Pro 桌面客户端")
        selected = data.get("selected") or (data.get("installations") or [None])[0]
        if not selected:
            raise RuntimeError("检测器未返回可用安装项")
        _BIN_CACHE = {
            "executable": selected.get("executable"),
            "edition": selected.get("distribution"),
            "installDir": selected.get("installDir"),
            "version": selected.get("version"),
            "cliCapable": selected.get("cliCapable"),
        }
        return _BIN_CACHE
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        _BIN_CACHE = _fallback_detect()
        return _BIN_CACHE


def cli_bin() -> str:
    return detect_client()["executable"]


def mode_query(bin_path: str | None = None) -> str:
    res = _run([bin_path or cli_bin(), "mode", "query"])
    return res["value"]["mode"]


def open_project(
    eprj3: str | Path,
    mode: str = "offline",
    headless: bool = True,
    bin_path: str | None = None,
) -> str:
    """打开 .eprj3 工程并返回 sessionId；后续命令复用该 id。"""
    path = Path(eprj3)
    if not path.is_file():
        raise FileNotFoundError(f"工程文件不存在: {path}")
    args = [bin_path or cli_bin(), "open", "--path", str(path),
            "--mode", mode, "--headless", "true" if headless else "false"]
    res = _run(args, timeout=180_000)
    return res["value"]["sessionId"]


def invoke(
    code: str,
    session: str,
    args: dict[str, Any] | None = None,
    timeout: int = 120_000,
    bin_path: str | None = None,
) -> dict[str, Any]:
    """执行 async 函数体；返回解析后的 JSON envelope，顶层 ok 为 False 时抛 CliError。"""
    fd, path = tempfile.mkstemp(suffix=".js", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(code)
        cmd = [bin_path or cli_bin(), "invoke", "--session", session,
               "--code-file", path, "--timeout", str(timeout)]
        if args is not None:
            cmd += ["--args", json.dumps(args, ensure_ascii=False)]
        return _run(cmd, timeout=timeout)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def close_session(session: str, bin_path: str | None = None) -> dict[str, Any]:
    """关闭本 Agent 创建的会话（--destroy 是关闭可见窗口所必需）。"""
    return _run([bin_path or cli_bin(), "session", "close",
                 "--session", session, "--destroy", "true"], timeout=60_000)


def format_validate(file: str | Path, bin_path: str | None = None) -> dict[str, Any]:
    """校验 esch2 / epcb2 / epan2 源文件内容；注意顶层 ok:true 时仍要查 value.ok。"""
    res = _run([bin_path or cli_bin(), "format", "validate", "--file", str(file)], timeout=60_000)
    val = res.get("value", {})
    if isinstance(val, dict) and val.get("ok") is False:
        raise CliError("format validate", val.get("summary") or val.get("problems"))
    return val
