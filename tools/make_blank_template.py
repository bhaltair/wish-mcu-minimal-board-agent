"""从已调好的 v10 工程裁出干净模板 templates/blank-e2e.zip。

保留：
- 全部内嵌库文档（SYMBOL / FOOTPRINT / DEVICE，含 18 个白名单器件与 A4 图框）
- SCH_PAGE 的 META、页面级 ATTR、图框组件及其全部 ATTR
删除：
- 30 个设计器件的 COMPONENT 与 ATTR
- 所有 WIRE / RECTANGLE / TEXT 图元

纯磁盘行级裁剪，避免 headless 下 sch_Document.save() 偶发不落盘的问题。
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SRC = Path("C:/Users/qinmi/Documents/LCEDA-Pro/projects/wish-mcu-v10-1798776630000")
OUT = ROOT / "templates" / "blank-e2e.zip"


def parse(line: str) -> tuple[dict, dict] | None:
    if "||" not in line:
        return None
    try:
        h, b = line.split("||", 1)
        return json.loads(h), json.loads(b.rstrip("|"))
    except (ValueError, json.JSONDecodeError):
        return None


def build(src: Path, out: Path = OUT) -> None:
    sch = src / "sch" / "Schematic1" / "P1.esch2"
    lines = sch.read_text(encoding="utf-8").splitlines()
    sch_start = next(
        i for i, l in enumerate(lines)
        if (p := parse(l)) and p[1].get("docType") == "SCH_PAGE"
    )
    lib_lines = [l for l in lines[:sch_start] if parse(l) is not None]

    page_lines = lines[sch_start:]
    # 图框组件的 partId 为 pid...；其余 30 个是设计器件
    frame_ids = set()
    drop_ids = set()
    for l in page_lines:
        p = parse(l)
        if not p:
            continue
        h, b = p
        if h.get("type") == "COMPONENT":
            if str(b.get("partId", "")).startswith("pid"):
                frame_ids.add(h.get("id"))
            else:
                drop_ids.add(h.get("id"))

    keep = []
    for l in page_lines:
        p = parse(l)
        if not p:
            continue
        h, b = p
        t = h.get("type")
        if t in ("DOCHEAD", "META", "CANVAS"):
            keep.append(l)
        elif t == "COMPONENT":
            if h.get("id") in frame_ids:
                keep.append(l)
        elif t == "ATTR":
            parent = b.get("parentId") or ""
            if parent in frame_ids or (b.get("key") and not parent):
                keep.append(l)
        # WIRE / RECTANGLE / TEXT / 其它器件图元全部丢弃

    result = [l if l.endswith("|") else l + "|" for l in lib_lines + keep]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        # 工程索引文件：改名 blank-e2e
        index = next(src.glob("*.eprj3"))
        meta = json.loads(index.read_text(encoding="utf-8"))
        meta["name"] = "blank-e2e"
        z.writestr("blank-e2e.eprj3", json.dumps(meta, ensure_ascii=False, indent=2))
        for f in sorted(src.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(src).as_posix()
            if rel.endswith(".eprj3"):
                continue
            if rel == "sch/Schematic1/P1.esch2":
                z.writestr(rel, "\n".join(result) + "\n")
            elif rel.startswith(("reports/", "eprj3-intro.md")):
                continue
            else:
                z.write(f, rel)
    print(f"template: {out} ({out.stat().st_size} bytes); "
          f"removed {len(drop_ids)} components, frame={frame_ids}, page lines={len(keep)}")


if __name__ == "__main__":
    build(DEFAULT_SRC)
