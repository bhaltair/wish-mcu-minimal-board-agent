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


def test_feature_switches_change_design():
    """显式否定必须真正改变器件与网表，不能只写进需求确认单。"""
    from wish_mcu_agent.requirements import feature_switches

    base = "STM32F103C8T6 最小系统板，USB-C 5V，双层板，需要 SWD 和串口"
    agent = WishAgent()
    full = agent.run(base)
    assert full.ok and full.design
    assert (len(full.design.components), len(full.design.nets)) == (30, 20)

    cases = [
        ("不要串口", "uart", ("U3", "J3"), ("USB_DP", "USART1_TX")),
        ("不带指示灯", "led", ("D2", "R6"), ("LED_A",)),
        ("不要晶振", None, ("Y1", "Y2", "C8", "C10"), ("OSC_IN", "OSC32_IN")),
        ("不要32.768kHz低速晶振", "lse", ("Y2", "C10", "C11"), ("OSC32_IN",)),
    ]
    sizes = {(30, 20)}
    for phrase, off, absent_des, absent_nets in cases:
        text = base + "，" + phrase
        r = agent.run(text)
        assert r.ok, [i.message for i in r.errors]
        assert r.design is not None
        sw = feature_switches(text)
        if off:
            assert sw[off] is False, (phrase, off)
        if phrase == "不要晶振":
            assert sw["hse"] is False and sw["lse"] is False
        for des in absent_des:
            assert des not in r.design.components, (phrase, des)
        for net in absent_nets:
            assert net not in r.design.nets, (phrase, net)
        sizes.add((len(r.design.components), len(r.design.nets)))
    assert len(sizes) >= 4, "不同需求应产出不同规模的设计"

    minimal = agent.run(base + "，不要串口、不要指示灯、不要晶振")
    assert minimal.ok and minimal.design
    assert len(minimal.design.components) < len(full.design.components) - 8
    assert len(minimal.design.nets) < len(full.design.nets) - 5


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


def test_layout_params_override():
    """布局参数可覆盖：改 ROW_GAP 布局要变，reset 后回到默认。"""
    from wish_mcu_agent import eda_writer as W

    agent = WishAgent()
    design = agent.run(VALID).design
    assert design is not None
    half = {des: (25, 14) for des in design.components}
    coords0, boxes0 = W.block_layout(design, half)
    W.set_layout_params(ROW_GAP=24)
    try:
        _, boxes1 = W.block_layout(design, half)
        assert boxes0 != boxes1, "覆盖 ROW_GAP 后布局应变化"
    finally:
        W.reset_layout_params()
    _, boxes2 = W.block_layout(design, half)
    assert boxes0 == boxes2, "reset 后布局应回到默认"
    # 不可调参数要拒绝
    try:
        W.set_layout_params(SHEET_W=999)
        raise AssertionError("应拒绝不可调参数")
    except KeyError:
        pass


def test_react_plan_fixes():
    """违规类型 → 参数调整方向的单向性：加净空规则不收缩，越界只收缩。"""
    from wish_mcu_agent import eda_writer as W
    from wish_mcu_agent.react import plan_fixes

    W.reset_layout_params()
    f1 = plan_fixes({"counts": {"TEXT_OVERLAP": 2}})
    assert f1["ROW_GAP"] > W.P("ROW_GAP") and f1["MIN_HALF_H"] > W.P("MIN_HALF_H")

    f2 = plan_fixes({"counts": {"NET_VS_GRAPHICS": 1}})
    assert f2["STUB_LEN"] > W.P("STUB_LEN") and f2["STUB_NUM_GAP"] > W.P("STUB_NUM_GAP")

    f3 = plan_fixes({"counts": {"TEXT_VS_GRAPHICS": 1}})
    assert f3["ROW_GAP"] > W.P("ROW_GAP") and f3["MIN_HALF_H"] > W.P("MIN_HALF_H")
    assert f3["SWITCH_EXTRA_H"] > W.P("SWITCH_EXTRA_H")
    # 推文字类参数不能动（会把自己推进下方边框/网名，实测越调越糟）
    assert "NAME_BELOW_CLEAR" not in f3 and "SWITCH_VALUE_DROP" not in f3

    f4 = plan_fixes({"counts": {"OUT_OF_SHEET": 3}})
    assert f4["STUB_LEN"] < W.P("STUB_LEN") and f4["ROW_GAP"] < W.P("ROW_GAP")

    # 迭代收敛性：反复按“文字重叠”加行距不会死循环（同方向会 stalled）
    W.reset_layout_params()
    seen = []
    for _ in range(10):
        fixes = plan_fixes({"counts": {"TEXT_OVERLAP": 1}})
        if fixes in seen:
            break
        seen.append(fixes)
        W.set_layout_params(**fixes)
    W.reset_layout_params()


def test_svg_check_synthetic():
    """svg_check 能检出文字重叠与越界，干净 SVG 通过。"""
    import tempfile

    from wish_mcu_agent.svg_check import check_svg

    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1170 825">'
           '<text x="100" y="-500" font-size="8" fill="#0000ff">GND</text>'
           '<text x="103" y="-500" font-size="8" fill="#000000">U1</text>'
           '<polyline points="100,-520 140,-520" stroke="#008700"/>'
           '</svg>')
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "t.svg"
        p.write_text(svg, encoding="utf-8")
        r = check_svg(str(p))
        kinds = r["counts"]
        assert kinds.get("TEXT_OVERLAP", 0) >= 1, r
        assert kinds.get("NET_VS_TEXT", 0) >= 1, r
        # 干净 SVG：文字与线远离，图框内
        ok_svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1170 825">'
                  '<text x="100" y="-500" font-size="8" fill="#0000ff">GND</text>'
                  '<polyline points="100,-510 140,-510" stroke="#008700"/>'
                  '<text x="300" y="-500" font-size="8" fill="#000000">U1</text>'
                  '</svg>')
        p.write_text(ok_svg, encoding="utf-8")
        r2 = check_svg(str(p))
        assert r2["ok"], r2["violations"]


def test_doctor_shape_and_fix_hint():
    """体检必须每项带 fix，且给出可照抄的 next_action。"""
    from wish_mcu_agent import diagnose as D
    rep = D.doctor(need_eda=False)
    assert isinstance(rep["ok"], bool)
    assert len(rep["checks"]) >= 8
    for c in rep["checks"]:
        assert {"id", "name", "ok", "detail", "fix"} <= set(c)
        if not c["ok"]:
            assert c["fix"], f"{c['id']} 失败却没有修复指令"
    assert rep["next_action"].startswith("python ")
    assert "下一步" in D.render_doctor(rep)


def test_structured_error_is_actionable():
    """失败输出必须是错误码 + 现象 + 照抄修复 + 重跑，不出现 traceback 字眼。"""
    from wish_mcu_agent import diagnose as D
    e = D.WishError("NODE_MISSING", details="模拟缺失", retry="python wish.py doctor")
    d = e.to_dict()
    assert d["ok"] is False and d["code"] == "NODE_MISSING"
    assert d["what_happened"] and d["how_to_fix"] and d["next_action"]
    text = D.render_failure(e)
    assert "错误码" in text and "照抄这条命令修复" in text and "重跑" in text
    assert "Traceback" not in text
    assert "code" in D.render_failure(e, as_json=True)


def test_validate_without_eda():
    from wish_mcu_agent import diagnose as D
    good = D.validate(VALID)
    assert good["ok"] and good["design"]["components"] == 30
    assert all(good["feature_switches"].values())
    bad = D.validate(INVALID)
    assert not bad["ok"] and bad["issues"]
    assert "改需求" in bad["next_action"]


def test_inspect_blank_template_offline():
    """inspect 不依赖客户端，且能识别空模板 / 图框属性空值。"""
    import tempfile
    import zipfile
    from wish_mcu_agent import diagnose as D
    with tempfile.TemporaryDirectory() as td:
        with zipfile.ZipFile(ROOT / "templates" / "blank-e2e.zip") as z:
            z.extractall(td)
        rep = D.inspect(td)
        assert rep["project"].endswith(".eprj3")
        assert "designators" in rep and "nets" in rep and "frame_attrs" in rep
        assert any("没有读到任何器件位号" in x for x in rep["issues"]), rep
        assert rep["next_action"].startswith("python ")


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
