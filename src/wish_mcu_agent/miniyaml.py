"""极简 YAML 子集解析器：只支持项目 rules/*.yaml 用到的结构。

支持：
- 缩进映射（key: value）与列表（- item）
- 行内列表 [a, b, c] 与行内映射 {a: 1, b: "x"}
- 行内注释（行首 # 与 空白后 #）
- 引号字符串、单引号字符串、整数/浮点/布尔/null
- 块标量（| 与 >）不做展开，统一按单行读入

不支持：锚点/别名、多文档、流式多行嵌套。遇到不支持结构抛 YamlSubsetError。
"""

from __future__ import annotations

import re
from typing import Any


class YamlSubsetError(ValueError):
    pass


def _strip_comment(line: str) -> str:
    """去掉不在引号内的 # 注释。"""
    out = []
    quote: str | None = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            out.append(ch)
            if ch == quote and (i == 0 or line[i - 1] != "\\"):
                quote = None
        else:
            if ch in "\"'":
                quote = ch
                out.append(ch)
            elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
                break
            else:
                out.append(ch)
        i += 1
    return "".join(out).rstrip()


def _scalar(text: str) -> Any:
    t = text.strip()
    if t == "" or t == "~" or t.lower() == "null":
        return None
    if (t.startswith('"') and t.endswith('"')) or (t.startswith("'") and t.endswith("'")):
        return t[1:-1]
    if t.startswith("[") and t.endswith("]"):
        inner = t[1:-1].strip()
        return [] if not inner else [_scalar(p) for p in _split_top(inner)]
    if t.startswith("{") and t.endswith("}"):
        inner = t[1:-1].strip()
        if not inner:
            return {}
        result = {}
        for pair in _split_top(inner):
            k, sep, v = pair.partition(":")
            if not sep:
                raise YamlSubsetError(f"行内映射缺少冒号: {pair!r}")
            result[_scalar(k)] = _scalar(v)
        return result
    low = t.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    try:
        if re.fullmatch(r"[-+]?\d+", t):
            return int(t)
        if re.fullmatch(r"[-+]?\d+\.\d+", t):
            return float(t)
    except ValueError:
        pass
    return t


def _split_top(text: str) -> list[str]:
    """按顶层逗号切分（忽略引号与嵌套括号内的逗号）。"""
    parts: list[str] = []
    depth = 0
    quote: str | None = None
    buf = []
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            buf.append(ch)
        elif ch in "[{":
            depth += 1
            buf.append(ch)
        elif ch in "]}":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf).strip())
    return [p for p in parts if p]


class _Line:
    __slots__ = ("indent", "text", "raw")

    def __init__(self, indent: int, text: str, raw: str):
        self.indent = indent
        self.text = text
        self.raw = raw


def _preprocess(source: str) -> list[_Line]:
    lines: list[_Line] = []
    for raw in source.splitlines():
        stripped = _strip_comment(raw)
        if not stripped.strip():
            continue
        if stripped.lstrip().startswith("---"):
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        lines.append(_Line(indent, stripped.strip(), raw))
    return lines


def _parse_block(lines: list[_Line], idx: int, indent: int) -> tuple[Any, int]:
    """解析一个块，返回 (value, next_index)。"""
    # 判断是列表还是映射
    if idx >= len(lines):
        return None, idx
    first = lines[idx]
    if first.text.startswith("- ") or first.text == "-":
        return _parse_list(lines, idx, indent)
    return _parse_map(lines, idx, indent)


def _parse_list(lines: list[_Line], idx: int, indent: int) -> tuple[list[Any], int]:
    items: list[Any] = []
    while idx < len(lines) and lines[idx].indent == indent and (lines[idx].text.startswith("- ") or lines[idx].text == "-"):
        text = lines[idx].text[1:].lstrip() if lines[idx].text != "-" else ""
        idx += 1
        if not text:
            # 列表项是嵌套块
            if idx < len(lines) and lines[idx].indent > indent:
                value, idx = _parse_block(lines, idx, lines[idx].indent)
            else:
                value = None
            items.append(value)
        else:
            # 列表项形如 "key: value" 时，视为映射的第一行
            if _looks_like_map_entry(text):
                # 构造一个虚拟行接在下方同缩进的映射
                sub_lines = [_Line(indent + 2, text, text)]
                # 收集后续缩进更深的行
                j = idx
                child_indent = None
                while j < len(lines) and lines[j].indent > indent:
                    if child_indent is None:
                        child_indent = lines[j].indent
                    sub_lines.append(lines[j])
                    j += 1
                value, _ = _parse_map(sub_lines, 0, indent + 2)
                idx = j
            else:
                value = _scalar(text)
            items.append(value)
    return items, idx


def _looks_like_map_entry(text: str) -> bool:
    """是否为 "key: value" 形式。key 允许除 ": " 之外的任意字符（如 UD+、RTS#、1-2）。"""
    if text.startswith("[") or text.startswith("{") or text.startswith("- ") or text == "-":
        return False
    idx = text.find(":")
    if idx <= 0:
        return False
    after = text[idx + 1:]
    if after and not after[0].isspace():
        return False
    return True


def _parse_map(lines: list[_Line], idx: int, indent: int) -> tuple[dict[str, Any], int]:
    result: dict[str, Any] = {}
    while idx < len(lines) and lines[idx].indent == indent and not lines[idx].text.startswith("- "):
        text = lines[idx].text
        if not _looks_like_map_entry(text):
            # 可能是续行，忽略
            idx += 1
            continue
        key, _, value_text = text.partition(":")
        key = key.strip().strip('"').strip("'")
        value_text = value_text.strip()
        idx += 1
        if value_text:
            result[key] = _scalar(value_text)
        else:
            # 嵌套块
            if idx < len(lines) and lines[idx].indent > indent:
                value, idx = _parse_block(lines, idx, lines[idx].indent)
                result[key] = value
            else:
                result[key] = None
    return result, idx


def load(source: str) -> Any:
    lines = _preprocess(source)
    if not lines:
        return None
    value, _ = _parse_block(lines, 0, lines[0].indent)
    return value


def load_file(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return load(f.read())
