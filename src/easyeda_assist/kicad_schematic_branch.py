"""Exact wire anchors for single-sheet KiCad branch candidates."""
from __future__ import annotations

from decimal import Decimal
import hashlib
from pathlib import Path
from uuid import uuid4

from .kicad_capture import make_snapshot_source
from .kicad_sexpr import Node, parse, replace
from .storage import read_json


def _need(value, message):
    if not value:
        raise ValueError(message)


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _xy(node):
    return Decimal(node.value()), Decimal(node.value(2))


def _point(value):
    from .kicad_schematic import _point as point
    return tuple(Decimal(item) for item in point(value))


def _data(point):
    return {"x_mm": str(point[0]), "y_mm": str(point[1])}


def pin_positions(root):
    from .kicad_schematic import _symbols, _walk
    result = {}
    definitions = {node.value(): node for node in root.one("lib_symbols").children("symbol")}
    for reference, symbol in _symbols(root).items():
        _need(symbol.one("unit").value() == "1", "支路候选暂不支持多单元符号")
        # Anchors to mirrored old symbols are omitted. Other mirrored parts do
        # not prevent use of a precise, unmirrored wire/pin anchor elsewhere.
        if symbol.children("mirror"):
            continue
        angle = Decimal(symbol.one("at").value(3))
        _need(angle in {0, 90, 180, 270}, "支路候选只支持正交符号方向")
        definition = definitions.get(symbol.one("lib_id").value())
        _need(definition is not None and not definition.children("extends"), "支路需要完整内嵌库定义")
        origin = _xy(symbol.one("at"))
        points = {}
        for node in _walk(definition):
            if node.kind != "pin":
                continue
            number = node.one("number").value()
            _need(number not in points, "支路符号引脚编号重复或含多单元")
            x, y = _xy(node.one("at"))
            offset = {0: (x, -y), 90: (-y, -x), 180: (-x, y), 270: (y, x)}[angle]
            points[number] = origin[0] + offset[0], origin[1] + offset[1]
        result[reference] = {"uuid": symbol.one("uuid").value(), "pins": points}
    return result


def wire_points(wire):
    points = wire.one("pts").children("xy")
    _need(len(points) == 2, "支路锚点只支持二端直导线")
    first, second = map(_xy, points)
    _need(first != second and (first[0] == second[0] or first[1] == second[1]), "支路锚点须为非零正交线段")
    return first, second


def _on(point, first, second):
    return (first[0] == second[0] == point[0] and min(first[1], second[1]) <= point[1] <= max(first[1], second[1]) or
            first[1] == second[1] == point[1] and min(first[0], second[0]) <= point[0] <= max(first[0], second[0]))


def _intersection(a, b, c, d):
    if a[0] == b[0] and c[0] == d[0] or a[1] == b[1] and c[1] == d[1]:
        return any(_on(point, a, b) for point in (c, d)) or any(_on(point, c, d) for point in (a, b))
    if a[0] == b[0]:
        return _on((a[0], c[1]), a, b) and _on((a[0], c[1]), c, d)
    return _on((c[0], a[1]), a, b) and _on((c[0], a[1]), c, d)


def baseline(plan):
    from .kicad_schematic import _netlist
    value = plan.get("connectivity_baseline")
    _need(isinstance(value, dict) and set(value) == {"snapshot_path", "snapshot_sha256"},
          "已有网络支路必须绑定 connectivity_baseline")
    source = make_snapshot_source(value["snapshot_path"])
    _need(source["capture_state"] == "disk_files" and source["snapshot_sha256"] == value["snapshot_sha256"],
          "支路基线 snapshot 类型或 SHA256 已变化")
    snapshot = read_json(Path(source["reference"]))
    target = plan["target"]
    inputs = snapshot.get("inputs", {})
    _need(inputs.get("schematic", {}).get("sha256") == target["schematic_sha256"] and
          inputs.get("project", {}).get("sha256") == hashlib.sha256(Path(target["project"]).read_bytes()).hexdigest(),
          "支路基线 snapshot 与源工程/原理图不一致")
    return _netlist(Path(source["reference"]).parent / "netlist.xml")[1]


def context(snapshot, schematic):
    source = Path(schematic).resolve(strict=True).read_bytes().decode("utf-8")
    ref = make_snapshot_source(snapshot)
    record = read_json(Path(ref["reference"]))
    _need(ref["capture_state"] == "disk_files" and
          record.get("inputs", {}).get("schematic", {}).get("sha256") == _hash(source),
          "支路上下文必须来自同一磁盘原理图 snapshot")
    from .kicad_schematic import _netlist
    nets = _netlist(Path(ref["reference"]).parent / "netlist.xml")[1]
    root = parse(source)
    pins = pin_positions(root)
    anchors = []
    for wire in root.children("wire"):
        start, end = wire_points(wire)
        for reference, symbol in pins.items():
            for number, point in symbol["pins"].items():
                net = nets.get(reference + "." + number)
                if point in (start, end) and net and not reference.startswith("#"):
                    anchors.append({"wire_uuid": wire.one("uuid").value(),
                                    "wire_sha256": _hash(source[wire.start:wire.end]),
                                    "start": _data(start), "end": _data(end),
                                    "pin": {"reference": reference, "uuid": symbol["uuid"], "number": number, "net": net}})
    return {"kind": "kicad-schematic-branch-context", "backend": "kicad", "anchors": anchors,
            "snapshot_sha256": ref["snapshot_sha256"], "schematic_sha256": _hash(source),
            "limitations": ["只列出直接与已连接旧引脚相接的直线段；网络来自绑定 CLI 网表。",
                            "坐标单位 mm；路径避让不证明符号本体、字体、机械或电气设计通过。"]}


def review_branches(plan, source):
    """Bind old witness pins to the CLI baseline and protect old connectivity."""
    from .kicad_schematic import _symbols, _walk
    nets = baseline(plan)
    old_symbols = _symbols(parse(source))
    changes = plan["expected_pin_net_changes"]
    allowed = {"clone_symbol", "add_library_symbol", "add_branch_wire", "add_text", "add_rectangle"}
    _need(all(item["operation"] in allowed for item in plan["operations"]),
          "支路计划只允许新增器件、绑定支路和说明图形；不允许修改旧器件或任意接线")
    old_symbols = _symbols(parse(source))
    old_positions = pin_positions(parse(source))
    old_keys = {reference + "." + pin for reference, item in old_positions.items() for pin in item["pins"]}
    _need(not (changes.keys() & old_keys), "支路计划不得声明改变已有引脚网络")
    additions = {}
    libraries = {item["nickname"]: item["path"] for item in plan.get("symbol_libraries", [])}
    for operation in plan["operations"]:
        params = operation["parameters"]
        if operation["operation"] == "clone_symbol":
            _need(params["reference"] in old_symbols, "支路 clone 必须来源于原始旧符号")
            source_symbol = old_symbols[params["reference"]]
            source_lib = next(item for item in parse(source).one("lib_symbols").children("symbol")
                              if item.value() == source_symbol.one("lib_id").value())
            additions[params["new_reference"]] = {item.one("number").value()
                                                   for sub in source_lib.children("symbol") for item in _walk(sub)
                                                   if item.kind == "pin"}
        elif operation["operation"] == "add_library_symbol":
            library = parse(Path(libraries[params["library_nickname"]]).read_text(encoding="utf-8"))
            definition = next(item for item in library.children("symbol") if item.value() == params["symbol_name"])
            additions[params["reference"]] = {item.one("number").value()
                                               for sub in definition.children("symbol") for item in _walk(sub)
                                               if item.kind == "pin"}
    _need(additions, "add_branch_wire 至少需要一个本计划新增符号")
    required = {reference + "." + number for reference, numbers in additions.items() for number in numbers}
    _need(required <= changes.keys(), "新符号的每个引脚都必须显式声明 before/after 网络")
    _need(all(changes[key]["before"] is None for key in required), "新符号 before 网络必须全部为 null")
    declared = set()
    for operation in plan["operations"]:
        if operation["operation"] != "add_branch_wire":
            continue
        params = operation["parameters"]
        witness = params["anchor"]["pin"]
        _need(nets.get(witness["reference"] + "." + witness["number"]) == witness["net"],
              "支路旧引脚的网络名与绑定 CLI 网表不一致")
        _need(params["reference"] in additions and params["pin"] in additions[params["reference"]],
              "支路只允许连接本计划新增符号引脚")
        key = params["reference"] + "." + params["pin"]
        _need(key not in declared and changes[key] == {"before": None, "after": witness["net"]},
              "支路新引脚必须唯一且显式声明进入锚点网络")
        declared.add(key)
    _need(all(changes[key]["after"] is None for key in required - declared),
          "无支路连接的新引脚 before/after 必须都是 null")
    _need(set(changes) == required, "支路计划不得遗漏或声明新增符号之外的引脚")


def apply_branch(source, params):
    _need(isinstance(params, dict) and set(params) == {"anchor", "reference", "pin", "points"}, "支路参数字段无效")
    anchor = params["anchor"]
    _need(isinstance(anchor, dict) and set(anchor) == {"wire_uuid", "wire_sha256", "at", "pin"}, "支路 anchor 字段无效")
    witness = anchor["pin"]
    _need(isinstance(witness, dict) and set(witness) == {"reference", "uuid", "number", "net"} and
          all(isinstance(item, str) and item for item in witness.values()), "支路旧引脚身份无效")
    root = parse(source)
    wires = [wire for wire in root.children("wire") if wire.one("uuid").value() == anchor["wire_uuid"]]
    _need(len(wires) == 1, "支路目标导线 UUID 不唯一或已消失")
    wire = wires[0]
    original = source[wire.start:wire.end]
    _need(_hash(original) == anchor["wire_sha256"], "支路目标导线完整源 SHA256 不符")
    first, second = wire_points(wire)
    at = _point(anchor["at"])
    _need(_on(at, first, second) and at not in (first, second), "支路锚点必须在旧导线内部")
    pins = pin_positions(root)
    old = pins.get(witness["reference"])
    _need(old is not None and old["uuid"] == witness["uuid"] and old["pins"].get(witness["number"]) in (first, second),
          "支路目标导线必须直接接到绑定的旧引脚")
    old_pin_point = old["pins"][witness["number"]]
    _need(isinstance(params["reference"], str) and isinstance(params["pin"], str), "支路新增位号/引脚必须为字符串")
    new = pins.get(params["reference"])
    _need(new is not None and params["pin"] in new["pins"], "支路新引脚缺失")
    points = params["points"]
    _need(isinstance(points, list) and 2 <= len(points) <= 9, "支路路径须有 2–9 个点")
    points = [_point(point) for point in points]
    _need(points[0] == at and points[-1] == new["pins"][params["pin"]] and len(set(points)) == len(points),
          "支路路径端点与锚点/新引脚不符或路径重复")
    segments = list(zip(points, points[1:]))
    _need(all(a != b and (a[0] == b[0] or a[1] == b[1]) for a, b in segments), "支路路径须为非零正交线段")
    _need(not any(root.children(kind) for kind in ("bus", "bus_entry", "sheet")),
          "支路候选暂不支持 bus/bus_entry 或层级子页")
    for index, (a, b) in enumerate(segments):
        if index:
            c, d = segments[index - 1]
            _need(not _on(b, c, d) and not _on(c, a, b), "支路路径相邻线段回折重叠")
        for c, d in segments[:index - 1] if index > 1 else []:
            _need(not _intersection(a, b, c, d), "支路路径自交或重叠")
        for other in root.children("wire"):
            c, d = wire_points(other)
            if not _intersection(a, b, c, d):
                continue
            _need(other == wire and index == 0 and
                  (a[0] == b[0]) != (c[0] == d[0]), "支路接触了未授权旧线或沿旧线重叠")
        for reference, item in pins.items():
            for number, point in item["pins"].items():
                if _on(point, a, b):
                    _need(reference == params["reference"] and number == params["pin"] and index == len(segments) - 1 and point == b,
                          "支路路径接触了其它引脚")
        for kind in ("label", "global_label", "hierarchical_label", "junction", "no_connect"):
            for item in root.children(kind):
                _need(not _on(_xy(item.one("at")), a, b), "支路路径接触了已有标号、junction 或 no_connect")
    # Keep the original wire UUID/style on the first half; only the second
    # half, branch segments and junction receive new UUIDs.
    def half(start, end, *, new_id):
        node = parse(original)
        xy = node.one("pts").children("xy")
        edits = []
        for item, point in zip(xy, (start, end)):
            for index, value in enumerate(point, 1):
                atom = item.atom(index)
                edits.append((atom.start, atom.end, str(value)))
        if new_id:
            atom = node.one("uuid").atom()
            edits.append((atom.start, atom.end, str(uuid4())))
        return replace(original, edits)

    fragments = [half(first, at, new_id=old_pin_point != first),
                 half(at, second, new_id=old_pin_point != second)]
    for start, end in segments:
        fragments.append(f'(wire (pts (xy {start[0]} {start[1]}) (xy {end[0]} {end[1]})) '
                         f'(stroke (width 0) (type default)) (uuid {uuid4()}))')
    _need(not any(_xy(item.one("at")) == at for item in root.children("junction")), "支路锚点已经有 junction，请重新核对网络范围")
    fragments.append(f'(junction (at {at[0]} {at[1]}) (diameter 0) (color 0 0 0 0) (uuid {uuid4()}))')
    return replace(source, [(wire.start, wire.end, "\n  ".join(fragments))])


def readback(plan, before, after):
    """Verify old UUID records and the complete wire/junction delta independently."""
    from collections import Counter
    before_root, after_root = parse(before), parse(after)

    def records(root, source):
        result = {}
        for node in root.items:
            if hasattr(node, "children") and node.children("uuid"):
                identity = node.one("uuid").value()
                _need(identity not in result, "支路回读发现重复对象 UUID")
                result[identity] = (node, source[node.start:node.end])
        return result

    old, new = records(before_root, before), records(after_root, after)
    branches = [item["parameters"] for item in plan["operations"] if item["operation"] == "add_branch_wire"]
    targets = {item["anchor"]["wire_uuid"] for item in branches}
    _need(targets <= old.keys() and old.keys() <= new.keys(), "支路回读丢失旧对象 UUID")
    _need(all(old[key][1] == new[key][1] for key in old.keys() - targets), "支路回读发现范围外旧对象源变化")

    def edge(a, b):
        return tuple(sorted((a, b)))

    def rules(node):
        def semantic(item):
            if isinstance(item, Node):
                return tuple(semantic(child) for child in item.items)
            return item.value
        return tuple(semantic(item) for item in node.items if not isinstance(item, Node) or item.kind not in {"pts", "uuid"})

    expected = Counter((edge(*wire_points(node)), rules(node)) for node in before_root.children("wire"))
    default_rules = rules(parse('(wire (pts (xy 0 0) (xy 1 0)) (stroke (width 0) (type default)) (uuid fixture))'))
    for params in branches:
        anchor = params["anchor"]
        first, second = wire_points(old[anchor["wire_uuid"]][0])
        at = _point(anchor["at"])
        old_rules = rules(old[anchor["wire_uuid"]][0])
        expected[(edge(first, second), old_rules)] -= 1
        expected.update([(edge(first, at), old_rules), (edge(at, second), old_rules)])
        points = [_point(item) for item in params["points"]]
        expected.update((edge(a, b), default_rules) for a, b in zip(points, points[1:]))
    actual = Counter((edge(*wire_points(node)), rules(node)) for node in after_root.children("wire"))
    _need(+expected == actual, "支路回读完整导线边多重集与计划不一致")
    expected_junctions = Counter(_xy(node.one("at")) for node in before_root.children("junction"))
    expected_junctions.update(_point(params["anchor"]["at"]) for params in branches)
    _need(expected_junctions == Counter(_xy(node.one("at")) for node in after_root.children("junction")),
          "支路回读 junction 几何与计划不一致")
    return {"unrelated_old_uuid_records_preserved": True, "old_wire_coverage_and_declared_branch_edges_match": True,
            "junctions_match": True, "old_uuid_records_verified": len(old), "branches": len(branches),
            "wires_before": len(before_root.children("wire")), "wires_after": len(after_root.children("wire")),
            "visual_review": "pending"}
