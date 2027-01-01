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
import math
import subprocess
from typing import Any

from .models import BoardDesign


def run_lceda(code: str, session: str, timeout: int = 120_000) -> dict[str, Any]:
    """调用 lceda-pro invoke，返回解析后的 JSON。"""
    # 代码超过 ~12000 字符走 --code-file，避开 Windows 命令行长度上限（~32KB）
    if len(code) > 12000:
        import os
        import tempfile

        fd, path = tempfile.mkstemp(suffix=".js", text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(code)
            cmd = ["lceda-pro", "invoke", "--session", session, "--code-file", path, "--timeout", str(timeout)]
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
    else:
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
# 图框右下角有标题栏（占用 [460,1160] × [10,190]），功能区块只排在其上方。
SHEET_W, SHEET_H = 1170, 825
MARGIN = 40        # 器件外接框离图纸边的最小距离
GRID = 5           # 原理图网格 5（10mil × 5）；坐标不落网格会报 NETOBJECTONGRID
STUB_LEN = 35      # stub 基础长度；实际按 compute_stub_lengths 逐器件加长（按真实字宽算）
GAP_X = 20         # 同行相邻器件的间距 = 两侧 stub 尖端之间的净空（>=20 才不会被看成连成一条线）
ROW_GAP = 8        # 行间距
BLOCK_GAP = 8      # 两个功能区之间的间距（列间也是它）
BLOCK_PAD = 8      # 区块边框到器件的内边距
BLOCK_TITLE_H = 32  # 区块标题带高度：标题文字 + 首行器件伸出本体的位号（U1/U3 位号在本体上方 ~23）
BLOCK_TITLE_DY = 13  # 区块标题文字基线距区块上沿的距离（字顶留 ~3 净空，不贴框线）
MIN_HALF_H = 18    # 小器件（容阻）半高下限：给位号/网名留位置
MAX_ROW_H = 240    # 单行最高 240（U1 外接高 230），超过就换行
VERTICAL_ROTATION = 90  # （可选）两脚器件竖放时的旋转角；当前全部横放，保留给特殊场景
VERTICAL_CATEGORIES: set[str] = set()   # 需要竖放的器件类别：当前无（竖放后网名上下伸出，行距要求过高）
OVERLAY_CATEGORIES: set[str] = set()
TITLE_BLOCK = (460, 10, 1160, 190)      # 标题栏占位（x0,y0,x1,y1），区块不得进入
STUB_OVERRIDES = {"J1": 100}  # 引脚号特别长的器件（USB-C 的 A1B12…）加长 stub，让网名避开引脚号
HEADER_EXTRA_H = 12           # 排针（header）的位号/型号文字画在符号下方，多留一点行高
SWITCH_EXTRA_H = 16           # 轻触开关（switch）型号下移 40 后要伸进行间空隙，行高多留 16 兜住
FLOAT_W = 400                 # 放在左下角（标题栏左侧）的区块宽度
# ---- 网名/stub 长度模型 -------------------------------------------------
# 蓝色网名的文字宽度（原理图字号 8：ASCII 约 0.56em/字符）；网名挂在 stub 中点，
# 左侧引脚的网名从 stub 中点向右生长，会越过 stub 压到引脚号/本体——所以
# 每个器件按“它这一侧最长网名 + 引脚号占位 + 本体边缘”算所需 stub 长度。
LABEL_CHAR_W = 4.48            # 粗略字符宽度（fs=8 的 0.56em），仅作兜底/无法查表时使用
STUB_NUM_GAP = 5.0             # 网名末端离引脚号的最小间隙
# Arial/Helvetica 字宽表（AFM advance / 1000 em）：大写字母和数字实际比 0.56em 宽（如 O=0.778em），
# 用 0.56 恒宽会低估网名宽度 → 网名末端越过预留位置压到引脚号上。
_ARIAL_W = {
    " ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667, "'": 191,
    "(": 333, ")": 333, "*": 389, "+": 584, ",": 278, "-": 333, ".": 278, "/": 278,
    "0": 556, "1": 556, "2": 556, "3": 556, "4": 556, "5": 556, "6": 556, "7": 556, "8": 556, "9": 556,
    ":": 278, ";": 278, "<": 584, "=": 584, ">": 584, "?": 556, "@": 1015,
    "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778, "H": 722, "I": 278,
    "J": 500, "K": 667, "L": 556, "M": 833, "N": 722, "O": 778, "P": 667, "Q": 778, "R": 722,
    "S": 667, "T": 611, "U": 722, "V": 667, "W": 944, "X": 667, "Y": 667, "Z": 611,
    "[": 278, "\\": 278, "]": 278, "^": 469, "_": 556, "`": 333,
    "a": 556, "b": 556, "c": 500, "d": 556, "e": 556, "f": 278, "g": 556, "h": 556, "i": 222,
    "j": 222, "k": 500, "l": 222, "m": 833, "n": 556, "o": 556, "p": 556, "q": 556, "r": 333,
    "s": 500, "t": 278, "u": 556, "v": 500, "w": 722, "x": 500, "y": 500, "z": 500,
    "{": 334, "|": 260, "}": 334, "~": 584,
}


def text_width(s: str, fs: float = 8.0) -> float:
    """按 Arial 字宽表算文字渲染宽度（CJK 按 1em）。原理图网名/引脚号/型号都用它。"""
    return sum(fs if ord(ch) > 0x2e80 else fs * _ARIAL_W.get(ch, 556) / 1000.0 for ch in s)
STUB_BODY_GAP = 2.0            # 无引脚号占位的两脚/被动器件：网名末端离本体边缘的间隙
NUM_PIN_CATEGORIES = {"mcu", "regulator", "serial", "header", "connector", "switch"}
SWITCH_VALUE_DROP = 40         # 轻触开关的型号文字默认压在下面两个引脚行上，下移 40 让开网名
SWITCH_DESIGNATOR_RAISE = 26   # 轻触开关的位号上移到顶排引脚号之上（默认位置会与“1 SW1 2”挤在一行）
# 属性坐标 y 与渲染出的文字基线差 3.2（viewer 把文字在属性锚点上方 3.2 处落笔），
# 所以“基线离本体下沿 CLEAR” 实际字顶净空 = CLEAR - 9.44。
NAME_BELOW_CLEAR = 12.5        # 短本体器件：型号（Name）放到本体下沿以下，字顶离本体边框净空 ~3
NAME_BELOW_CATEGORIES = {"tvs", "crystal_hse", "crystal_lse", "regulator"}
# 位号在本体上方左侧的器件（IC/连接器/排针）：型号（Name）摆到位号右侧同一行，
# 避免挂在本体下方去压下一行的位号/网名（下方空间只有一行行距）。
NAME_BESIDE_CATEGORIES = {"connector", "header", "mcu"}
NAME_BESIDE_GAP = 8.0          # 型号与位号之间的水平净空
_STUB_BY_DES: dict[str, int] = {}   # place_components 计算出的每器件 stub 长度（含 STUB_OVERRIDES）

# ---- 可调布局参数（ReAct 自纠正循环在轮间覆盖）---------------------------------
# 上面的布局/文字常量是默认值；LAYOUT 保存当前生效值。函数体内一律用 P(name) 读取，
# set_layout_params() 覆盖、reset_layout_params() 复位——react.py 每轮按检测结果调整。
_TUNABLE = (
    "STUB_LEN", "GAP_X", "ROW_GAP", "BLOCK_GAP", "BLOCK_PAD", "BLOCK_TITLE_H",
    "BLOCK_TITLE_DY", "MIN_HALF_H", "MAX_ROW_H", "HEADER_EXTRA_H", "SWITCH_EXTRA_H",
    "STUB_NUM_GAP", "NAME_BELOW_CLEAR", "NAME_BESIDE_GAP",
    "SWITCH_VALUE_DROP", "SWITCH_DESIGNATOR_RAISE",
)
LAYOUT: dict[str, float] = {}


def P(name: str) -> float:
    """读当前生效的布局参数（未被覆盖时回落到模块默认常量）。"""
    if name in LAYOUT:
        return LAYOUT[name]
    return globals()[name]


def set_layout_params(**overrides: float) -> dict[str, float]:
    """覆盖布局参数，返回本次实际发生变化的项（新值）。"""
    changed: dict[str, float] = {}
    for k, v in overrides.items():
        if k not in _TUNABLE:
            raise KeyError(f"不可调参数: {k}（可选: {', '.join(_TUNABLE)}）")
        if P(k) != v:
            changed[k] = v
        LAYOUT[k] = v
    return changed


def reset_layout_params() -> None:
    LAYOUT.clear()



def stub_len_for(designator: str | None) -> int:
    """该器件（当前设计）实际使用的 stub 长度。"""
    d = designator or ""
    return _STUB_BY_DES.get(d, STUB_OVERRIDES.get(d, P("STUB_LEN")))


def compute_stub_lengths(design: BoardDesign, devs: dict[str, Any]) -> dict[str, int]:
    """按符号几何与每个引脚上的网名，算出每器件需要的 stub 长度（向上取 GRID 整数倍）。"""
    pin_net: dict[tuple[str, str], str] = {}
    for net in design.nets.values():
        for port in net.ports:
            des, pin = port.split(".", 1)
            pin_net[(des, pin)] = net.name
    out: dict[str, int] = {}
    for c in design.components.values():
        des = c.designator
        base = STUB_OVERRIDES.get(des, P("STUB_LEN"))
        dev = devs.get(c.lcsc_id) or {}
        raw = dev.get("pins") or []
        if not raw:
            out[des] = base
            continue
        pinmap = {(p.get("n") or p.get("pinNumber")): (p["x"], p["y"]) for p in raw}
        pts = [(p["x"], p["y"]) for p in raw]
        hw = max(abs(x) for x, _ in pts)
        bbox = dev.get("bodyBBox") or {}
        if bbox.get("minX") is not None:
            body_l = max(0.0, -float(bbox["minX"]))
        else:
            pin_len = max([float(p.get("len") or 10) for p in raw] + [10.0])
            body_l = max(0.0, hw - pin_len)
        need = float(base)
        for (d2, pin), netname in pin_net.items():
            if d2 != des:
                continue
            w = text_width(netname)
            xy = pinmap.get(pin)
            if xy is None:
                # 合并焊盘（如 USB-C 的 A1B12/A4B9）在原始符号里找不到同名引脚：按最保守位置估
                if c.category in NUM_PIN_CATEGORIES:
                    keep = body_l + 0.5 + text_width(pin) + P("STUB_NUM_GAP")
                else:
                    keep = body_l + STUB_BODY_GAP
                need = max(need, 2.0 * (w + keep - hw))
                continue
            line = _stub_for([xy[0], xy[1]], (0, 0), netname, None, False, pts, 1)
            dx = line[1][0] - line[0][0]
            if dx < 0:   # 左侧引脚：网名向右生长，会撞到引脚号/本体
                if c.category in NUM_PIN_CATEGORIES:
                    keep = body_l + 0.5 + text_width(pin) + P("STUB_NUM_GAP")
                else:
                    keep = body_l + STUB_BODY_GAP
                need = max(need, 2.0 * (w + keep + xy[0]))
        out[des] = max(base, int(math.ceil(need / GRID - 1e-9) * GRID))
    return out

# 功能分块：每个区块一块矩形边框 + 一行区名，器件只排在自己区块内。
# 列布局：左列 = 电源输入/稳压/时钟，右列 = 主控/接口。
# (标题, 器件列表, 列号 0/1)；列内自上而下按列表顺序，块内按行自动折行。
FUNCTION_BLOCKS: list[tuple[str, list[str], int]] = [
    ("A · 电源输入 USB-C 5V", ["J1", "F1", "D1", "R4", "R5", "C5"], 0),
    ("B · 稳压 3.3V", ["U2", "C6", "C7", "C12"], 0),
    ("D · 时钟 8MHz / 32.768kHz", ["Y1", "C8", "C9", "Y2", "C10", "C11"], 0),
    ("C · 主控 STM32F103C8T6", ["U1", "SW1", "C1", "C2", "C3", "C4", "R1", "R2", "R3"], 1),
    ("E · 接口 / 指示", ["U3", "R6", "D2"], 1),
    ("F · 调试 / 串口排针", ["J2", "J3"], -1),   # -1 = 左下方块（标题栏左侧）
]


def _snap(v: float) -> int:
    """把坐标吸附到最近的 GRID 倍数（四舍五入）。"""
    return int(round(v / GRID) * GRID)


def _effective_half(hw: int, hh: int, rotate: bool) -> tuple[int, int]:
    """器件占位半宽/半高。

    两侧各预留 P("STUB_LEN") 给引脚短线和蓝色网名（网名画在 stub 上方）；
    半高不低于 P("MIN_HALF_H")，保证上下行之间有位号/文字的位置。
    """
    if rotate:
        return (max(hh, P("MIN_HALF_H")), max(hw, P("MIN_HALF_H")) + P("STUB_LEN"))
    return (hw + P("STUB_LEN"), max(hh, P("MIN_HALF_H")))


def _measure_block(half_sizes: list[tuple[int, int]], inner_max: int,
                   rotates: list[bool] | None = None,
                   extras: list[tuple[int, int]] | None = None) -> tuple[list[list], int, int]:
    """在给定可用宽度内按行折排，返回 (行列表, 块宽, 块高)。

    half_sizes[i] = (half_w, half_h)（原始符号尺寸）；rotates[i] 表示该器件竖放；
    extras[i] = (pad_left, pad_right) 为额外留白（当前恒为 0，占位宽已含 stub）。
    行高 = 本行最高器件外接高；超过 inner_max 或行高上限就另起一行。
    """
    rotates = rotates or [False] * len(half_sizes)
    extras = extras or [(0, 0)] * len(half_sizes)
    rows: list[list[tuple[int, int, bool, int, int]]] = []
    cur: list[tuple[int, int, bool, int, int]] = []
    for (hw, hh), rot, (pl, pr) in zip(half_sizes, rotates, extras):
        ehw, ehh = _effective_half(hw, hh, rot)
        row_w = sum(2 * x[0] + x[3] + x[4] for x in cur) + P("GAP_X") * len(cur)
        row_h = max([2 * x[1] for x in cur] + [2 * ehh])
        if cur and (row_w + 2 * ehw + pl + pr > inner_max or row_h > P("MAX_ROW_H")):
            rows.append(cur)
            cur = []
        cur.append((ehw, ehh, rot, pl, pr))
    if cur:
        rows.append(cur)
    content_w = max(sum(2 * x[0] + x[3] + x[4] for x in r) + P("GAP_X") * (len(r) - 1) for r in rows)
    content_h = sum(max(2 * x[1] for x in r) for r in rows) + P("ROW_GAP") * (len(rows) - 1)
    return rows, content_w + 2 * P("BLOCK_PAD"), content_h + 2 * P("BLOCK_PAD") + P("BLOCK_TITLE_H")


def _place_block(rows: list[list[tuple]], box: tuple[int, int, int, int]) -> list[tuple[int, int]]:
    """把折好的行放进区块矩形，行内居中、坐标吸附网格。"""
    x0, _, x1, y1 = box
    inner_w = x1 - x0 - 2 * P("BLOCK_PAD")
    placed: list[tuple[int, int]] = []
    y_top = y1 - P("BLOCK_TITLE_H") - P("BLOCK_PAD")
    for row in rows:
        row_h = max(2 * x[1] for x in row)
        cy = _snap(y_top - row_h / 2)
        total = sum(2 * x[0] + x[3] + x[4] for x in row) + P("GAP_X") * (len(row) - 1)
        cx = x0 + P("BLOCK_PAD") + (inner_w - total) / 2
        for ehw, _, _, pl, pr in row:
            cx += pl
            placed.append((_snap(cx + ehw), cy))
            cx += 2 * ehw + pr + P("GAP_X")
        y_top -= row_h + P("ROW_GAP")
    return placed


def _side_label_pad(ndots: int, category: str = "", right_pins: bool = True,
                    designator: str | None = None, left_only: bool = False) -> tuple[int, int]:
    """器件左右两侧的额外留白。

    占位半宽已统一加 P("STUB_LEN")（stub + 画在其上方的网名）；个别器件
    （STUB_OVERRIDES）需要更长的 stub 时，把加长部分作为额外留白。
    单列引脚全在器件一侧（J2/J3 排针整列在左）时，stub 只往那一侧伸，
    加长部分只加在该侧，否则两根排针挤不进一行、区块被撑高。
    """
    extra = max(0, stub_len_for(designator) - P("STUB_LEN"))
    if left_only:
        return (extra, 0)
    return (extra, extra)


def block_layout(
    design: BoardDesign, half_sizes: dict[str, tuple[int, int]],
    ndots: dict[str, int] | None = None,
    right_pins: dict[str, bool] | None = None,
    left_only: dict[str, bool] | None = None,
) -> tuple[list[dict[str, Any]], list[tuple[str, int, int, int, int]]]:
    """按功能分块排版。

    返回 (器件坐标, 区块边框列表)：
    - 器件坐标：[{designator, x, y, half_w, half_h, rotate}]，顺序与 design.components 一致；
    - 区块边框：[(title, x0, y0, x1, y1)]，矩形按“左下角 + 宽高”写入。
    未列入 FUNCTION_BLOCKS 的器件进“其他”块（左列底部），不漏画。
    两列各占一半宽度，块内自动折行；若某个块落进右下角标题栏区域会直接报错。
    """
    right_pins = right_pins or {}

    def parts_of(des_list: list[str]):
        members = [d for d in des_list if d in half_sizes]
        sz = []
        for d in members:
            hw, hh = half_sizes[d]
            if "header" == design.components[d].category:
                hh += P("HEADER_EXTRA_H")
            elif "switch" == design.components[d].category:
                hh += P("SWITCH_EXTRA_H")
            sz.append((hw, hh))
        rots = [design.components[d].category in VERTICAL_CATEGORIES for d in members]
        ex = [_side_label_pad((ndots or {}).get(d, 0), design.components[d].category,
                              right_pins.get(d, True), d,
                              (left_only or {}).get(d, False)) for d in members]
        return members, sz, rots, ex

    assigned: dict[str, int] = {}
    col_blocks: dict[int, list[tuple[str, list[str]]]] = {0: [], 1: [], -1: []}
    for title, des_list, col in FUNCTION_BLOCKS:
        members = [d for d in des_list if d in design.components]
        if not members:
            continue
        col_blocks[col].append((title, members))
        assigned.update({d: col for d in members})
    extra = [c.designator for c in design.components.values() if c.designator not in assigned]
    if extra:
        col_blocks[0].append(("其他", extra))

    avail = SHEET_W - 2 * MARGIN
    col_w = [(avail - P("BLOCK_GAP")) // 2, 0]
    col_w[1] = avail - P("BLOCK_GAP") - col_w[0]

    heights = [0, 0]
    pl: dict[str, int] = {}
    for col in (0, 1):
        for title, members in col_blocks[col]:
            _, sz, rots, ex = parts_of(members)
            _, _, bh = _measure_block(sz, col_w[col] - 2 * P("BLOCK_PAD"), rots, ex)
            pl[title] = bh
            heights[col] += bh
        heights[col] += P("BLOCK_GAP") * max(0, len(col_blocks[col]) - 1)

    total_w = col_w[0] + col_w[1] + P("BLOCK_GAP")
    x0 = _snap((SHEET_W - total_w) / 2)
    col_x = [x0, x0 + col_w[0] + P("BLOCK_GAP")]

    coords: dict[str, tuple[int, int]] = {}
    boxes: list[tuple[str, int, int, int, int]] = []
    float_top = None
    for col in (0, 1):
        y_top = _snap(SHEET_H - MARGIN)   # 每列贴顶：列高 > 可用高度时上沿不越出图框
        for title, members in col_blocks[col]:
            bh = pl[title]
            _, sz, rots, ex = parts_of(members)
            rows, bw, _ = _measure_block(sz, col_w[col] - 2 * P("BLOCK_PAD"), rots, ex)
            box = (col_x[col], y_top - bh, col_x[col] + col_w[col], y_top)
            for d, (x, y) in zip(members, _place_block(rows, box)):
                coords[d] = (x, y)
            boxes.append((title, *box))
            y_top -= bh + P("BLOCK_GAP")
        if col == 0:
            float_top = y_top   # y_top 已扣掉一个 P("BLOCK_GAP")，直接作为下方 float 块的上沿
    # 左下方块（col == -1）：窄一些，避开右下角标题栏
    for title, members in col_blocks[-1]:
        _, sz, rots, ex = parts_of(members)
        rows, bw, bh = _measure_block(sz, FLOAT_W - 2 * P("BLOCK_PAD"), rots, ex)
        box = (MARGIN, float_top - bh, MARGIN + FLOAT_W, float_top)
        for d, (x, y) in zip(members, _place_block(rows, box)):
            coords[d] = (x, y)
        boxes.append((title, *box))
        float_top -= bh + P("BLOCK_GAP")

    tx0, ty0, tx1, ty1 = TITLE_BLOCK
    for title, bx0, by0, bx1, by1 in boxes:
        if bx0 < tx1 and bx1 > tx0 and by0 < ty1 and by1 > ty0:
            raise RuntimeError(f"区块 {title} 压住图框标题栏: x[{bx0},{bx1}] y[{by0},{by1}]")

    if len(coords) != len(half_sizes):
        missing = set(half_sizes) - set(coords)
        raise RuntimeError(f"功能分块漏排器件: {sorted(missing)}")
    ordered = [
        {"designator": c.designator, "x": coords[c.designator][0], "y": coords[c.designator][1],
         "half_w": half_sizes[c.designator][0], "half_h": half_sizes[c.designator][1],
         "rotate": c.category in VERTICAL_CATEGORIES}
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
    """从库符号几何取每个器件的外接半宽/半高（引脚范围与本体取大者）。

    只按引脚范围算会把"本体比引脚 span 大"的符号（实测 CH340E：本体 ±32、引脚 ±20）
    的行高估小 12，器件上下伸出区块边框；所以与 bodyBBox 取 max。
    """
    sizes: list[tuple[int, int]] = []
    for c in design.components.values():
        d = devs[c.lcsc_id]
        pins = d.get("pins") or []
        if pins:
            xs = [p["x"] for p in pins]
            ys = [p["y"] for p in pins]
            hw, hh = max(abs(min(xs)), abs(max(xs))), max(abs(min(ys)), abs(max(ys)))
        else:
            hw = hh = 0
        bb = d.get("bodyBBox") or {}
        if bb:
            hw = max(hw, abs(bb.get("minX", 0)), abs(bb.get("maxX", 0)))
            hh = max(hh, abs(bb.get("minY", 0)), abs(bb.get("maxY", 0)))
        if not pins and not bb:
            fb = d.get("fullBBox") or {}
            hw = max(abs(fb.get("minX", 0)), abs(fb.get("maxX", 0)))
            hh = max(abs(fb.get("minY", 0)), abs(fb.get("maxY", 0)))
        sizes.append((int(hw), int(hh)))
    return sizes


def place_components(session: str, project_id: str, schematic: str, page: str, design: BoardDesign,
                     devs: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """放器件。devs 为符号几何缓存 {lcsc_id: {name, libraryUuid, pins, fullBBox, bodyBBox}}；
    省略时从库查询（需要 ONLINE 会话；OFFLINE 只能走缓存）。"""
    lcsc_ids = list(dict.fromkeys(c.lcsc_id for c in design.components.values()))
    if devs is None:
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
      pins: geo ? (geo.pins || []).map(p => ({{ x: p.x, y: p.y, n: p.pinNumber, side: p.side, len: p.length }})) : [],
      fullBBox: geo ? geo.fullBBox : null,
      bodyBBox: geo ? geo.bodyBBox : null,
    }};
  }} catch (e) {{ out[id] = {{ error: String(e) }}; }}
}}
return out;
"""
        r = run_lceda(code, session)
        if not r.get("ok"):
            raise RuntimeError(f"器件查询失败: {r.get('error')}")
        devs = r["value"]
    missing = [k for k in lcsc_ids if k not in devs or (devs.get(k) or {}).get("error")]
    if missing:
        raise RuntimeError(f"以下立创编号在库中查不到（OFFLINE 会话请传符号几何缓存 devs）: {missing}")

    half_sizes = dict(zip((c.designator for c in design.components.values()),
                          _symbol_half_sizes(devs, design)))
    # 按“最长网名 + 引脚号占位 + 本体边缘”算每个器件需要的 stub 长度，写入模块级表
    global _STUB_BY_DES
    _STUB_BY_DES = compute_stub_lengths(design, devs)
    # 需要左右留白网络名文字的器件：横向摆放且引脚不都在中心线上的多脚器件
    # （IC/连接器/按键/稳压/UART）。两脚横放的 F1/D1 用 LABEL_HALF_PAD 已留足。
    ndots: dict[str, int] = {}
    right_pins: dict[str, bool] = {}
    left_only: dict[str, bool] = {}
    for c in design.components.values():
        d = devs[c.lcsc_id]
        ps = d.get("pins") or []
        xs = {p["x"] for p in ps}
        if ps and c.category not in VERTICAL_CATEGORIES and len(xs) > 1:
            ndots[c.designator] = len(ps)
            # 符号右侧是否有引脚（决定右边界是否需要留网名文字的位置）
            right_pins[c.designator] = any(p["x"] > 0 for p in ps)
        # 单列引脚全在中心轴一侧：stub 只往该侧伸，加长留白也只加该侧（J2/J3 整列在左）
        if ps and len(xs) == 1:
            x0 = next(iter(xs))
            if x0 < 0:
                left_only[c.designator] = True
            elif x0 > 0:
                pass  # 整列在右：对称留白已够（当前无此形态）
    coords, boxes = block_layout(design, half_sizes, ndots, right_pins, left_only)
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
  rotation: {VERTICAL_ROTATION if pos.get("rotate") else 0}, mirror: false
}});
return r;
"""
        res = run_lceda(code, session)
        if not res.get("ok") or not res["value"].get("ok"):
            raise RuntimeError(f"放置 {c.designator} 失败: {res}")
        pid = res["value"]["value"]["primitiveId"]
        placed.append({"designator": c.designator, "lcsc": c.lcsc_id, "name": d["name"],
                       "primitiveId": pid, "x": x, "y": y,
                       "half_w": hw, "half_h": hh, "rotate": bool(pos.get("rotate"))})
        # LED 符号的位号属性默认坐标是 null（画布实测 R4 会在 (x+10,y)，LED 没有），
        # viewer 因此不渲染 D2 位号。统一把“竖放器件”的位号摆到器件右侧中部。
        if c.category == "led":
            run_lceda(f"""
const r = await eda.sch_SourcePrimitiveComponent.updateAttribute({{
  projectId: {json.dumps(project_id)}, schematicName: {json.dumps(schematic)}, pageName: {json.dumps(page)},
  primitiveId: {json.dumps(pid)}, key: 'Designator', x: {x + 15}, y: {y}, valueVisible: true
}});
return r;
""", session)
        # 轻触开关：位号默认与顶排引脚号挤在一行、型号文字默认画在下方两个引脚行上
        # （会与 GND 网名重叠）。位号上移 SWITCH_DESIGNATOR_RAISE、型号下移 SWITCH_VALUE_DROP。
        if c.category == "switch":
            run_lceda(f"""
const r1 = await eda.sch_SourcePrimitiveComponent.updateAttribute({{
  projectId: {json.dumps(project_id)}, schematicName: {json.dumps(schematic)}, pageName: {json.dumps(page)},
  primitiveId: {json.dumps(pid)}, key: 'Designator', x: {x - 10}, y: {y + P("SWITCH_DESIGNATOR_RAISE")}, valueVisible: true
}});
const r2 = await eda.sch_SourcePrimitiveComponent.updateAttribute({{
  projectId: {json.dumps(project_id)}, schematicName: {json.dumps(schematic)}, pageName: {json.dumps(page)},
  primitiveId: {json.dumps(pid)}, key: 'Name', x: {x - 10}, y: {y - P("SWITCH_VALUE_DROP")}, valueVisible: true
}});
return {{ r1, r2 }};
""", session)
        # 库符号的型号文字（Name）默认基线只在本体下沿下方约 4.4，而字顶高约 6.2，会压住本体下边框：
        # 短本体器件（TVS/晶振/稳压）把 Name 下移到本体下沿以下 NAME_BELOW_CLEAR，x 对齐本体左沿。
        if c.category in NAME_BELOW_CATEGORIES:
            bb = d.get("bodyBBox") or {}
            nx = x + float(bb.get("minX", 0)) + 0.5
            ny = y + float(bb.get("minY", -10)) - P("NAME_BELOW_CLEAR")
            run_lceda(f"""
const r = await eda.sch_SourcePrimitiveComponent.updateAttribute({{
  projectId: {json.dumps(project_id)}, schematicName: {json.dumps(schematic)}, pageName: {json.dumps(page)},
  primitiveId: {json.dumps(pid)}, key: 'Name', x: {nx}, y: {ny}, valueVisible: true
}});
return r;
""", session)
        # IC/连接器/排针：型号摆在位号右侧同一行（位号在本体上方左沿，基线=本体上沿+3.2），
        # 不再挂在本体下方（那里只有一行行距，会压到下一行器件的位号/网名）。
        if c.category in NAME_BESIDE_CATEGORIES:
            bb = d.get("bodyBBox") or {}
            nx = x + float(bb.get("minX", 0)) + text_width(c.designator) + P("NAME_BESIDE_GAP")
            ny = y + float(bb.get("maxY", 0.0))
            run_lceda(f"""
const r = await eda.sch_SourcePrimitiveComponent.updateAttribute({{
  projectId: {json.dumps(project_id)}, schematicName: {json.dumps(schematic)}, pageName: {json.dumps(page)},
  primitiveId: {json.dumps(pid)}, key: 'Name', x: {nx}, y: {ny}, valueVisible: true
}});
return r;
""", session)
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
  x: {bx0 + P("BLOCK_PAD")}, y: {by1 - P("BLOCK_TITLE_DY")}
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
STUB_LEFT_MARGIN = 20  # 不越出 A4 图纸的安全边距


def _stub_for(pin_xy: list[int], comp_xy: tuple[int, int], net: str,
              pins: list[tuple[int, int]] | None = None,
              rotate: bool = False, comp_pins: list[tuple[int, int]] | None = None,
              stub_len: int = STUB_LEN) -> list[list[int]]:
    """从引脚坐标向外画一条 short stub（方向按引脚在符号的哪一边）。

    - 竖放的器件（rotate=True，电阻/电容/LED/晶振）：上脚向上、下脚向下；
    - 横放的器件：按引脚所在边——左侧引脚向左、右侧向右；上下边（左/右都
      排满时最外侧那一排）向上/向下；同一侧只有 2 个脚且左右都朝外的两脚
      器件（F1/D1）左右任选安全的；SW1 这类 2x2 按键按左右边/上下边判定。
    方向必须“背离器件中心”（stub 不穿进器件本体）；不踩其它引脚的方向优先。
    """
    px, py = pin_xy
    cx, cy = comp_xy
    pins = pins or []
    comp_pins = comp_pins or []
    if rotate:
        if py > cy:
            return [[px, py], [px, py + stub_len]]
        if py < cy:
            return [[px, py], [px, py - stub_len]]
    if not comp_pins:
        comp_pins = [(px, py)]
    cxs = [p[0] for p in comp_pins]
    cys = [p[1] for p in comp_pins]
    on_center = (px == cx and py == cy)
    if on_center:
        # 引脚就在器件中心：左右任选安全方向
        opts = [(+stub_len, 0), (-stub_len, 0)]
    elif min(cxs) == max(cxs):
        # 所有引脚在同一列：单列排针（J2/J3）整列都在器件左侧→向左；
        # 只有整列正好落在中心轴（px == cx，竖直两脚符号）才按上下伸出。
        if px == cx:
            opts = [(0, stub_len if py > cy else -stub_len), (0, -stub_len if py > cy else stub_len)]
        else:
            opts = [(stub_len if px > cx else -stub_len, 0)]
    else:
        # 引脚在某一边上：
        # - 左右边：这一列 x 不是最左/最右且有上下延伸 → 向左/向右
        # - 上下边：这一行 y 是最上/最下（左右两列不在同一 y 上）→ 向上/向下
        is_left = px <= cx and px == min(cxs)
        is_right = px >= cx and px == max(cxs)
        vertical_span = (max(cys) - min(cys)) > 0
        horiz_span = (max(cxs) - min(cxs)) > 0
        if horiz_span and ((px < cx and is_left) or (px > cx and is_right)):
            # 左右边；但要区分“最上/最下那一脚”的边是否只沿 x 单侧
            opts = [(-stub_len if px < cx else stub_len, 0)]
        elif vertical_span and ((py < cy and py == min(cys)) or (py > cy and py == max(cys))):
            opts = [(0, stub_len if py < cy else -stub_len)]
        elif px < cx:
            opts = [(-stub_len, 0)]
        elif px > cx:
            opts = [(stub_len, 0)]
        else:
            opts = [(0, stub_len if py < cy else -stub_len)]
    for ddx, ddy in opts:
        if _is_safe_dir(px, py, ddx, ddy, pins):
            return [[px, py], [px + ddx, py + ddy]]
    ddx, ddy = opts[0]
    return [[px, py], [px + ddx, py + ddy]]


def _is_safe_dir(px: int, py: int, dx: int, dy: int, pins: list[tuple[int, int]]) -> bool:
    """从 (px,py) 沿 (dx,dy) 走 STUB_LEN：横向/纵向那段经过的范围内不能有其它引脚。"""
    ex, ey = px + dx, py + dy
    lo_x, hi_x = sorted((min(px, ex), max(px, ex)))
    lo_y, hi_y = sorted((min(py, ey), max(py, ey)))
    for x, y in pins:
        if (x, y) == (px, py):
            continue
        if lo_x - 5 <= x <= hi_x + 5 and lo_y - 5 <= y <= hi_y + 5:
            return False
    return True


def build_stubs(design: BoardDesign, pins: dict[str, dict[str, list[int]]],
                layout: dict[str, tuple[int, int]],
                rotates: set[str] | None = None) -> list[dict[str, Any]]:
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

    all_pins: list[tuple[int, int]] = []
    for pin_map in pins.values():
        for xy in pin_map.values():
            all_pins.append((xy[0], xy[1]))
    stubs: list[dict[str, Any]] = []
    for des, pin_map in pins.items():
        comp_xy = layout.get(des, (0, 0))
        rot = des in (rotates or set())
        comp_pins = [(xy[0], xy[1]) for xy in pin_map.values()]
        for pin, xy in pin_map.items():
            net = pin_net.get((des, pin))
            if not net:
                continue
            stubs.append({"designator": des, "pin": pin, "net": net,
                          "line": _stub_for(xy, comp_xy, net, all_pins, rotate=rot, comp_pins=comp_pins,
                                            stub_len=stub_len_for(des))})
    return stubs


def add_wires(session: str, project_id: str, schematic: str, page: str, design: BoardDesign,
              pins: dict[str, dict[str, list[int]], ],
              layout: dict[str, tuple[int, int]] | None = None,
              rotates: set[str] | None = None) -> list[dict[str, Any]]:
    results = []
    stubs = build_stubs(design, pins, layout or {}, rotates)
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
def write_project(session: str, project_id: str, schematic: str, page: str, tab_id: str, design: BoardDesign,
                  devs: dict[str, Any] | None = None) -> dict[str, Any]:
    placed = place_components(session, project_id, schematic, page, design, devs)
    parts = [p for p in placed if p.get("primitiveId")]          # 器件
    blocks = [p for p in placed if p.get("block")]              # 功能区块边框/区名
    layout = {p["designator"]: (p["x"], p["y"]) for p in parts}
    rotates = {p["designator"] for p in parts if p.get("rotate")}
    pins = read_pins(session, project_id, schematic, page, parts)
    wires = add_wires(session, project_id, schematic, page, design, pins, layout, rotates)

    saved = run_lceda(
        "const s = await eda.sch_Document.save(); "
        "const w = await eda.sch_SourceDocument.waitForPersistReady({projectId: " + json.dumps(project_id) + "}); "
        "return { s, w };",
        session,
    )
    # 画布重建到最新（读网表/DRC 依赖画布计算；不同步会读到旧数据）。
    # 注意：waitForAllDocsConsistent 在部分会话状态下会永久挂起（实测过），
    # 用 8s 上限兜底——等不到就靠后面的 sleep 缓冲，写盘已由 persist 保证。
    run_lceda(
        "let c = null; try { c = await Promise.race([eda.sch_Document.waitForAllDocsConsistent(),"
        " new Promise(r => setTimeout(() => { r('skip'); }, 8000))]); } catch (e) { c = String(e); }"
        " await new Promise(r => setTimeout(r, 1500)); return c;",
        session, timeout=180_000,
    )
    return {"placed": parts, "blocks": blocks, "pins": pins, "wires": wires, "saved": saved}


def _resolve_tab(session: str) -> str:
    """从当前工程信息解析 "P1 页 UUID@工程 UUID"；未打开的页先打开并等就绪。"""
    code = """
const info = await eda.dmt_Project.getCurrentProjectInfo();
await eda.dmt_Project.waitForReady();
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const p = pages.find(x => x.name === 'P1') || pages[0];
const tab = p.uuid + '@' + info.uuid;
await eda.dmt_EditorControl.openDocument(p.uuid);
await eda.dmt_EditorControl.activateDocument(tab);
await eda.dmt_EditorControl.waitForDocumentReady(tab);
return { tab, name: info.name };
"""
    r = run_lceda(code, session)
    if not r.get("ok"):
        raise RuntimeError(f"解析当前工程失败: {r.get('error')}")
    return r["value"]["tab"]


# ---------------------------------------------------------------- 符号字号归一化
SYMBOL_PIN_FONT_MAX = 8.0   # 引脚间距 10 时，Pin Name / Pin Number 字号上限（默认 8）
PIN_NUM_Y_OFFSET = 0.915    # 引脚号默认基线：attr y = 引脚 y - 0.915（STM32 等默认符号的居中位置）


def normalize_symbol_fonts(project_dir: str, max_font: float = SYMBOL_PIN_FONT_MAX) -> int:
    """修正工程内嵌符号的引脚名/号排版，返回改写的属性条数。

    系统库个别符号（实测 CH340E）把 Pin Name / Pin Number 的 fontSize 写成 9.72222（默认 8），
    引脚号 y 还设成 引脚 y + 1（默认 引脚 y - 0.915）：引脚间距只有 10，字高 9.72 的字顶
    越过上一根引脚线 2.47，缩小后也仍贴着上面那根线，看上去“引脚序号和引脚重叠”。
    两条归一化：①字号 >8 钳到 8；②引脚号坐标比引脚还高的，挪回默认居中位（引脚 y - 0.915）。
    符号副本随工程内嵌在 sch/*/*.esch2，改的是这份副本，不动库原件。
    只在保存落盘之后调用；调用后同一会话不要再 save（内存里还是旧排版，会写回去）。
    """
    import glob
    import os
    import re

    pin_re = re.compile(
        r'\{"type":"PIN","ticket":\d+,"id":"([^"]+)"\}\|\|\{"partId":"([^"]+)","[^{}]*?'
        r'"x":(-?[\d.]+),"y":(-?[\d.]+),"length":[\d.]+[^{}]*?\}'
    )
    rec = re.compile(r'\{"partId":"([^"]+)","[^{}]*?"key":"Pin (?:Name|Number)"[^{}]*?\}')
    fs = re.compile(r'"fontSize":([0-9.]+)')
    py_re = re.compile(r'"parentId":"([^"]+)"')
    y_re = re.compile(r'"y":(-?[0-9.]+)')
    hits = 0

    for f in glob.glob(os.path.join(project_dir, "sch", "*", "*.esch2")):
        with open(f, encoding="utf-8", newline="") as fh:
            txt = fh.read()
        pins = {(m.group(2), m.group(1)): float(m.group(4)) for m in pin_re.finditer(txt)}

        def fix(m: "re.Match[str]") -> str:
            nonlocal hits
            t = m.group(0)
            if '"x":null' in t:                      # 不显示的属性（如 LED 的隐藏引脚号）不动
                return t
            out = t
            mm = fs.search(out)
            if mm and float(mm.group(1)) > max_font:
                out = out[: mm.start()] + f'"fontSize":{max_font:g}' + out[mm.end():]
            if '"Pin Number"' in out:
                pm = py_re.search(out)
                ym = y_re.search(out)
                py = pins.get((m.group(1), pm.group(1))) if pm else None
                if py is not None and ym and float(ym.group(1)) - py > -0.5:
                    out = out[: ym.start()] + f'"y":{round(py - PIN_NUM_Y_OFFSET, 5):g}' + out[ym.end():]
            if out != t:
                hits += 1
            return out

        new = rec.sub(fix, txt)
        if new != txt:
            with open(f, "w", encoding="utf-8", newline="") as fh:
                fh.write(new)
    return hits


def verify_project(session: str, page_uuid: str, project_id: str) -> dict[str, Any]:
    """打开画布读网表与 DRC。"""
    tab = f"{page_uuid}@{project_id}"
    code = f"""
const o = await eda.dmt_EditorControl.openDocument({json.dumps(page_uuid)});
const a = await eda.dmt_EditorControl.activateDocument({json.dumps(tab)});
const rd = await eda.dmt_EditorControl.waitForDocumentReady({json.dumps(tab)});
const c = await eda.sch_Document.waitForAllDocsConsistent();
await new Promise(r => setTimeout(r, 2500));
const netlist = await eda.sch_Netlist.getNetlist('JLCEDA');
const drc = await eda.sch_Drc.check(true, false, true);
return {{ o: !!o, a, rd, c, netlist, drc }};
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
    ap.add_argument("--tab", help="<页UUID>@<工程UUID>；省略时从当前工程信息自动解析")
    ap.add_argument("--request", help="需求文本；与 --design-json 二选一")
    ap.add_argument("--design-json", help="已有 design.json（器件 + 网络表）；与 --request 二选一")
    ap.add_argument("--out", help="把写盘结果（器件/引脚/走线/保存状态）写成 JSON")
    ap.add_argument("--verify", action="store_true", help="写完后打开画布回读网表与 DRC，写入 --out")
    ap.add_argument("--react", type=int, default=0, metavar="N",
                    help="ReAct 自纠正循环最大轮数（默认 0=关闭）：导出 SVG 检测违规→自动调布局参数重写")
    ap.add_argument("--svg-out", help="react 循环导出 SVG 的输出路径模板（默认 <工程>/reports/react.svg）")
    args = ap.parse_args(argv)

    from .models import BoardDesign

    if args.design_json:
        design = BoardDesign.from_dict(json.loads(open(args.design_json, encoding="utf-8").read()))
    elif args.request:
        from .agent import WishAgent

        res = WishAgent().run(args.request)
        if not res.ok or res.design is None:
            print("需求未通过校验，未写入工程：")
            for i in res.issues:
                print(f"  [{i.severity}] {i.code}: {i.message}")
            return 1
        design = res.design
    else:
        ap.error("需要 --request 或 --design-json")

    if not args.tab:
        args.tab = _resolve_tab(args.session)
        print(f"tab = {args.tab} (自动解析)")
    out = write_project(args.session, args.project, args.schematic, args.page, args.tab, design)
    summary = {"placed": len(out["placed"]), "wires_ok": sum(1 for w in out["wires"] if w["ok"]), "wires_total": len(out["wires"])}
    fixed = normalize_symbol_fonts(args.project)
    summary["symbol_font_fixed"] = fixed
    if args.react:
        from .react import refine

        trace = refine(
            args.session, args.project, args.schematic, args.page, args.tab, design,
            project_dir=args.project, max_rounds=args.react,
            svg_out=Path(args.svg_out) if args.svg_out else None,
        )
        summary["react"] = {
            "ok": trace["ok"],
            "rounds": len(trace["rounds"]),
            "final_params": trace["final_params"],
            "trace_file": None,
        }
        out["react_trace"] = trace
    if args.verify:
        page_uuid = args.tab.split("@")[0]
        v = verify_project(args.session, page_uuid, args.project)
        out["verify"] = v
        drc = v.get("drc") or []
        summary["drc"] = len(drc) if isinstance(drc, list) else drc
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
