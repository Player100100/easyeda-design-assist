"""Bounded connectivity queries over one hash-verified KiCad netlist artifact."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from pathlib import PureWindowsPath
import xml.etree.ElementTree as ET


MAX_NETLIST_BYTES = 20 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 5 * 1024 * 1024
MAX_NET_MEMBERS = 2000


def _netlist_bytes(snapshot_dir: Path, snapshot: dict) -> tuple[bytes, str]:
    if not isinstance(snapshot, dict):
        raise ValueError("KiCad 快照必须是 JSON 对象")
    if (snapshot.get("schema_version") != 1 or snapshot.get("backend") != "kicad" or
            snapshot.get("capture_state") != "disk_files"):
        raise ValueError("需要 schema_version=1 的 KiCad 磁盘态快照")
    artifacts = snapshot.get("artifacts")
    if not isinstance(artifacts, list):
        raise ValueError("快照缺少 artifact 清单")
    matches = [item for item in artifacts if isinstance(item, dict) and item.get("file") == "netlist.xml"]
    if len(matches) != 1:
        raise ValueError("快照必须且只能引用一个 netlist.xml")
    relative = matches[0]["file"]
    if (not isinstance(relative, str) or Path(relative).name != relative or
            PureWindowsPath(relative).name != relative):
        raise ValueError("网表 artifact 路径无效")
    path = snapshot_dir / relative
    try:
        resolved_path = path.resolve(strict=True)
    except OSError as exc:
        raise ValueError("快照网表文件缺失") from exc
    if resolved_path.parent != snapshot_dir.resolve() or not resolved_path.is_file():
        raise ValueError("快照网表文件缺失或越出采集目录")
    if resolved_path.stat().st_size > MAX_NETLIST_BYTES:
        raise ValueError("KiCad 网表超过 20 MiB 查询上限")
    expected_hash = matches[0].get("sha256")
    if (not isinstance(expected_hash, str) or len(expected_hash) != 64 or
            any(char not in "0123456789abcdefABCDEF" for char in expected_hash)):
        raise ValueError("KiCad 网表 artifact SHA256 格式无效")
    content = resolved_path.read_bytes()
    actual_hash = hashlib.sha256(content).hexdigest()
    if actual_hash != expected_hash.lower():
        raise ValueError("KiCad 网表哈希与快照清单不符")
    return content, actual_hash


def _text(element, path: str) -> str:
    child = element.find(path)
    return child.text or "" if child is not None else ""


def _load_netlist(content: bytes):
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise ValueError(f"KiCad 网表 XML 格式无效: {exc}") from exc
    if root.tag != "export":
        raise ValueError("KiCad 网表根元素不是 export")

    components = {}
    for item in root.findall("./components/comp"):
        reference = item.get("ref")
        if not isinstance(reference, str) or not reference.strip() or reference in components:
            raise ValueError("KiCad 网表器件位号缺失或重复")
        fields = {
            field.get("name"): field.text or ""
            for field in item.findall("./fields/field")
            if isinstance(field.get("name"), str)
        }
        components[reference] = {
            "reference": reference,
            "value": _text(item, "value"),
            "footprint": _text(item, "footprint"),
            "datasheet": _text(item, "datasheet"),
            "fields": fields,
        }

    nets = {}
    component_nets = {reference: set() for reference in components}
    pins_by_component = {reference: {} for reference in components}
    for item in root.findall("./nets/net"):
        code = item.get("code")
        name = item.get("name", "")
        if not isinstance(code, str) or not code or code in nets or not isinstance(name, str):
            raise ValueError("KiCad 网表网络 code 缺失/重复或 name 无效")
        nodes = []
        for node in item.findall("node"):
            reference, pin = node.get("ref"), node.get("pin")
            if reference not in components or not isinstance(pin, str) or not pin:
                raise ValueError("KiCad 网表网络节点缺少有效器件或引脚身份")
            existing = pins_by_component[reference].get(pin)
            if existing is not None and existing != code:
                raise ValueError(f"引脚 {reference}.{pin} 被映射到多个网络")
            pins_by_component[reference][pin] = code
            nodes.append({
                "reference": reference,
                "pin": pin,
                "pinfunction": node.get("pinfunction"),
                "pintype": node.get("pintype"),
            })
        nets[code] = {"code": code, "name": name, "nodes": nodes}
        if name.strip():
            for node in nodes:
                component_nets[node["reference"]].add(code)

    if not components or not nets:
        raise ValueError("KiCad 网表没有可查询的器件或网络")
    return components, nets, component_nets


def inspect(snapshot_file, *, designator: str | None = None, net: str | None = None,
            depth: int = 1, limit: int = 100) -> dict:
    if sum(value is not None for value in (designator, net)) != 1:
        raise ValueError("必须且只能指定 designator 或 net")
    if not 1 <= depth <= 3 or not 1 <= limit <= 500:
        raise ValueError("depth 范围 1–3，limit 范围 1–500")
    snapshot_path = Path(snapshot_file).expanduser().resolve(strict=True)
    if not snapshot_path.is_file():
        raise ValueError("KiCad 快照必须是文件")
    snapshot_bytes = snapshot_path.read_bytes()
    if len(snapshot_bytes) > MAX_SNAPSHOT_BYTES:
        raise ValueError("KiCad 快照超过 5 MiB 查询上限")
    try:
        snapshot = json.loads(snapshot_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"KiCad 快照 JSON 格式无效: {exc}") from exc
    netlist_content, netlist_digest = _netlist_bytes(snapshot_path.parent, snapshot)
    inputs = snapshot.get("inputs")
    if not isinstance(inputs, dict):
        raise ValueError("KiCad 快照缺少 inputs 身份记录")
    components, nets, component_nets = _load_netlist(netlist_content)

    seed_nets = set()
    if net is not None:
        seed_nets = {code for code, item in nets.items() if item["name"] == net and net.strip()}
        if len(seed_nets) != 1:
            raise ValueError("快照中网络不存在或名称不唯一；按名称精确匹配")
        seeds = set()
    else:
        seeds = {reference for reference in components if reference == designator}
        if len(seeds) != 1:
            raise ValueError("快照中位号不存在")

    visited = set(seeds)
    frontier = set(seeds)
    traversed = set(seed_nets)
    truncated = False
    for step in range(depth):
        current_nets = seed_nets if net is not None and step == 0 else set().union(
            *(component_nets[reference] for reference in frontier)
        ) if frontier else set()
        traversed.update(current_nets)
        reached = {
            node["reference"]
            for code in current_nets
            for node in nets[code]["nodes"]
        } - visited
        room = max(0, limit - len(visited))
        frontier = set(sorted(reached)[:room])
        truncated |= len(reached) > room
        visited.update(frontier)
        if truncated or not frontier:
            break

    result_nets = []
    for code in sorted(traversed, key=lambda value: (nets[value]["name"], value)):
        item = nets[code]
        members = [node for node in item["nodes"] if node["reference"] in visited]
        retained = members[:MAX_NET_MEMBERS]
        omitted = len(item["nodes"]) - len(retained)
        truncated |= omitted > 0
        result_nets.append({
            "code": code,
            "name": item["name"],
            "members": retained,
            "total_members": len(item["nodes"]),
            "omitted_members": omitted,
        })

    return {
        "schema_version": 1,
        "kind": "kicad-connectivity-query",
        "capture_state": "disk_files",
        "snapshot_path": str(snapshot_path),
        "snapshot_sha256": hashlib.sha256(snapshot_bytes).hexdigest(),
        "netlist_sha256": netlist_digest,
        "inputs": inputs,
        "query": {"designator": designator, "net": net, "depth": depth, "limit": limit},
        "components": {reference: components[reference] for reference in sorted(visited)},
        "nets": result_nets,
        "truncated": truncated,
        "limitations": snapshot.get("limitations", []) + [
            "未分配/空名网络不加入邻接遍历，不因空名称把引脚合并。",
            "网络连通性不代表信号方向、功能或电气参数。",
        ],
    }
