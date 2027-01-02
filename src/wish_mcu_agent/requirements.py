"""需求解析与校验：把用户的一句话需求变成 BoardRequest，并显式列出不支持项。"""

from __future__ import annotations

import re

from .models import BoardRequest, ValidationIssue

# 第一版仅支持“USB-C 5V 单电源、3.3V 系统、双层板、单颗白名单 MCU”
SUPPORTED_MCUS = {"STM32F103C8T6": "C8734"}

_MCU_ALIASES = {
    "stm32f103c8t6": "STM32F103C8T6",
    "stm32f103c8": "STM32F103C8T6",
    "stm32f103": "STM32F103C8T6",
    "f103c8t6": "STM32F103C8T6",
    "f103c8": "STM32F103C8T6",
}

_UNSUPPORTED_PATTERNS = {
    "wireless": r"无线|wifi|wi-fi|蓝牙|bluetooth|ble|zigbee|lora|nrf|esp32|射频",
    "motor_driver": r"电机|马达|motor|步进|servo|舵机",
    "high_voltage": r"\b(12|24|36|48|110|220)\s*v\b|交流|220v|24v|12v",
    "multi_mcu": r"双主控|两颗主控|双mcu|两颗mcu",
    "bga": r"bga",
    "usb_data": r"usb\s*2\.0\s*数据|usb\s*通讯|usb\s*数据",
}


def _extract_number(text: str, pattern: str) -> float | None:
    m = re.search(pattern, text, re.IGNORECASE)
    if not m:
        return None
    try:
        return float(m.group(1))
    except (TypeError, IndexError):
        return None


# 可选功能块的显式否定。只认"紧贴关键词之前"的否定词，
# 避免把"需要串口""带指示灯"这类正面描述误判成关闭。
_NEG_WORDS = r"(?:不需要|不需|无需|无须|毋需|不要|不用|不带|不含|省略|省掉|去掉|禁用|关闭|不加)"
_FEATURE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "uart": ("串口", "uart", "usart", "ch340", "usb转串口", "usb-uart"),
    "led": ("指示灯", "led", "电源灯", "状态灯"),
    "hse": ("8mhz", "高速晶振", "hse", "主晶振"),
    "lse": ("32.768", "32k", "低速晶振", "lse", "rtc晶振"),
}


def _has_negation(text: str, keyword: str) -> bool:
    for m in re.finditer(re.escape(keyword), text, re.IGNORECASE):
        prefix = text[max(0, m.start() - 16):m.start()]
        if re.search(_NEG_WORDS + r"[^，。；、,;]{0,6}$", prefix, re.IGNORECASE):
            return True
    return False


def feature_switches(text: str) -> dict[str, bool]:
    """返回真正改变原理图的可选功能块开关；默认全开，仅显式否定才关闭。"""
    low = text.lower()
    off: set[str] = set()
    # "不要晶振"这类总否定同时关掉 HSE 与 LSE
    if _has_negation(low, "晶振"):
        off.update(("hse", "lse"))
    for feat, keywords in _FEATURE_KEYWORDS.items():
        if any(_has_negation(low, kw.lower()) for kw in keywords):
            off.add(feat)
    return {k: k not in off for k in ("uart", "led", "hse", "lse")}


def parse_request(text: str) -> tuple[BoardRequest, list[ValidationIssue]]:
    """从自由文本中提取需求字段。未提到的字段用默认值，不猜测关键参数。"""
    req = BoardRequest()
    issues: list[ValidationIssue] = []
    low = text.lower()

    # MCU
    mcu = None
    for alias, canonical in _MCU_ALIASES.items():
        if alias in low:
            mcu = canonical
            break
    if mcu:
        req.mcu = mcu
    elif "主控" in text and ("随便" in text or "你选" in text or "推荐" in text or "任意" in text):
        issues.append(
            ValidationIssue(
                code="MCU_AMBIGUOUS",
                severity="error",
                field="mcu",
                message="主控型号未指定（“随便选/你选”），第一版只支持白名单内的 STM32F103C8T6，请明确型号。",
            )
        )
    else:
        issues.append(
            ValidationIssue(
                code="MCU_MISSING",
                severity="error",
                field="mcu",
                message=f"未识别到 MCU 型号。第一版支持：{', '.join(SUPPORTED_MCUS)}。",
            )
        )

    # 尺寸
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*[×xX*]\s*(\d+(?:\.\d+)?)", text)
    if m:
        req.board_width_mm = float(m.group(1))
        req.board_height_mm = float(m.group(2))

    # 供电
    if "usb-c" in low or "type-c" in low or "typec" in low or "usbc" in low:
        req.supply = "usb-c-5v"
    elif "dc" in low and ("接口" in text or "降压" in text or "适配器" in text):
        req.supply = "dc"
        issues.append(
            ValidationIssue(
                code="SUPPLY_UNSUPPORTED",
                severity="error",
                field="supply",
                message="第一版只支持 USB-C 5V 输入，不支持 DC 适配器/多电压输入。",
            )
        )

    # 晶振频率：HSE 必须在 4~16 MHz 之间
    mhz = re.search(r"(\d+(?:\.\d+)?)\s*mhz", text, re.IGNORECASE)
    if mhz:
        f = float(mhz.group(1))
        if not (4 <= f <= 16):
            issues.append(
                ValidationIssue(
                    code="CRYSTAL_OUT_OF_RANGE",
                    severity="error",
                    field="hse",
                    message=f"HSE 晶振 {f:g} MHz 超出 STM32F103C8T6 允许范围（4~16 MHz，推荐 8 MHz）。",
                )
            )

    # 层数
    if re.search(r"四层|4层|4\s*层", text):
        req.layers = 4
        issues.append(
            ValidationIssue(
                code="LAYERS_UNSUPPORTED",
                severity="error",
                field="layers",
                message="第一版只支持双层板，四层板不在范围内。",
            )
        )

    # 安装孔
    if "m3" in low or "安装孔" in text:
        req.mounting_holes = 4
    nh = _extract_number(text, r"(\d+)\s*个\s*m3")
    if nh and nh < 4:
        req.mounting_holes = int(nh)

    # 接口
    if "swd" in low or "调试口" in text or "下载口" in text:
        req.debug = "swd"
    if "串口" in text or "uart" in low or "usart" in low:
        req.uart = True

    # 可选功能块：显式否定才关闭，默认全开（这是"许愿"真正改变原理图的入口）
    for feat, enabled in feature_switches(text).items():
        setattr(req, feat, enabled)

    # 不支持项（显式拒绝）
    for key, pattern in _UNSUPPORTED_PATTERNS.items():
        if re.search(pattern, text, re.IGNORECASE) and key not in ("high_voltage",):
            req.unsupported.append(key)
            issues.append(
                ValidationIssue(
                    code=f"UNSUPPORTED_{key.upper()}",
                    severity="error",
                    field="unsupported",
                    message=f"第一版不支持：{key}。可在后续版本扩展，或拆成独立需求。",
                )
            )
    if re.search(_UNSUPPORTED_PATTERNS["high_voltage"], text, re.IGNORECASE):
        issues.append(
            ValidationIssue(
                code="UNSUPPORTED_HIGH_VOLTAGE",
                severity="error",
                field="supply",
                message="第一版只支持 5V 供电（USB-C），不支持 12V/24V 等高电压。",
            )
        )
        req.unsupported.append("high_voltage")

    # 尺寸范围
    if req.board_width_mm and req.board_height_mm:
        if req.board_width_mm > 100 or req.board_height_mm > 100:
            issues.append(
                ValidationIssue(
                    code="BOARD_TOO_LARGE",
                    severity="warning",
                    field="board",
                    message="板框超过 100×100 mm，不再适用免费打样参考尺寸，成本需重新评估。",
                )
            )
        if req.board_width_mm < 20 or req.board_height_mm < 20:
            issues.append(
                ValidationIssue(
                    code="BOARD_TOO_SMALL",
                    severity="warning",
                    field="board",
                    message="板框小于 20 mm，器件布局与安装孔可能需要人工复核。",
                )
            )

    return req, issues
