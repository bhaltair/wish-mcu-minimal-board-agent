"""规则检查引擎：对 BoardDesign 做电气与规范性检查，不依赖 EDA。

规则编号与 rules/schematic-rules.yaml 的 required_checks 对齐。
"""

from __future__ import annotations

from .models import BoardDesign, GenerationResult, ValidationIssue


def _ce_pin_of(lcsc_id: str) -> str | None:
    """查白名单里稳压器的 CE 脚位（SOT-23-5 惯例在 pins_claimed 里定义）。"""
    try:
        from .whitelist import Whitelist
        wl = Whitelist()
        item = wl._by_lcsc.get(lcsc_id) or {}
        pins = item.get("pins_claimed") or item.get("pins") or {}
        ce = pins.get("CE")
        return str(ce) if ce is not None else None
    except Exception:  # noqa: BLE001 白名单缺失时跳过（不阻断检查）
        return None


def _pin_nets(design: BoardDesign) -> dict[str, str | None]:
    """位号.引脚 -> 网络名"""
    out: dict[str, str | None] = {}
    for net in design.nets.values():
        for port in net.ports:
            out[port] = net.name
    return out


def check_design(design: BoardDesign) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    pin_net = _pin_nets(design)

    def err(code: str, msg: str, field: str | None = None) -> None:
        issues.append(ValidationIssue(code=code, severity="error", message=msg, field=field))

    def warn(code: str, msg: str, field: str | None = None) -> None:
        issues.append(ValidationIssue(code=code, severity="warning", message=msg, field=field))

    # 1. 位号重复在 add_component 时已抛错；这里检查空位号/空值
    for c in design.components.values():
        if not c.designator:
            err("EMPTY_DESIGNATOR", "存在空位号器件")
        if c.category in ("res", "cap") and not c.value:
            err("MISSING_VALUE", f"{c.designator} 缺少值")

    # 2. 复位与调试
    if "NRST" not in design.nets:
        err("RESET_MISSING", "缺少复位网络 NRST")
    if "SWDIO" not in design.nets or "SWCLK" not in design.nets:
        err("DEBUG_INTERFACE_MISSING", "缺少 SWD 调试接口")

    # 3. 电源网络完整性
    for net in ("VBUS", "3V3", "GND"):
        if net not in design.nets:
            err("POWER_NET_MISSING", f"缺少电源网络 {net}")

    # 4. 去耦：每个 MCU VDD 引脚必须有去耦电容
    for port, net in pin_net.items():
        if port.startswith("U1."):
            pin = port.split(".", 1)[1]
            # VDD 引脚 24/36/48 与 VDDA 9；每个都应在 3V3 上
            if pin in {"24", "36", "48", "9"} and net != "3V3":
                err("MISSING_DECOUPLING", f"MCU 电源引脚 {port} 未接到 3V3（当前: {net}）")
    # 3V3 上至少有 4 颗 100nF 去耦电容
    dec = [c for c in design.components.values() if c.value == "100nF" and pin_net.get(c.designator + ".1") == "3V3"]
    if len(dec) < 4:
        warn("MISSING_DECOUPLING", f"3V3 网络上的 100nF 去耦电容只有 {len(dec)} 颗，建议 ≥4（3 个 VDD + VDDA）")

    # 5. 晶振负载电容
    if "OSC_IN" in design.nets and "OSC_OUT" in design.nets:
        if "Y1.1" not in design.nets["OSC_IN"].ports or "Y1.2" not in design.nets["OSC_OUT"].ports:
            err("CRYSTAL_LOAD_CAP_MISSING", "HSE 晶振 Y1 未正确接入 OSC_IN/OSC_OUT")
        if "C8.1" not in design.nets["OSC_IN"].ports:
            err("CRYSTAL_LOAD_CAP_MISSING", "HSE 缺少 OSC_IN 侧负载电容 C8")
        if "C9.1" not in design.nets["OSC_OUT"].ports:
            err("CRYSTAL_LOAD_CAP_MISSING", "HSE 缺少 OSC_OUT 侧负载电容 C9")

    # 6. 串口交叉检查
    if "USART1_TX" in design.nets:
        ports = design.nets["USART1_TX"].ports
        if "U1.30" not in ports or "U3.9" not in ports:
            err("UART_CROSS_MISSING", "USART1_TX 应连接 U1.30(PA9) 与 U3.9(CH340E RXD)")
    if "USART1_RX" in design.nets:
        ports = design.nets["USART1_RX"].ports
        if "U1.31" not in ports or "U3.8" not in ports:
            err("UART_CROSS_MISSING", "USART1_RX 应连接 U1.31(PA10) 与 U3.8(CH340E TXD)")

    # 7. CC 下拉
    gnd_ports = design.nets["GND"].ports if "GND" in design.nets else []
    if "CC1" in design.nets and "R4.1" not in design.nets["CC1"].ports:
        err("CC_PULLDOWN_MISSING", "CC1 未接 5.1kΩ 下拉 R4")
    if "CC2" in design.nets and "R5.1" not in design.nets["CC2"].ports:
        err("CC_PULLDOWN_MISSING", "CC2 未接 5.1kΩ 下拉 R5")
    if "R4.2" not in gnd_ports:
        err("CC_PULLDOWN_MISSING", "R4 另一端未接地")
    if "R5.2" not in gnd_ports:
        err("CC_PULLDOWN_MISSING", "R5 另一端未接地")

    # 8. 启动配置：BOOT0/BOOT1 下拉
    for net, resistor in (("BOOT0", "R2"), ("BOOT1", "R3")):
        if net in design.nets and f"{resistor}.1" not in design.nets[net].ports:
            err("BOOT_PULLDOWN_MISSING", f"{net} 未接下拉电阻 {resistor}")
        if f"{resistor}.2" not in gnd_ports:
            err("BOOT_PULLDOWN_MISSING", f"{resistor} 另一端未接地")

    # 9. 所有未连接引脚（只报告，不判错；留作报告里的风险项）
    all_pins = 0
    used = 0
    for c in design.components.values():
        pin_count = _component_pin_count(c)
        all_pins += pin_count
    used = len(pin_net)
    if used < all_pins:
        warn(
            "UNCONNECTED_PIN",
            f"{all_pins - used} 个器件引脚未连接（SWD 排针、按键等尚未落位，属 V1 已知缺口）",
        )

    # 10. 网络只有单个节点（悬空网络）
    for name, net in design.nets.items():
        if len(net.ports) < 2:
            warn("SINGLE_PORT_NET", f"网络 {name} 只有 {len(net.ports)} 个连接点: {net.ports}")

    # 11. 无源器件必须有两条支路（两端都进网表）：
    #     电阻/电容/二极管/晶振只有一脚在网络里 = 悬空，等于没接上。
    #     例：去耦电容只接了 3V3 没接 GND、TVS 只接了一端、LED 阴极悬空。
    for c in design.components.values():
        if c.category not in ("cap", "cap_hse", "cap_lse", "res", "led", "crystal_hse", "crystal_lse"):
            continue
        unconnected = [p for p in ("1", "2") if f"{c.designator}.{p}" not in pin_net]
        if unconnected:
            err(
                "COMPONENT_OPEN",
                f"{c.designator}（{c.value or c.name}）引脚 {'/'.join(unconnected)} 未连接（悬空/单端）",
                field=c.designator,
            )

    # 12. 稳压器 CE 使能脚（高有效）不能悬空：必须接 VIN（或独立使能网络）
    #     ME6211 等 SOT-23-5 LDO 的 CE 悬空可能没有输出。
    #     引脚表来自白名单 pins_claimed（SOT-23-5 惯例），只有存在 CE 定义时才查。
    for c in design.components.values():
        if c.category != "regulator" or not c.lcsc_id:
            continue
        ce_pin = _ce_pin_of(c.lcsc_id)
        if ce_pin is not None and pin_net.get(f"{c.designator}.{ce_pin}") is None:
            err("REGULATOR_CE_FLOATING", f"{c.designator} 使能脚 CE({ce_pin}) 悬空，需接 VIN")

    # 13. 复位按键应直接并在 NRST 上（按下直接把 NRST 拉低）
    if "SW1" in design.components and "NRST" in design.nets:
        nrst = design.nets["NRST"].ports
        if "SW1.1" not in nrst and "SW1.2" not in nrst:
            err("RESET_BUTTON_OPEN", "复位按键 SW1 未直接接在 NRST 上（按下无法拉低 NRST）")

    # 14. 指示灯回路：LED 阳极接限流电阻、阴极接 GND；电阻另一端接电源
    if "D2" in design.components:
        anode_net = pin_net.get("D2.1")
        cathode_net = pin_net.get("D2.2")
        if cathode_net != "GND":
            err("LED_OPEN_CIRCUIT", f"LED D2 阴极(2) 未接 GND（当前: {cathode_net}）")
        if anode_net in (None, "GND"):
            err("LED_OPEN_CIRCUIT", f"LED D2 阳极(1) 未接限流电阻（当前: {anode_net}）")
        else:
            anode_ports = design.nets[anode_net].ports if anode_net in design.nets else []
            if "R6.2" not in anode_ports:
                err("LED_LIMITER_MISSING", f"LED 阳极网络 {anode_net} 未串限流电阻 R6")

    return issues


def _component_pin_count(c) -> int:
    """粗略估算器件引脚数：MCU 48，其他按类别给典型值。"""
    if c.category == "mcu":
        return 48
    if c.category == "connector":
        return 16
    if c.category == "regulator":
        return 5
    if c.category == "serial":
        return 10
    return 2


def audit(result: GenerationResult) -> GenerationResult:
    """把规则检查结果合并进 GenerationResult。"""
    if result.design is None:
        return result
    result.issues.extend(check_design(result.design))
    result.ok = len(result.errors) == 0
    return result
