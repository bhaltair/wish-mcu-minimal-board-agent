"""数据模型：需求、器件、网表与生成结果。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class BoardRequest:
    """用户需求（第一版可识别的字段）。"""

    mcu: str = "STM32F103C8T6"
    supply: str = "usb-c-5v"
    board_width_mm: float | None = 60.0
    board_height_mm: float | None = 40.0
    layers: int = 2
    mounting_holes: int = 4
    mounting_hole_mm: float = 3.2
    debug: str = "swd"
    # 可选功能块：默认全开，需求里出现显式否定时才关闭。
    # 这四项是真正改变原理图（器件 + 网表）的开关，其余字段只影响 PCB 阶段与门禁。
    uart: bool = True       # USB 转串口 CH340E + 串口排针 J3
    led: bool = True        # 电源指示灯 D2 + 限流电阻 R6
    hse: bool = True        # 8MHz 高速晶振 Y1 + 负载电容 C8/C9
    lse: bool = True        # 32.768kHz 低速晶振 Y2 + 负载电容 C10/C11
    # 第一版不支持的需求，用于显式拒绝而不是静默生成
    unsupported: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ValidationIssue:
    """需求或规则校验产生的一条问题。"""

    code: str
    severity: str  # error / warning / info
    message: str
    field: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Component:
    """原理图中的一颗器件。"""

    designator: str
    lcsc_id: str
    name: str
    value: str | None = None
    category: str = "other"
    footprint: str | None = None


@dataclass
class Net:
    """一个网络：网络名 + 端口列表（位号.引脚）。"""

    name: str
    ports: list[str] = field(default_factory=list)

    def add(self, designator: str, pin: str) -> None:
        port = f"{designator}.{pin}"
        if port not in self.ports:
            self.ports.append(port)
        # 同一点重复添加时保持输入顺序，便于报告稳定


@dataclass
class BoardDesign:
    """一张完整的“设计稿”：器件清单 + 网络表。与具体 EDA 文件格式无关。"""

    components: dict[str, Component] = field(default_factory=dict)
    nets: dict[str, Net] = field(default_factory=dict)

    def add_component(self, component: Component) -> None:
        if component.designator in self.components:
            raise ValueError(f"重复位号: {component.designator}")
        self.components[component.designator] = component

    def connect(self, net: str, designator: str, pin: str) -> None:
        if designator not in self.components:
            raise ValueError(f"未定义的位号: {designator}")
        self.nets.setdefault(net, Net(net)).add(designator, pin)

    def to_dict(self) -> dict[str, Any]:
        return {
            "components": [asdict(c) for c in self.components.values()],
            "nets": [{"name": n.name, "ports": n.ports} for n in self.nets.values()],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BoardDesign":
        """从 design.json 还原设计稿（to_dict 的逆操作，供写工程/回读比对使用）。"""
        d = cls()
        for c in data.get("components", []):
            d.add_component(Component(**c))
        for n in data.get("nets", []):
            d.nets[n["name"]] = Net(n["name"], list(n.get("ports", [])))
        return d


@dataclass
class GenerationResult:
    """一次生成/审计的结果汇总。"""

    ok: bool
    issues: list[ValidationIssue] = field(default_factory=list)
    request: BoardRequest | None = None
    design: BoardDesign | None = None
    statistics: dict[str, Any] = field(default_factory=dict)

    def add(self, issue: ValidationIssue) -> None:
        self.issues.append(issue)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "issues": [i.to_dict() for i in self.issues],
            "request": self.request.to_dict() if self.request else None,
        }
