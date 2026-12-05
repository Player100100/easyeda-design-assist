"""Small, bounded KiCad S-expression reader with lossless source spans.

Edits replace explicit spans; unrelated records are never serialized again.
This module does not evaluate expressions or resolve library references.
"""
from __future__ import annotations

from dataclasses import dataclass
import json


@dataclass(frozen=True)
class Atom:
    value: str
    start: int
    end: int


@dataclass(frozen=True)
class Node:
    items: tuple
    start: int
    end: int

    @property
    def kind(self):
        return self.items[0].value if self.items and isinstance(self.items[0], Atom) else ""

    def children(self, kind):
        return [item for item in self.items if isinstance(item, Node) and item.kind == kind]

    def one(self, kind):
        values = self.children(kind)
        if len(values) != 1:
            raise ValueError(f"KiCad {self.kind} 必须含唯一 {kind}，实际 {len(values)}")
        return values[0]

    def atom(self, index=1):
        if index >= len(self.items) or not isinstance(self.items[index], Atom):
            raise ValueError(f"KiCad {self.kind} 缺少第 {index} 个原子字段")
        return self.items[index]

    def value(self, index=1):
        return self.atom(index).value


def quoted(value: str) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError("KiCad 字符串无效")
    return json.dumps(value, ensure_ascii=False)


def parse(source: str) -> Node:
    if not isinstance(source, str) or len(source.encode("utf-8")) > 20 * 1024 * 1024:
        raise ValueError("KiCad S-expression 超过 20 MiB 上限")
    offset, count = 0, 0

    def whitespace():
        nonlocal offset
        while offset < len(source) and source[offset].isspace():
            offset += 1

    def read(depth):
        nonlocal offset, count
        count += 1
        if depth > 64 or count > 500_000:
            raise ValueError("KiCad S-expression 嵌套或字段数量超限")
        whitespace()
        start = offset
        if offset >= len(source):
            raise ValueError("KiCad S-expression 意外结束")
        if source[offset] == "(":
            offset += 1
            items = []
            while True:
                whitespace()
                if offset >= len(source):
                    raise ValueError("KiCad S-expression 缺少右括号")
                if source[offset] == ")":
                    offset += 1
                    node = Node(tuple(items), start, offset)
                    if not node.kind:
                        raise ValueError("KiCad S-expression 缺少类型名")
                    return node
                items.append(read(depth + 1))
        if source[offset] == '"':
            offset += 1
            chars = []
            escapes = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
            while offset < len(source):
                char = source[offset]
                offset += 1
                if char == '"':
                    return Atom("".join(chars), start, offset)
                if char == "\\":
                    if offset >= len(source):
                        break
                    char = source[offset]
                    offset += 1
                    if char not in escapes:
                        raise ValueError(f"KiCad 字符串含未支持转义：\\{char}")
                    char = escapes[char]
                chars.append(char)
            raise ValueError("KiCad 字符串未闭合")
        while offset < len(source) and not source[offset].isspace() and source[offset] not in '()"':
            offset += 1
        if offset == start:
            raise ValueError("KiCad S-expression 含意外字符")
        return Atom(source[start:offset], start, offset)

    root = read(0)
    whitespace()
    if offset != len(source) or not isinstance(root, Node):
        raise ValueError("KiCad 文件必须包含唯一根表达式")
    return root


def replace(source: str, edits: list[tuple[int, int, str]]) -> str:
    """Apply non-overlapping span edits, retaining every other byte of UTF-8 text."""
    boundary = len(source)
    for start, end, value in sorted(edits, reverse=True):
        if not 0 <= start <= end <= boundary:
            raise ValueError("KiCad 修改范围越界或重叠")
        source = source[:start] + value + source[end:]
        boundary = start
    return source
