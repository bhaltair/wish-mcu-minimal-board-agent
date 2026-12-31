"""把 BoardDesign 渲染成一个自包含的 HTML 原理图（内联 SVG，零依赖）。

目标：不依赖 EDA 也能“看见”设计稿——用于评审、对照和改版前先看图。
不是电气仿真，也不替代 DRC；连线的拓扑以网络表为准。

布局策略（V1）：
- 一张横版画布，按功能分 5 个区块（电源输入 / 稳压 / 主控 / 时钟 / 接口指示）。
- 器件高度按“实际用到的引脚数”自适应；区块尺寸按内容自适应。
- 每个引脚画一段短引线 + 一个网络标签（网名）；同网名同色。
- 鼠标悬停任意网络标签，同名标签一起高亮（便于对照网表）。
- 只画“标签连接”，不画跨区长线——跨区用同名标签表示，语义与 EDA 的
  “网络标签”一致，也避免几何重叠造成误读。
"""

from __future__ import annotations

from collections import defaultdict
from html import escape
from typing import Any

from .models import BoardDesign, Component

# ---------------------------------------------------------------------- 常量
NET_COLORS = [
    "#d32f2f", "#1976d2", "#388e3c", "#7b1fa2", "#e64a19",
    "#00796b", "#5d4037", "#0288d1", "#c2185b", "#455a64",
    "#fbc02d", "#00897b", "#6a1b9a", "#2e7d32", "#ad1457",
    "#283593", "#ef6c00", "#4e342e", "#00695c", "#9e9d24",
    "#512da8",
]
POWER_NETS = {"GND", "3V3", "VBUS", "VBUS_R", "5V", "VCC", "AGND"}
GROUND_NETS = {"GND", "AGND", "PGND"}

BODY_W = 104
BODY_MIN_H = 56
ROW_PITCH = 18
PIN_STUB = 18
LABEL_PAD = 8
FONT_PIN = 7.5
FONT_NET = 9.5
FONT_TITLE = 12
TITLE_H = 30
PAD = 14
GAP_X = 26
GAP_Y = 24
COL_GAP = 34

# 5 个功能区块：标题 + 位号列表 + 底色
BLOCK_DEFS: list[tuple[str, list[str], str]] = [
    ("电源输入 · USB-C 5V", ["J1", "F1", "D1", "R4", "R5", "C5"], "#e3f2fd"),
    ("稳压 3.3V", ["U2", "C6", "C7", "C12"], "#e8f5e9"),
    (
        "主控 STM32F103C8T6",
        ["U1", "C1", "C2", "C3", "C4", "R1", "R2", "R3", "R7", "SW1"],
        "#fff3e0",
    ),
    ("时钟", ["Y1", "Y2", "C8", "C9", "C10", "C11"], "#f3e5f5"),
    ("接口 / 指示", ["U3", "J2", "J3", "R6", "D2"], "#e0f7fa"),
]

# 区块分到三列（自上而下）
COLUMNS: list[list[int]] = [[0, 1], [2], [3, 4]]

# STM32F103C8T6 本版用到的引脚功能名（来自 docs/datasheet-notes/stm32f103c8t6.md）
MCU_PIN_NAMES = {
    "1": "VBAT",
    "3": "PC14-OSC32_IN",
    "4": "PC15-OSC32_OUT",
    "5": "OSC_IN",
    "6": "OSC_OUT",
    "7": "NRST",
    "8": "VSSA",
    "9": "VDDA",
    "20": "PB2/BOOT1",
    "23": "VSS",
    "24": "VDD",
    "30": "PA9/USART1_TX",
    "31": "PA10/USART1_RX",
    "34": "PA13/SWDIO",
    "35": "VSS",
    "36": "VDD",
    "37": "PA14/SWCLK",
    "44": "BOOT0",
    "47": "VSS",
    "48": "VDD",
}


# ---------------------------------------------------------------------- 数据
def _pinmap(d: BoardDesign) -> dict[str, dict[str, str]]:
    """位号 -> {引脚号: 网络名}。"""
    out: dict[str, dict[str, str]] = defaultdict(dict)
    for n in d.nets.values():
        for p in n.ports:
            des, pin = p.split(".", 1)
            out[des].setdefault(pin, n.name)
    return out


def _net_color(net: str) -> str:
    if net in GROUND_NETS:
        return "#212121"
    if net in POWER_NETS:
        return "#c62828"
    # 稳定散列，避免 hash() 随机化导致每次颜色不同
    h = 0
    for ch in net:
        h = (h * 131 + ord(ch)) & 0x7FFFFFFF
    return NET_COLORS[h % len(NET_COLORS)]


def _pin_key(pin: str) -> tuple[int, int, str]:
    try:
        return (0, int(pin), "")
    except ValueError:
        return (1, 0, pin)


def _symbol_layout(pins: dict[str, str]) -> tuple[list[tuple[str, str]], list[tuple[str, str]], int]:
    items = sorted(pins.items(), key=lambda kv: _pin_key(kv[0]))
    n = len(items)
    rows = max(1, (n + 1) // 2)
    h = max(BODY_MIN_H, rows * ROW_PITCH + 18)
    half = (n + 1) // 2
    return items[:half], items[half:], h


def _label_w(nets: list[str]) -> int:
    if not nets:
        return 30
    longest = max(len(n) for n in nets)
    return max(30, int(longest * 5.8) + 10)


# ---------------------------------------------------------------------- 绘制
def _draw_symbol(
    des: str,
    comp: Component,
    pins: dict[str, str],
    cx: int,
    cy: int,
    net_ids: dict[str, str],
    pin_names: dict[str, str] | None = None,
) -> list[str]:
    out: list[str] = []
    left, right, h = _symbol_layout(pins)
    w = BODY_W
    rows = max(len(left), len(right), 1)
    top = cy - h / 2
    y0 = top + (h - rows * ROW_PITCH) / 2 + ROW_PITCH / 2

    # 本体
    out.append(
        f'<rect x="{cx - w / 2:.0f}" y="{top:.0f}" width="{w}" height="{h}" rx="4" '
        f'fill="#ffffff" stroke="#37474f" stroke-width="1.4"/>'
    )
    out.append(
        f'<text x="{cx}" y="{cy - 1:.0f}" text-anchor="middle" font-size="12" '
        f'font-weight="700" fill="#263238">{escape(des)}</text>'
    )
    sub = (comp.value or comp.name or "")[:20]
    out.append(
        f'<text x="{cx}" y="{cy + 13:.0f}" text-anchor="middle" font-size="9.5" '
        f'fill="#546e7a">{escape(sub)}</text>'
    )

    def draw_pin(x_edge: float, y: float, pin_no: str, net: str, side: str) -> None:
        col = _net_color(net)
        nid = net_ids.get(net, "")
        x_end = x_edge - PIN_STUB if side == "L" else x_edge + PIN_STUB
        out.append(
            f'<line x1="{x_edge:.0f}" y1="{y:.0f}" x2="{x_end:.0f}" y2="{y:.0f}" '
            f'stroke="{col}" stroke-width="1.3" class="netline" data-net="{escape(net)}" data-id="{nid}"/>'
        )
        # 引脚号（小字，贴在本体边缘）
        px = x_edge + (4 if side == "L" else -4)
        anchor = "start" if side == "L" else "end"
        out.append(
            f'<text x="{px:.0f}" y="{y - 3:.0f}" text-anchor="{anchor}" font-size="{FONT_PIN}" '
            f'fill="#90a4ae">{escape(pin_no)}</text>'
        )
        # 网络标签
        lx = x_end - 2 if side == "L" else x_end + 2
        lanchor = "end" if side == "L" else "start"
        title = f"{des}.{pin_no} → {net}"
        if pin_names and pin_no in pin_names:
            title = f"{des}.{pin_no} ({pin_names[pin_no]}) → {net}"
        out.append(
            f'<text x="{lx:.0f}" y="{y + 3.5:.0f}" text-anchor="{lanchor}" font-size="{FONT_NET}" '
            f'fill="{col}" class="net" data-net="{escape(net)}" data-id="{nid}">'
            f"<title>{escape(title)}</title>{escape(net)}</text>"
        )

    for i, (pin_no, net) in enumerate(left):
        draw_pin(cx - w / 2, y0 + i * ROW_PITCH, pin_no, net, "L")
    for i, (pin_no, net) in enumerate(right):
        draw_pin(cx + w / 2, y0 + i * ROW_PITCH, pin_no, net, "R")
    return out


def _block_metrics(comps: list[Component], pm: dict[str, dict[str, str]], cols: int) -> tuple[list[list[tuple[Component, int]]], int, int, int]:
    """把器件贪心分到 cols 列（按高度均衡），返回 (列分配, 块宽, 块高, 单元宽)。"""
    label_w = _label_w([n for c in comps for n in pm.get(c.designator, {}).values()])
    cell_w = BODY_W + 2 * (PIN_STUB + label_w + LABEL_PAD)
    col_h = [0] * cols
    assign: list[list[tuple[Component, int]]] = [[] for _ in range(cols)]
    for c in comps:
        _, _, h = _symbol_layout(pm.get(c.designator, {}))
        j = min(range(cols), key=lambda k: col_h[k])
        assign[j].append((c, h))
        col_h[j] += h + GAP_Y
    width = cols * cell_w + 2 * PAD
    height = max(col_h) + 2 * PAD + TITLE_H
    return assign, width, height, cell_w


def render_html(d: BoardDesign, request_text: str = "") -> str:
    """把设计稿渲染成自包含 HTML 字符串。"""
    pm = _pinmap(d)
    net_ids = {n: f"n{i}" for i, n in enumerate(sorted(d.nets))}

    # 1) 计算每个区块的布局与尺寸
    blocks: list[dict[str, Any]] = []
    for title, des_list, color in BLOCK_DEFS:
        comps = [d.components[x] for x in des_list if x in d.components]
        # 未归入任何区块的器件补到最后一个区块（兜底，避免漏画）
        cols = 2 if len(comps) > 3 else 1
        assign, bw, bh, cell_w = _block_metrics(comps, pm, cols)
        blocks.append(
            {"title": title, "color": color, "assign": assign, "w": bw, "h": bh, "cell_w": cell_w}
        )

    # 兜底：未列入 BLOCK_DEFS 的器件
    listed = {x for _, xs, _ in BLOCK_DEFS for x in xs}
    extra = [c for c in d.components.values() if c.designator not in listed]
    if extra:
        assign, bw, bh, cell_w = _block_metrics(extra, pm, 1)
        blocks.append(
            {"title": "其他", "color": "#eceff1", "assign": assign, "w": bw, "h": bh, "cell_w": cell_w}
        )

    # 2) 列布局
    col_w = [max(blocks[i]["w"] for i in col) for col in COLUMNS]
    margin = 24
    title_h = 76
    legend_h = 44
    W = margin * 2 + sum(col_w) + COL_GAP * (len(COLUMNS) - 1)
    col_h = []
    for col in COLUMNS:
        col_h.append(sum(blocks[i]["h"] for i in col) + GAP_Y * (len(col) - 1))
    H = title_h + max(col_h) + legend_h + margin

    parts: list[str] = []
    parts.append(f'<rect x="0" y="0" width="{W}" height="{H}" fill="#fafafa"/>')
    parts.append(
        f'<rect x="12" y="12" width="{W - 24}" height="{H - 24}" fill="none" stroke="#b0bec5" stroke-width="1.2"/>'
    )
    parts.append(
        '<text x="28" y="42" font-size="18" font-weight="700" fill="#263238">许愿式 MCU 最小系统板 · 原理图（Web 预览）</text>'
    )
    req = request_text.strip()
    if req:
        parts.append(
            f'<text x="28" y="62" font-size="11" fill="#607d8b">{escape(req[:110])}</text>'
        )
    parts.append(
        f'<text x="{W - 28}" y="42" text-anchor="end" font-size="12" fill="#607d8b">'
        f"器件 {len(d.components)} · 网络 {len(d.nets)}</text>"
    )
    parts.append(
        f'<text x="{W - 28}" y="60" text-anchor="end" font-size="10" fill="#90a4ae">'
        f"拓扑以网络表为准 · 非电气仿真</text>"
    )

    # 3) 画区块
    for ci, col in enumerate(COLUMNS):
        bx = margin + sum(col_w[:ci]) + COL_GAP * ci
        by = title_h
        for bi in col:
            b = blocks[bi]
            parts.append(
                f'<rect x="{bx}" y="{by}" width="{col_w[ci]}" height="{b["h"]}" rx="8" '
                f'fill="{b["color"]}" stroke="#90a4ae" stroke-width="1.2" stroke-dasharray="6 4"/>'
            )
            parts.append(
                f'<text x="{bx + 12}" y="{by + 20}" font-size="{FONT_TITLE}" font-weight="700" '
                f'fill="#455a64">{escape(b["title"])}</text>'
            )
            for j, colitems in enumerate(b["assign"]):
                cy0 = by + TITLE_H + PAD
                cx = bx + PAD + j * b["cell_w"] + b["cell_w"] // 2
                for comp, h in colitems:
                    cy = cy0 + h // 2
                    pin_names = MCU_PIN_NAMES if comp.designator == "U1" else None
                    parts.extend(
                        _draw_symbol(
                            comp.designator,
                            comp,
                            pm.get(comp.designator, {}),
                            cx,
                            cy,
                            net_ids,
                            pin_names,
                        )
                    )
                    cy0 += h + GAP_Y
            by += b["h"] + GAP_Y

    # 4) 图例
    ly = H - 34
    parts.append(f'<text x="{margin + 4}" y="{ly}" font-size="11" fill="#455a64">图例：</text>')
    lx = margin + 52
    for name, col in [("GND", "#212121"), ("电源（3V3 / VBUS）", "#c62828"), ("信号", "#1976d2")]:
        parts.append(
            f'<line x1="{lx}" y1="{ly - 4}" x2="{lx + 22}" y2="{ly - 4}" stroke="{col}" stroke-width="2"/>'
        )
        parts.append(f'<text x="{lx + 28}" y="{ly}" font-size="10.5" fill="#455a64">{escape(name)}</text>')
        lx += 140
    parts.append(
        f'<text x="{W - margin - 4}" y="{ly}" text-anchor="end" font-size="10" fill="#90a4ae">'
        f"悬停网络标签可高亮同名网络</text>"
    )

    script = """
<script>
(function () {
  function highlight(net, on) {
    document.querySelectorAll('[data-net]').forEach(function (el) {
      if (el.getAttribute('data-net') !== net) return;
      if (el.tagName === 'text') el.style.fontWeight = on ? '800' : '400';
      if (el.tagName === 'line') el.setAttribute('stroke-width', on ? '2.6' : '1.3');
    });
  }
  document.querySelectorAll('text.net').forEach(function (el) {
    var net = el.getAttribute('data-net');
    el.addEventListener('mouseenter', function () { highlight(net, true); });
    el.addEventListener('mouseleave', function () { highlight(net, false); });
  });
})();
</script>
"""
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="100%" '
        f'style="max-width:{W}px;background:#fafafa">' + "\n".join(parts) + "</svg>"
    )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>原理图预览 · 许愿式 MCU 最小系统板</title>
<style>
  body {{ margin:0; padding:16px; background:#eceff1; font-family:'Segoe UI','Microsoft YaHei',sans-serif; }}
  .wrap {{ max-width:{W + 32}px; margin:0 auto; }}
  .note {{ color:#546e7a; font-size:12px; margin:6px 0 12px; }}
  svg {{ width:100%; height:auto; border-radius:8px; box-shadow:0 1px 3px rgba(0,0,0,.12); }}
  text.net {{ cursor:pointer; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="note">这张图由设计稿（BoardDesign）直接渲染，供评审对照用；连线拓扑以网络表为准，不含电气仿真。悬停任意网络标签会高亮同名网络。</div>
  {svg}
</div>
{script}
</body>
</html>
"""
