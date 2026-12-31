"""白名单加载：rules/selection-whitelist.yaml"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from . import miniyaml


class WhitelistError(Exception):
    pass


class Whitelist:
    def __init__(self, path: str | Path | None = None):
        if path is None:
            path = Path(__file__).resolve().parents[2] / "rules" / "selection-whitelist.yaml"
        self.path = Path(path)
        if not self.path.exists():
            raise WhitelistError(f"白名单不存在: {self.path}")
        self.data: dict[str, Any] = miniyaml.load_file(str(self.path)) or {}
        self._by_lcsc: dict[str, dict[str, Any]] = {}
        self._index()

    # ------------------------------------------------------------------ 索引
    def _index(self) -> None:
        def walk(node: Any) -> None:
            if isinstance(node, dict):
                if "lcsc_id" in node and isinstance(node["lcsc_id"], str):
                    self._by_lcsc.setdefault(node["lcsc_id"], node)
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)

        walk(self.data)

    # ------------------------------------------------------------------ 查询
    def mcu(self, name: str | None = None) -> dict[str, Any]:
        items = self.data.get("mcu", [])
        if not items:
            raise WhitelistError("白名单缺少 mcu")
        if name:
            for m in items:
                if m["name"].lower() == name.lower():
                    return m
            raise WhitelistError(f"白名单中没有 MCU: {name}")
        return items[0]

    def mcu_lcsc(self) -> str:
        return self.mcu()["lcsc_id"]

    def first(self, group: str, key: str) -> dict[str, Any]:
        items = self.data.get(group, {}).get(key) or []
        if not items:
            raise WhitelistError(f"白名单缺少 {group}.{key}")
        return items[0]

    def crystal(self, frequency_hz: int) -> dict[str, Any]:
        for c in self.data.get("crystals", []):
            if c.get("frequency_hz") == frequency_hz and c.get("lcsc_id") != "TBD":
                return c
        raise WhitelistError(f"白名单缺少 {frequency_hz} Hz 晶振")

    def cap(self, value: str) -> str:
        return self._passive("capacitor", value)

    def res(self, value: str) -> str:
        return self._passive("resistor", value)

    def led(self) -> str:
        items = self.data.get("passives", {}).get("led") or []
        if not items or items[0].get("lcsc_id") == "TBD":
            raise WhitelistError("白名单 LED 料号仍是 TBD，需先在基础库选定")
        return items[0]["lcsc_id"]

    def switch(self) -> dict[str, Any]:
        items = self.data.get("passives", {}).get("switch") or []
        if not items:
            raise WhitelistError("白名单缺少轻触开关")
        return items[0]

    def header(self) -> dict[str, Any]:
        items = self.data.get("passives", {}).get("header") or []
        if not items:
            raise WhitelistError("白名单缺少排针")
        return items[0]

    def _passive(self, kind: str, value: str) -> str:
        for c in self.data.get("passives", {}).get(kind, []):
            if c.get("value") == value and c.get("lcsc_id") != "TBD":
                return c["lcsc_id"]
        raise WhitelistError(f"白名单缺少 {kind} {value}")

    def footprint_of(self, lcsc: str) -> str | None:
        item = self._by_lcsc.get(lcsc)
        if not item:
            return None
        return item.get("package")

    def name_of(self, lcsc: str) -> str | None:
        item = self._by_lcsc.get(lcsc)
        return item.get("name") if item else None

    def all_lcsc_ids(self) -> set[str]:
        return set(self._by_lcsc)

    def stats(self) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)
        for item in self._by_lcsc.values():
            counts[item.get("class", "?")] += 1

        return dict(counts)
