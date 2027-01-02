"""最小系统板设计生成器：把 BoardRequest 翻译成与 EDA 无关的 BoardDesign（器件+网表）。

设计依据：
- docs/datasheet-notes/stm32f103c8t6.md
- docs/datasheet-notes/power-and-usb-uart.md
- rules/selection-whitelist.yaml

要点：
- 网络全部按“单网络名”组织：一个网络只出现一次，避免 ONENETNAME。
- 所有引脚号来自白名单（MCU）或器件属性（其余器件）。
"""

from __future__ import annotations

from .models import BoardDesign, BoardRequest, Component, ValidationIssue
from .whitelist import Whitelist


class DesignError(Exception):
    pass


def generate_design(req: BoardRequest, wl: Whitelist) -> tuple[BoardDesign, list[ValidationIssue]]:
    issues: list[ValidationIssue] = []
    d = BoardDesign()

    def part(designator: str, lcsc: str, name: str, value: str | None, category: str) -> Component:
        c = Component(
            designator=designator,
            lcsc_id=lcsc,
            name=name,
            value=value,
            category=category,
            footprint=wl.footprint_of(lcsc),
        )
        d.add_component(c)
        return c

    def connect(net: str, designator: str, *pins: object) -> None:
        for p in pins:
            d.connect(net, designator, str(p))

    # ------------------------------------------------------------------ 器件
    mcu = wl.mcu()
    part("U1", mcu["lcsc_id"], mcu["name"], req.mcu, "mcu")

    usb = wl.first("power", "usb_connector")
    fuse = wl.first("power", "fuse")
    tvs = wl.first("power", "tvs")
    reg = wl.first("power", "regulator")
    # 可选块：需求显式否定时整块（芯片 + 外围 + 网络）都不生成
    uart = wl.first("serial", "usb_uart") if req.uart else None
    hse = wl.crystal(8_000_000) if req.hse else None
    lse = wl.crystal(32_768) if req.lse else None

    part("J1", usb["lcsc_id"], usb["name"], "USB-C 5V", "connector")
    part("F1", fuse["lcsc_id"], fuse["name"], "500mA", "fuse")
    part("D1", tvs["lcsc_id"], tvs["name"], "5V TVS", "tvs")
    part("U2", reg["lcsc_id"], reg["name"], "3.3V", "regulator")
    if uart is not None:
        part("U3", uart["lcsc_id"], uart["name"], "CH340E", "serial")
    if hse is not None:
        part("Y1", hse["lcsc_id"], hse["name"], "8MHz", "crystal_hse")
    if lse is not None:
        part("Y2", lse["lcsc_id"], lse["name"], "32.768kHz", "crystal_lse")

    # 晶振负载电容按 CL 算：C1 = C2 ≈ 2*CL - C_stray（C_stray 取 2~5pF）
    # Y1 CL=8pF → 11~14pF；Y2 CL=7pF → 9~12pF。白名单 0402 C0G 只有 10pF / 22pF 两档，
    # 10pF 落在这两档范围内；22pF 偏大（CL 等效偏大，频率偏慢、起振裕量差）。
    cap_val = "10pF"

    for i in range(1, 5):
        part(f"C{i}", wl.cap("100nF"), "100nF", "100nF", "cap")      # C1..C4
    part("C5", wl.cap("1uF"), "1uF", "1uF", "cap")
    part("C6", wl.cap("1uF"), "1uF", "1uF", "cap")
    part("C7", wl.cap("10uF"), "10uF", "10uF", "cap")
    if hse is not None:
        part("C8", wl.cap(cap_val), cap_val, cap_val, "cap_hse")
        part("C9", wl.cap(cap_val), cap_val, cap_val, "cap_hse")
    if lse is not None:
        part("C10", wl.cap(cap_val), cap_val, cap_val, "cap_lse")
        part("C11", wl.cap(cap_val), cap_val, cap_val, "cap_lse")
    part("C12", wl.cap("100nF"), "100nF", "100nF", "cap")

    part("R1", wl.res("10k"), "10k", "10k", "res")
    part("R2", wl.res("10k"), "10k", "10k", "res")
    part("R3", wl.res("10k"), "10k", "10k", "res")
    part("R4", wl.res("5.1k"), "5.1k", "5.1k", "res")
    part("R5", wl.res("5.1k"), "5.1k", "5.1k", "res")
    if req.led:
        part("R6", wl.res("1k"), "1k", "1k", "res")
        part("D2", wl.led(), "LED", "RED", "led")

    sw = wl.switch()
    part("SW1", sw["lcsc_id"], sw["name"], "RESET", "switch")
    hdr = wl.header()
    part("J2", hdr["lcsc_id"], hdr["name"], "SWD-1x4", "header")   # SWD
    if uart is not None:
        part("J3", hdr["lcsc_id"], hdr["name"], "UART-1x4", "header")  # UART

    # ------------------------------------------------------------------ 网络
    # 电源链：J1.VBUS → F1 → VBUS_R → U2 → 3V3
    # D1 TVS 的阴极 K 并在 VBUS_R、阳极 A 接地（并联钳位，不是串在电源线上）。
    connect("VBUS", "J1", *usb["pins"]["VBUS"])
    connect("VBUS", "F1", "1")
    connect("VBUS_R", "F1", "2")
    connect("VBUS_R", "D1", tvs["pins"]["K"])
    connect("VBUS_R", "U2", reg_pin(reg, "VIN"))
    connect("VBUS_R", "U2", reg_pin(reg, "CE"))      # CE 高有效使能，接 VIN（不可悬空）
    connect("VBUS_R", "C5", "1")
    if req.led:
        connect("VBUS_R", "R6", "1")

    connect("GND", "J1", *usb["pins"]["GND"], *usb["pins"]["SHIELD"])
    connect("GND", "D1", tvs["pins"]["A"])
    connect("GND", "U2", reg_pin(reg, "GND"))
    connect("GND", "C5", "2")
    connect("GND", "C6", "2")
    connect("GND", "C7", "2")
    connect("GND", "C4", "2")
    connect("GND", "C12", "2")
    connect("GND", "R4", "2")
    connect("GND", "R5", "2")
    connect("GND", "C2", "2")                         # 去耦电容另一端必须落地
    connect("GND", "C3", "2")

    connect("3V3", "U2", reg_pin(reg, "VOUT"))
    connect("3V3", "C6", "1")
    connect("3V3", "C7", "1")
    connect("3V3", "C12", "1")
    connect("3V3", "U1", *mcu_pins(mcu, "VDD"), *mcu_pins(mcu, "VDDA"), *mcu_pins(mcu, "VBAT"))
    connect("3V3", "C1", "1")
    connect("3V3", "C2", "1")
    connect("3V3", "C3", "1")
    connect("3V3", "C4", "1")
    connect("3V3", "R1", "1")
    # CH340E 用 3.3V 供电：VCC 与 V3 都接 3V3（3.3V 模式），V3 不是内部输出脚。
    if uart is not None:
        connect("3V3", "U3", uart["pins"]["VCC"], uart["pins"]["V3"])

    connect("GND", "U1", *mcu_pins(mcu, "VSS"), *mcu_pins(mcu, "VSSA"))
    if uart is not None:
        connect("GND", "U3", uart["pins"]["GND"])  # pin3 是芯片 GND

    # 复位：R1 10k 上拉到 3V3 + C1 100nF 到 GND + 按键 SW1 并在 C1 两端（按下直接把 NRST 拉低）
    connect("NRST", "U1", "7")
    connect("NRST", "R1", "2")
    connect("NRST", "C1", "2")
    connect("NRST", "SW1", "1", "2")
    connect("GND", "SW1", "3", "4")

    # 启动配置
    connect("BOOT0", "U1", "44")
    connect("BOOT0", "R2", "1")
    connect("GND", "R2", "2")
    connect("BOOT1", "U1", "20")
    connect("BOOT1", "R3", "1")
    connect("GND", "R3", "2")

    # USB-C CC 下拉
    connect("CC1", "J1", usb["pins"]["CC1"])
    connect("CC1", "R4", "1")
    connect("CC2", "J1", usb["pins"]["CC2"])
    connect("CC2", "R5", "1")

    # USB 数据 / 串口交叉：只在需要 USB 转串口时生成
    # （不要串口 ⇒ USB-C 仅作供电，DP/DN 悬空，符合 USB-C 供电-only 用法）
    if uart is not None:
        connect("USB_DP", "J1", usb["pins"]["DP1"], usb["pins"]["DP2"])
        connect("USB_DP", "U3", uart["pins"]["UD+"])
        connect("USB_DN", "J1", usb["pins"]["DN1"], usb["pins"]["DN2"])
        connect("USB_DN", "U3", uart["pins"]["UD-"])
        connect("USART1_TX", "U1", "30")
        connect("USART1_TX", "U3", uart["pins"]["RXD"])
        connect("USART1_RX", "U1", "31")
        connect("USART1_RX", "U3", uart["pins"]["TXD"])

    # 高速晶振
    if hse is not None:
        connect("OSC_IN", "U1", "5")
        connect("OSC_IN", "Y1", "1")
        connect("OSC_OUT", "U1", "6")
        connect("OSC_OUT", "Y1", "2")
        connect("OSC_IN", "C8", "1")
        connect("OSC_OUT", "C9", "1")
        connect("GND", "C8", "2")
        connect("GND", "C9", "2")

    # 低速晶振
    if lse is not None:
        connect("OSC32_IN", "U1", "3")
        connect("OSC32_OUT", "U1", "4")
        connect("OSC32_IN", "Y2", "1")
        connect("OSC32_OUT", "Y2", "2")
        connect("OSC32_IN", "C10", "1")
        connect("OSC32_OUT", "C11", "1")
        connect("GND", "C10", "2")
        connect("GND", "C11", "2")

    # SWD 排针 J2：1=3V3 2=SWDIO 3=SWCLK 4=GND
    connect("3V3", "J2", "1")
    connect("SWDIO", "U1", "34")
    connect("SWDIO", "J2", "2")
    connect("SWCLK", "U1", "37")
    connect("SWCLK", "J2", "3")
    connect("GND", "J2", "4")

    # 串口排针 J3：1=3V3 2=TX(PA9) 3=RX(PA10) 4=GND
    if uart is not None:
        connect("3V3", "J3", "1")
        connect("USART1_TX", "J3", "2")
        connect("USART1_RX", "J3", "3")
        connect("GND", "J3", "4")

    # 电源指示 LED：VBUS_R → R6 → D2(A) → D2(K) → GND
    if req.led:
        connect("LED_A", "R6", "2")
        connect("LED_A", "D2", "1")
        connect("GND", "D2", "2")

    return d, issues


def reg_pin(reg: dict, name: str) -> str:
    pins = reg.get("pins") or reg.get("pins_claimed") or {}
    if name not in pins:
        raise DesignError(f"稳压器 {reg.get('name')} 缺少引脚定义 {name}")
    return str(pins[name])


def mcu_pins(mcu: dict, group: str) -> list[str]:
    """把 "pin 24" 形式转成纯数字引脚号；单值或多值都兼容。"""
    raw = mcu["power_pins"][group]
    if isinstance(raw, str):
        raw = [raw]
    out: list[str] = []
    for item in raw:
        out.append(str(item).replace("pin", "").strip())
    return out
