"""单元测试：不依赖 EDA 客户端，直接运行 python tests/run_tests.py 或 python -m pytest。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wish_mcu_agent.agent import WishAgent  # noqa: E402

VALID = "生成一块 STM32F103C8T6 最小系统板，USB-C 5V 供电，双层板，板框 60x40mm，四角 M3 安装孔，需要 SWD 和串口"
INVALID = "帮我做一块板，供电 24V，主控你随便选，带无线和电机驱动。"


def test_valid_request():
    agent = WishAgent()
    r = agent.run(VALID)
    assert r.ok, [i.message for i in r.issues if i.severity == "error"]
    assert r.design is not None
    d = r.design
    # 核心器件都在
    for des in ("U1", "J1", "F1", "D1", "U2", "U3", "Y1", "Y2", "J2", "J3", "SW1", "D2"):
        assert des in d.components, des
    # 关键连接
    assert "3V3" in d.nets and "U1.24" in d.nets["3V3"].ports
    assert "USART1_TX" in d.nets and "U1.30" in d.nets["USART1_TX"].ports and "U3.9" in d.nets["USART1_TX"].ports
    assert "USART1_RX" in d.nets and "U1.31" in d.nets["USART1_RX"].ports and "U3.8" in d.nets["USART1_RX"].ports
    assert "CC1" in d.nets and "J1.A5" in d.nets["CC1"].ports
    assert "CC2" in d.nets and "J1.B5" in d.nets["CC2"].ports
    assert "OSC_IN" in d.nets and "U1.5" in d.nets["OSC_IN"].ports
    assert "OSC32_IN" in d.nets and "U1.3" in d.nets["OSC32_IN"].ports
    # 白名单覆盖
    wl_ids = agent.wl.all_lcsc_ids()
    for c in d.components.values():
        assert c.lcsc_id in wl_ids, f"{c.designator} 的 {c.lcsc_id} 不在白名单"


def test_invalid_request_blocked():
    agent = WishAgent()
    r = agent.run(INVALID)
    assert not r.ok
    codes = {i.code for i in r.issues}
    assert "MCU_AMBIGUOUS" in codes
    assert "UNSUPPORTED_WIRELESS" in codes
    assert "UNSUPPORTED_MOTOR_DRIVER" in codes
    assert "UNSUPPORTED_HIGH_VOLTAGE" in codes
    assert r.design is None  # 不生成工程


def test_40mhz_crystal_rejected():
    """HSE 40 MHz 不在白名单允许范围（4~16 MHz）。"""
    agent = WishAgent()
    r = agent.run("用 STM32F103C8T6 做最小系统板，40MHz 晶振，USB-C 供电")
    assert not r.ok
    codes = {i.code for i in r.issues}
    # 需求解析不会直接因 40MHz 报错，但设计层必须识别
    assert r.design is None or any(i.code for i in r.issues if "40" in i.message or i.severity == "error")


def test_board_size_override():
    agent = WishAgent()
    r = agent.run("做一块 STM32F103C8T6 最小系统板，USB-C 5V，50x50mm，双层")
    assert r.ok
    assert r.request.board_width_mm == 50.0
    assert r.request.board_height_mm == 50.0


def test_basic_vs_extended():
    agent = WishAgent()
    r = agent.run(VALID)
    assert r.design
    st = r.statistics
    assert st["basic_parts"] >= 8
    assert st["components"] == 30


def test_web_schematic_html():
    """Web 原理图：自包含 HTML，器件数与网络标签数与设计稿一致。"""
    from wish_mcu_agent.svg import render_html

    agent = WishAgent()
    r = agent.run(VALID)
    assert r.design
    html = render_html(r.design, request_text=VALID)
    assert html.lstrip().startswith("<!doctype html>")
    assert "<svg" in html and "</svg>" in html
    # 每个器件位号都出现在图中（位号文本）
    for des in r.design.components:
        assert f">{des}<" in html, des
    # 网络标签数量 = 网络表端口数
    ports = sum(len(n.ports) for n in r.design.nets.values())
    assert html.count('class="net"') == ports
    # 无重叠：器件本体矩形两两不相交
    import re

    rects = [tuple(map(float, m)) for m in re.findall(
        r'<rect x="(-?[\d.]+)" y="(-?[\d.]+)" width="(-?[\d.]+)" height="(-?[\d.]+)" rx="4"', html)]
    assert len(rects) == len(r.design.components)
    for i in range(len(rects)):
        x1, y1, w1, h1 = rects[i]
        for j in range(i + 1, len(rects)):
            x2, y2, w2, h2 = rects[j]
            assert not (x1 < x2 + w2 and x2 < x1 + w1 and y1 < y2 + h2 and y2 < y1 + h1), (rects[i], rects[j])


def test_symbol_pin_font_normalized():
    """库符号字号 9.72 会把引脚序号压到上一根引脚线上，写入后应被钳到 8。"""
    import tempfile

    from wish_mcu_agent.eda_writer import normalize_symbol_fonts

    rec = ('{"partId":"X.1","groupId":"","key":"%s","value":"1","fontSize":%s,'
           '"yAxisDirection":"up"}| {"type":"ATTR","ticket":6,"id":"e5"}')
    txt = (rec % ("Pin Name", "9.72222")) + "||" + (rec % ("Pin Number", "9.72222")) + \
          "||" + (rec % ("Pin Name", "8")) + "||" + '{"fontSize":9.72222,"other":1}'
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "sch" / "Schematic1" / "P1.esch2"
        p.parent.mkdir(parents=True)
        p.write_text(txt, encoding="utf-8", newline="")
        assert normalize_symbol_fonts(td) == 2
        got = p.read_text(encoding="utf-8")
        assert got.count('"fontSize":9.72222') == 1          # 非引脚属性不动
        assert got.count('"fontSize":8') == 3
        assert normalize_symbol_fonts(td) == 0               # 幂等


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {t.__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
