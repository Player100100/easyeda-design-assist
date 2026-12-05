"""Bounded schematic candidate construction for KiCad without schematic IPC.

Only a new, isolated project copy is written here. Applying a candidate to a
closed disk project is a separate, explicitly approved kicad_apply operation.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET
from uuid import uuid4

from .kicad_exports import _copy_inputs, _project_inventory, _resolved_file, _sha256
from .kicad_plan_origin import check_origin
from .kicad_sexpr import Node, parse, quoted, replace
from .kicad_schematic_readability import analyze, compare_reports, page, policy, summary, PAPERS
from .storage import external, initialize, new_id, now, read_json, write_new

OPERATIONS = {"set_symbol_property", "clone_symbol", "move_symbol", "rotate_symbol",
              "add_library_symbol", "add_wire", "add_label", "add_global_label", "add_junction",
              "add_text", "add_rectangle", "add_branch_wire", "set_paper",
              "add_functional_block", "set_symbol_field_position"}
LAYOUT_OPERATIONS = {"move_symbol", "rotate_symbol", "add_text", "add_rectangle", "set_paper",
                     "add_functional_block", "set_symbol_field_position"}
PROPERTIES = {"Value", "Footprint", "Datasheet", "Description"}


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _hash(value):
    return hashlib.sha256(value).hexdigest()


def _number(value):
    _need(type(value) in (str, int, float), "KiCad 坐标必须为有限数值")
    _need(len(str(value)) <= 32, "KiCad 坐标字符串超限")
    try:
        number = Decimal(str(value))
        valid_precision = number == number.quantize(Decimal("0.000001"))
    except InvalidOperation as exc:
        raise ValueError("KiCad 坐标无效或精度超限") from exc
    _need(number.is_finite() and abs(number) <= 10000, "KiCad 坐标超限")
    _need(valid_precision, "KiCad 坐标精度超过纳米")
    return format(number, "f")


def _point(value):
    _need(isinstance(value, dict) and set(value) == {"x_mm", "y_mm"}, "KiCad 位置须声明 x_mm/y_mm")
    return _number(value["x_mm"]), _number(value["y_mm"])


def _properties(node):
    values = {}
    for child in node.children("property"):
        _need(child.value() not in values, "KiCad 符号属性重名")
        values[child.value()] = child
    return values


def _symbols(root):
    result = {}
    for node in root.children("symbol"):
        props = _properties(node)
        _need("Reference" in props, "KiCad 符号缺少 Reference")
        reference = props["Reference"].value(2)
        _need(reference not in result, "首期候选不支持重复位号/多单元符号")
        result[reference] = node
    return result


def _walk(node):
    yield node
    for item in node.items:
        if isinstance(item, Node):
            yield from _walk(item)


def inspect_schematic(schematic) -> dict:
    path = _resolved_file(schematic, ".kicad_sch", "KiCad 原理图")
    source = path.read_bytes().decode("utf-8")
    root = parse(source)
    _need(root.kind == "kicad_sch", "输入不是 KiCad 原理图")
    return {"schema_version": 1, "kind": "kicad-schematic-context", "backend": "kicad",
            "capture_state": "disk_files", "schematic_sha256": _sha256(path),
            "format_version": root.one("version").value(),
            "root_uuid": root.one("uuid").value(),
            "sheet_count": len(root.children("sheet")),
            "symbols": [{"reference": ref, "uuid": node.one("uuid").value(),
                         "lib_id": node.one("lib_id").value(),
                         "at_mm": [node.one("at").value(i) for i in (1, 2, 3)],
                         "properties": {key: child.value(2) for key, child in _properties(node).items()}}
                        for ref, node in sorted(_symbols(root).items())],
            "limitations": ["磁盘结构与属性查询；不含未保存编辑，不从坐标推断网络。"]}


def new_plan(project, schematic, request, *, symbol_libraries=(), connectivity_snapshot=None,
             readability_policy=None, layout_only=False):
    project = _resolved_file(project, ".kicad_pro", "KiCad 工程")
    schematic = _resolved_file(schematic, ".kicad_sch", "KiCad 原理图")
    _need(project.parent == schematic.parent and project.stem == schematic.stem,
          "工程和原理图须同目录同主名")
    _need(isinstance(request, str) and request.strip(), "原理图计划缺少 request")
    context = inspect_schematic(schematic)
    _need(context["sheet_count"] == 0, "首期原理图候选仅支持无子页的单页工程")
    libraries, seen = [], set()
    for library in symbol_libraries:
        _need(isinstance(library, dict) and set(library) == {"nickname", "path"},
              "symbol library binding 需要 nickname/path")
        nickname = library["nickname"]
        path = _resolved_file(library["path"], ".kicad_sym", "KiCad symbol library")
        _need(isinstance(nickname, str) and re.fullmatch(r"[A-Za-z0-9_.+-]{1,128}", nickname),
              "KiCad symbol library nickname 无效")
        _need(nickname not in seen, "KiCad symbol library nickname 重复")
        seen.add(nickname)
        libraries.append({"nickname": nickname, "path": str(path), "sha256": _sha256(path)})
    plan = {"schema_version": 1, "kind": "kicad-schematic-candidate-plan",
            "id": new_id("kicad-sch-plan"), "created_at": now(), "request": request.strip(),
            "target": {"project": str(project), "schematic": str(schematic),
                       "inventory": _inventory(project.parent),
                       "schematic_sha256": context["schematic_sha256"]},
            "operations": [], "expected_pin_net_changes": {}, "symbol_libraries": libraries,
            "readability": policy(readability_policy),
            "edit_intent": "layout_only" if layout_only else "circuit_edit",
            "limitations": ["只生成独立候选副本，不写原工程或当前编辑器。",
                            "候选须另行视觉/电气复核；不自动同步 PCB、保存编辑器或发布制造包。"]}
    if connectivity_snapshot is not None:
        from .kicad_capture import make_snapshot_source
        from .kicad_schematic_branch import baseline
        bound = make_snapshot_source(connectivity_snapshot)
        plan["connectivity_baseline"] = {"snapshot_path": bound["reference"],
                                         "snapshot_sha256": bound["snapshot_sha256"]}
        baseline(plan)
    return write_new(initialize() / "kicad-schematic-plans" / plan["id"] / "plan.json", plan)


def _inventory(folder):
    return [{"path": path.relative_to(folder).as_posix(), "sha256": _sha256(path)}
            for path in _project_inventory(folder)]


def _target(plan):
    check_origin(plan)
    _need(isinstance(plan, dict) and plan.get("schema_version") == 1 and
          plan.get("kind") == "kicad-schematic-candidate-plan", "原理图候选计划格式无效")
    target = plan["target"]
    project = _resolved_file(target["project"], ".kicad_pro", "KiCad 工程")
    schematic = _resolved_file(target["schematic"], ".kicad_sch", "KiCad 原理图")
    _need(project.parent == schematic.parent and project.stem == schematic.stem,
          "工程和原理图须同目录同主名")
    _need(_inventory(project.parent) == target["inventory"] and
          _sha256(schematic) == target["schematic_sha256"], "原理图源工程/库 inventory 已变化")
    libraries = plan.get("symbol_libraries", [])
    _need(isinstance(libraries, list), "symbol_libraries 必须为数组")
    seen = set()
    for item in libraries:
        _need(isinstance(item, dict) and set(item) == {"nickname", "path", "sha256"} and
              isinstance(item.get("nickname"), str) and item["nickname"] not in seen,
              "symbol library binding 无效或 nickname 重复")
        seen.add(item["nickname"])
        library_path = _resolved_file(item["path"], ".kicad_sym", "KiCad symbol library")
        _need(_sha256(library_path) == item["sha256"], f"symbol library {item['nickname']} SHA256 已变化")
    return project, schematic


def _shift_symbol(source, node, x, y, rotation=None):
    at = node.one("at")
    old_x, old_y = Decimal(at.value()), Decimal(at.value(2))
    dx, dy = Decimal(x) - old_x, Decimal(y) - old_y
    edits = [(at.atom().start, at.atom().end, x), (at.atom(2).start, at.atom(2).end, y)]
    if rotation is not None:
        edits.append((at.atom(3).start, at.atom(3).end, str(rotation)))
    for prop in node.children("property"):
        position = prop.one("at")
        for index, delta in ((1, dx), (2, dy)):
            atom = position.atom(index)
            edits.append((atom.start, atom.end, _number(str(Decimal(atom.value) + delta))))
    return replace(source, edits)


def _apply(source, operation, libraries=()):
    root = parse(source)
    _need(root.kind == "kicad_sch" and not root.children("sheet"), "仅支持无子页的 KiCad 原理图")
    kind, params = operation["operation"], operation["parameters"]
    _need(kind in OPERATIONS and isinstance(params, dict), "原理图操作不支持或参数无效")
    if kind == "add_branch_wire":
        from .kicad_schematic_branch import apply_branch
        return apply_branch(source, params)
    if kind == "set_paper":
        _need(set(params) == {"before", "after"}, "set_paper 需要 before/after")
        current = page(root)
        _need(params["before"] == {"size": current["size"], "portrait": current["portrait"]},
              "set_paper before 不匹配")
        after = params["after"]
        _need(isinstance(after, dict) and set(after) == {"size", "portrait"} and
              isinstance(after["size"], str) and after["size"] in PAPERS and type(after["portrait"]) is bool,
              "set_paper 仅支持 ISO A0–A5 与显式 portrait")
        paper_node = root.one("paper")
        fragment = f'(paper {quoted(after["size"])}' + (' portrait)' if after["portrait"] else ')')
        return replace(source, [(paper_node.start, paper_node.end, fragment)])
    if kind == "add_functional_block":
        _need(set(params) == {"start", "end", "title"}, "功能框需要 start/end/title")
        start, end = _point(params["start"]), _point(params["end"])
        _need(Decimal(end[0]) - Decimal(start[0]) >= 12.7 and
              Decimal(end[1]) - Decimal(start[1]) >= 10.16, "功能框过小")
        _need(isinstance(params["title"], str) and params["title"].strip() and
              len(params["title"]) <= 200 and not any(c in params["title"] for c in "\r\n"), "功能框标题无效")
        source = _apply(source, {"operation": "add_rectangle", "parameters": {"start": params["start"], "end": params["end"]}})
        return _apply(source, {"operation": "add_text", "parameters": {
            "at": {"x_mm": _number(str(Decimal(start[0]) + Decimal("2.54"))),
                   "y_mm": _number(str(Decimal(start[1]) + Decimal("3.81")))},
            "text": params["title"], "font_mm": 1.524}})
    symbols = _symbols(root)
    if kind in {"set_symbol_property", "clone_symbol", "move_symbol", "rotate_symbol", "set_symbol_field_position"}:
        reference = params.get("reference")
        _need(isinstance(reference, str) and reference in symbols, "目标位号不在原理图中")
        node = symbols[reference]
        _need(node.one("uuid").value() == params.get("uuid"), "符号位号与 UUID 不匹配")
        _need(node.one("unit").value() == "1", "暂不支持多单元符号编辑")
        props = _properties(node)
        if kind == "set_symbol_field_position":
            _need(set(params) == {"reference", "uuid", "field", "before", "after"}, "字段排版参数无效")
            field = params["field"]
            _need(field in {"Reference", "Value"} and field in props, "仅支持 Reference/Value 字段排版")
            at = props[field].one("at")
            for name in ("before", "after"):
                position = params[name]
                _need(isinstance(position, dict) and set(position) == {"x_mm", "y_mm", "rotation_deg"},
                      "字段位置需要 x_mm/y_mm/rotation_deg")
                _point({k: position[k] for k in ("x_mm", "y_mm")})
                _need(type(position["rotation_deg"]) is int and position["rotation_deg"] in (0, 90, 180, 270),
                      "字段角度必须正交")
            keys = ("x_mm", "y_mm", "rotation_deg")
            _need(all(Decimal(str(params["before"][key])) == Decimal(at.value(i)) for i, key in enumerate(keys, 1)),
                  "字段位置 before 不匹配")
            return replace(source, [(at.atom(i).start, at.atom(i).end, _number(params["after"][key]))
                                    for i, key in enumerate(keys, 1)])
        if kind == "set_symbol_property":
            _need(set(params) == {"reference", "uuid", "field", "before", "after"}, "属性参数字段无效")
            field = params["field"]
            _need(field in PROPERTIES and field in props, "未开放或不存在的符号属性")
            atom = props[field].atom(2)
            _need(atom.value == params["before"], "属性 before 与顺序基线不同")
            _need(isinstance(params["after"], str) and len(params["after"]) <= 2000, "属性 after 无效")
            edits = [(atom.start, atom.end, quoted(params["after"]))]
            # KiCad 6 stores annotation/value/footprint in symbol_instances too.
            instance_field = {"Value": "value", "Footprint": "footprint"}.get(field)
            if instance_field:
                for instances in root.children("symbol_instances"):
                    for path in instances.children("path"):
                        if path.value() == "/" + node.one("uuid").value():
                            entry = path.one(instance_field).atom()
                            _need(entry.value == params["before"], "旧格式 symbol_instances 属性不一致")
                            edits.append((entry.start, entry.end, quoted(params["after"])))
            return replace(source, edits)
        if kind == "move_symbol":
            _need(set(params) == {"reference", "uuid", "before", "after"}, "移动参数字段无效")
            before, after = _point(params["before"]), _point(params["after"])
            at = node.one("at")
            _need(tuple(Decimal(v) for v in before) == (Decimal(at.value()), Decimal(at.value(2))),
                  "移动 before 与顺序基线不同")
            return _shift_symbol(source, node, *after)
        if kind == "rotate_symbol":
            _need(set(params) == {"reference", "uuid", "before", "after"}, "旋转参数字段无效")
            _need(type(params["after"]) is int and params["after"] in (0, 90, 180, 270), "旋转角度无效")
            atom = node.one("at").atom(3)
            _need(Decimal(atom.value) == Decimal(str(params["before"])), "旋转 before 不匹配")
            return replace(source, [(atom.start, atom.end, str(params["after"]))])
        _need(set(params) == {"reference", "uuid", "new_reference", "at", "value"}, "克隆参数字段无效")
        new_ref = params["new_reference"]
        _need(isinstance(new_ref, str) and re.fullmatch(r"[A-Za-z]+[1-9][0-9]*", new_ref) and
              new_ref not in symbols and not reference.startswith("#"), "新位号无效/重复或不允许克隆电源符号")
        _need(not node.children("mirror") and not node.children("instances"),
              "克隆暂不支持镜像或新版 instances 符号；使用已验收的 KiCad 6 单页模板")
        _need(isinstance(params["value"], str) and len(params["value"]) <= 2000, "克隆 value 无效")
        lib = next((item for item in root.one("lib_symbols").children("symbol")
                    if item.value() == node.one("lib_id").value()), None)
        _need(lib is not None and not lib.children("extends"), "克隆须绑定完整内嵌库定义")
        _need(not any(re.search(r"_[2-9][0-9]*_[0-9]+$", child.value()) for child in lib.children("symbol")),
              "克隆不支持多单元库符号")
        fragment = source[node.start:node.end]
        fragment_root = parse(fragment)
        edits = []
        new_uuid = str(uuid4())
        for item in fragment_root.items:
            if isinstance(item, Node) and item.kind == "uuid":
                atom = item.atom()
                edits.append((atom.start, atom.end, new_uuid))
            if isinstance(item, Node) and item.kind == "pin":
                atom = item.one("uuid").atom()
                edits.append((atom.start, atom.end, str(uuid4())))
        for key, value in (("Reference", new_ref), ("Value", params["value"])):
            atom = _properties(fragment_root)[key].atom(2)
            edits.append((atom.start, atom.end, quoted(value)))
        fragment = replace(fragment, edits)
        fragment = _shift_symbol(fragment, parse(fragment), *_point(params["at"]))
        source = replace(source, [(root.end - 1, root.end - 1, "\n  " + fragment + "\n")])
        root = parse(source)
        instances = root.one("symbol_instances")
        footprint = props["Footprint"].value(2) if "Footprint" in props else ""
        entry = (f'\n    (path "/{new_uuid}" (reference {quoted(new_ref)}) (unit 1) '
                 f'(value {quoted(params["value"])}) (footprint {quoted(footprint)}))\n  ')
        return replace(source, [(instances.end - 1, instances.end - 1, entry)])

    if kind == "add_library_symbol":
        _need(set(params) == {"library_nickname", "symbol_name", "reference", "value", "footprint",
                             "datasheet", "at", "rotation_deg", "in_bom", "on_board"}, "新增库符号参数字段无效")
        nickname, symbol_name, reference = (params["library_nickname"], params["symbol_name"],
                                            params["reference"])
        _need(isinstance(nickname, str) and isinstance(symbol_name, str) and bool(symbol_name) and
              isinstance(reference, str) and re.fullmatch(r"[A-Za-z]+[1-9][0-9]*", reference),
              "新增库符号的库别名/符号名/位号无效")
        _need(reference not in symbols, f"新增库符号位号 {reference} 已存在")
        for field in ("value", "footprint", "datasheet"):
            _need(isinstance(params[field], str) and len(params[field]) <= 2000,
                  f"新增库符号 {field} 无效")
        _need(type(params["in_bom"]) is bool and type(params["on_board"]) is bool,
              "新增库符号须显式指定 in_bom/on_board")
        x, y = _point(params["at"])
        _need(type(params["rotation_deg"]) is int and params["rotation_deg"] in (0, 90, 180, 270),
              "新增库符号旋转角度无效")
        bound = [item for item in libraries if item.get("nickname") == nickname]
        _need(len(bound) == 1, f"symbol library {nickname} 未绑定到当前计划")
        lib_path = _resolved_file(bound[0]["path"], ".kicad_sym", "KiCad symbol library")
        _need(_sha256(lib_path) == bound[0]["sha256"], f"symbol library {nickname} SHA256 已变化")
        lib_source = lib_path.read_bytes().decode("utf-8")
        lib_root = parse(lib_source)
        _need(lib_root.kind == "kicad_symbol_lib", "KiCad symbol library 根节点无效")
        matches = [item for item in lib_root.children("symbol") if item.value() == symbol_name]
        _need(len(matches) == 1, f"symbol library 中 {symbol_name} 缺失或重复")
        lib_symbol = matches[0]
        _need(not lib_symbol.children("extends"), "暂不支持从其它 symbol extends 的库符号")
        ref_property = _properties(lib_symbol).get("Reference")
        _need(ref_property is not None and reference.startswith(ref_property.value(2), 0),
              "新增符号位号前缀必须匹配库 Reference 属性")
        prefix = ref_property.value(2)
        _need(re.fullmatch(re.escape(prefix) + r"[1-9][0-9]*", reference), "位号序号必须为正整数")
        unit_ids, pin_numbers = set(), []
        for child in lib_symbol.children("symbol"):
            match = re.search(r"_(\d+)_\d+$", child.value())
            if match and int(match.group(1)) > 0:
                unit_ids.add(int(match.group(1)))
            for item in _walk(child):
                if item.kind == "pin":
                    pin_numbers.append(item.one("number").value())
        _need(unit_ids <= {1}, "暂不支持多单元库符号")
        _need(pin_numbers and len(pin_numbers) == len(set(pin_numbers)),
              "新增单单元库符号必须具有唯一引脚编号")
        lib_id = f"{nickname}:{symbol_name}"
        _need(not any(item.value() == lib_id for item in root.one("lib_symbols").children("symbol")),
              "KiCad schematic 的 lib_symbols 已包含该库符号身份")
        definition = lib_source[lib_symbol.start:lib_symbol.end]
        cached_definition = parse(definition)
        name_atom = cached_definition.atom(1)
        definition = replace(definition, [(name_atom.start, name_atom.end, quoted(lib_id))])
        lib_symbols = root.one("lib_symbols")
        source = replace(source, [(lib_symbols.end - 1, lib_symbols.end - 1,
                                   "\n    " + definition + "\n  ")])
        root = parse(source)
        symbol_uuid = str(uuid4())
        ref_x, ref_y = _number(str(Decimal(x) + Decimal("2.54"))), \
            _number(str(Decimal(y) - Decimal("2.54")))
        value_x, value_y = _number(str(Decimal(x) + Decimal("2.54"))), \
            _number(str(Decimal(y) + Decimal("2.54")))
        instance_symbol = (
            f'(symbol (lib_id {quoted(lib_id)}) (at {x} {y} {params["rotation_deg"]}) (unit 1) '
            f'(in_bom {"yes" if params["in_bom"] else "no"}) '
            f'(on_board {"yes" if params["on_board"] else "no"}) (uuid {symbol_uuid}) '
            f'(property "Reference" {quoted(reference)} (id 0) (at {ref_x} {ref_y} 0) '
            '(effects (font (size 1.27 1.27)))) '
            f'(property "Value" {quoted(params["value"])} (id 1) (at {value_x} {value_y} 0) '
            '(effects (font (size 1.27 1.27)))) '
            f'(property "Footprint" {quoted(params["footprint"])} (id 2) (at {x} {y} 0) '
            '(effects (font (size 1.27 1.27)) hide)) '
            f'(property "Datasheet" {quoted(params["datasheet"])} (id 3) (at {x} {y} 0) '
            '(effects (font (size 1.27 1.27)) hide)) '
            + "".join(f'(pin {quoted(number)} (uuid {uuid4()})) ' for number in pin_numbers)
            + ")"
        )
        source = replace(source, [(root.end - 1, root.end - 1, "\n  " + instance_symbol + "\n")])
        root = parse(source)
        symbol_instances = root.one("symbol_instances")
        instance = (f'\n    (path "/{symbol_uuid}" (reference {quoted(reference)}) (unit 1) '
                    f'(value {quoted(params["value"])}) (footprint {quoted(params["footprint"])}))\n  ')
        return replace(source, [(symbol_instances.end - 1, symbol_instances.end - 1, instance)])

    object_id = str(uuid4())
    if kind == "add_wire":
        _need(set(params) == {"start", "end"}, "wire 参数字段无效")
        start, end = _point(params["start"]), _point(params["end"])
        _need(start != end and (start[0] == end[0] or start[1] == end[1]), "仅支持非零正交导线")
        fragment = f'(wire (pts (xy {start[0]} {start[1]}) (xy {end[0]} {end[1]})) (stroke (width 0) (type default)) (uuid {object_id}))'
    elif kind == "add_junction":
        _need(set(params) == {"at"}, "junction 参数字段无效")
        x, y = _point(params["at"])
        fragment = f'(junction (at {x} {y}) (diameter 0) (color 0 0 0 0) (uuid {object_id}))'
    elif kind in {"add_label", "add_global_label", "add_text"}:
        _need({"at", "text"} <= set(params) <= {"at", "text", "rotation_deg", "font_mm"}, "label/text 参数字段无效")
        _need(isinstance(params["text"], str) and params["text"].strip() and len(params["text"]) <= 1000,
              "label/text 内容无效")
        x, y = _point(params["at"])
        rotation = params.get("rotation_deg", 0)
        _need(type(rotation) is int and rotation in (0, 90, 180, 270), "label/text 角度必须正交")
        font = _number(params.get("font_mm", 1.27))
        _need(Decimal("0.5") <= Decimal(font) <= Decimal("5"), "label/text 字高应在 0.5–5 mm")
        if kind == "add_global_label":
            fragment = (f'(global_label {quoted(params["text"])} (shape input) (at {x} {y} {rotation}) '
                        f'(effects (font (size {font} {font})) (justify left bottom)) (uuid {object_id}))')
        else:
            token = "label" if kind == "add_label" else "text"
            fragment = f'({token} {quoted(params["text"])} (at {x} {y} {rotation}) (effects (font (size {font} {font})) (justify left bottom)) (uuid {object_id}))'
    else:
        _need(set(params) == {"start", "end"}, "rectangle 参数字段无效")
        start, end = _point(params["start"]), _point(params["end"])
        _need(Decimal(start[0]) < Decimal(end[0]) and Decimal(start[1]) < Decimal(end[1]), "rectangle 边界无效")
        fragment = f'(rectangle (start {start[0]} {start[1]}) (end {end[0]} {end[1]}) (stroke (width 0.254) (type default)) (fill (type none)) (uuid {object_id}))'
    return replace(source, [(root.end - 1, root.end - 1, "\n  " + fragment + "\n")])


def review_plan(plan_path):
    path = external(Path(plan_path).resolve(strict=True))
    plan = read_json(path)
    project, schematic = _target(plan)
    _need(isinstance(plan.get("request"), str) and plan["request"].strip(), "缺少原理图 request")
    operations = plan.get("operations")
    _need(isinstance(operations, list) and 0 < len(operations) <= 200, "原理图计划须含 1–200 项操作")
    libraries = plan.get("symbol_libraries", [])
    _need(isinstance(libraries, list), "symbol_libraries 必须为数组")
    library_ids = set()
    for library in libraries:
        _need(isinstance(library, dict) and set(library) == {"nickname", "path", "sha256"} and
              isinstance(library["nickname"], str) and library["nickname"] not in library_ids,
              "symbol library binding 格式无效或 nickname 重复")
        library_ids.add(library["nickname"])
        lib_path = _resolved_file(library["path"], ".kicad_sym", "KiCad symbol library")
        _need(_sha256(lib_path) == library["sha256"], f"symbol library {library['nickname']} SHA256 已变化")
    source = schematic.read_bytes().decode("utf-8")
    ids = set()
    for operation in operations:
        _need(isinstance(operation, dict) and set(operation) == {"id", "operation", "parameters", "rationale"},
              "原理图 operation 字段无效")
        op_id = operation["id"]
        _need(isinstance(op_id, str) and op_id.strip() and op_id not in ids, "operation ID 无效/重复")
        ids.add(op_id)
        _need(isinstance(operation["rationale"], str) and operation["rationale"].strip(), "operation 缺少 rationale")
        source = _apply(source, operation, libraries)
    expected = plan.get("expected_pin_net_changes")
    _need(isinstance(expected, dict), "expected_pin_net_changes 必须是对象")
    for pin, change in expected.items():
        _need(isinstance(pin, str) and "." in pin and isinstance(change, dict) and set(change) == {"before", "after"},
              "引脚连接变化须使用 Reference.pin: {before,after}")
        _need(all(value is None or isinstance(value, str) and value for value in change.values()), "引脚网络名无效")
    intent = plan.get("edit_intent", "circuit_edit")
    _need(intent in {"layout_only", "circuit_edit"}, "edit_intent 无效")
    if intent == "layout_only":
        _need(not expected and all(op["operation"] in LAYOUT_OPERATIONS for op in operations),
              "layout_only 禁止器件/属性/网络变化，只允许版式操作")
    if any(operation["operation"] == "add_branch_wire" for operation in operations):
        from .kicad_schematic_branch import review_branches
        review_branches(plan, schematic.read_bytes().decode("utf-8"))
    for operation in operations:
        if operation["operation"] == "add_library_symbol":
            params = operation["parameters"]
            ref = params.get("reference")
            lib_match = [item for item in libraries if item["nickname"] == params.get("library_nickname")]
            _need(bool(ref) and len(lib_match) == 1, "新增符号缺少有效位号或库绑定")
            lib_root = parse(Path(lib_match[0]["path"]).read_bytes().decode("utf-8"))
            definition = next(item for item in lib_root.children("symbol")
                              if item.value() == params["symbol_name"])
            pins = {item.one("number").value() for sub in definition.children("symbol") for item in _walk(sub)
                    if item.kind == "pin"}
            declared = {key.split(".", 1)[1] for key in expected if key.startswith(ref + ".")}
            _need(declared == pins, f"新增符号 {ref} 的每个引脚都必须声明 before/after net")
            _need(all(expected[ref + "." + pin]["before"] is None for pin in pins),
                  f"新增符号 {ref} 的所有 before 网络都必须是 null")
    readability = analyze(source, plan.get("readability"))
    return {"valid": True, "kind": "kicad-schematic-candidate-review", "plan_path": str(path),
            "decision_context": plan.get("decision_context"),
            "plan_sha256": _hash(json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                           allow_nan=False).encode("utf-8")),
            "operations": operations, "expected_pin_net_changes": expected,
            "readability": readability,
            "writes_original": False, "writes_editor": False,
            "limitations": plan["limitations"]}


def _cli(tool, args, folder):
    try:
        result = subprocess.run([str(tool), *map(str, args)], cwd=folder, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=180, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("KiCad 原理图候选验证超时") from exc
    if result.returncode != 0:
        raise ValueError(f"KiCad 原理图候选验证失败 ({result.returncode}): {(result.stderr or result.stdout)[-1500:]}")


def _reports(tool, schematic, output):
    output.mkdir(parents=True, exist_ok=False)
    _cli(tool, ["sch", "export", "netlist", "--format", "kicadxml", "--output", output / "netlist.xml", schematic], schematic.parent)
    _cli(tool, ["sch", "erc", "--format", "json", "--severity-all", "--output", output / "erc.json", schematic], schematic.parent)
    _cli(tool, ["sch", "export", "svg", "--output", output / "svg", schematic], schematic.parent)


def _netlist(path):
    root = ET.parse(path).getroot()
    _need(root.tag == "export", "KiCad 候选网表根无效")
    components = {item.attrib["ref"]: {key: item.findtext(key, "") for key in ("value", "footprint", "datasheet")}
                  for item in root.findall("./components/comp")}
    pins = {}
    for net in root.findall("./nets/net"):
        for node in net.findall("node"):
            key = node.attrib["ref"] + "." + node.attrib["pin"]
            _need(key not in pins, "KiCad 候选网表存在重复引脚")
            pins[key] = net.attrib["name"]
    return components, pins


def _erc(path):
    value = read_json(path)
    records = Counter()
    for sheet in value.get("sheets", []):
        for item in sheet.get("violations", []):
            identity = {key: item.get(key) for key in ("type", "severity", "description", "items")}
            records[json.dumps(identity, ensure_ascii=False, sort_keys=True)] += 1
    return records


def _compare(before_dir, after_dir, plan):
    before, before_pins = _netlist(before_dir / "netlist.xml")
    after, after_pins = _netlist(after_dir / "netlist.xml")
    expected_components = deepcopy(before)
    key_map = {"Value": "value", "Footprint": "footprint", "Datasheet": "datasheet"}
    for operation in plan["operations"]:
        params = operation["parameters"]
        if operation["operation"] == "add_library_symbol":
            expected_components[params["reference"]] = {
                "value": params["value"], "footprint": params["footprint"],
                "datasheet": params["datasheet"],
            }
        elif operation["operation"] == "clone_symbol":
            expected_components[params["new_reference"]] = {**expected_components[params["reference"]], "value": params["value"]}
        elif operation["operation"] == "set_symbol_property" and params["field"] in key_map:
            expected_components[params["reference"]][key_map[params["field"]]] = params["after"]
    expected_pins = dict(before_pins)
    for pin, change in plan["expected_pin_net_changes"].items():
        _need(before_pins.get(pin) == change["before"], f"引脚 {pin} 的 before 网络与 CLI 基线不同")
        if change["after"] is None:
            expected_pins.pop(pin, None)
        else:
            expected_pins[pin] = change["after"]
    pin_diff = {pin: {"expected": expected_pins.get(pin), "observed": after_pins.get(pin)}
                for pin in sorted(expected_pins.keys() | after_pins.keys())
                if expected_pins.get(pin) != after_pins.get(pin)}
    before_erc, after_erc = _erc(before_dir / "erc.json"), _erc(after_dir / "erc.json")
    return {"components_match_declared_changes": expected_components == after,
            "pin_nets_match_declared_changes": not pin_diff, "pin_net_mismatches": pin_diff,
            "before_components": len(before), "after_components": len(after),
            "before_connected_pins": len(before_pins), "after_connected_pins": len(after_pins),
            "erc_added": [{"violation": json.loads(key), "count": count} for key, count in (after_erc - before_erc).items()],
            "erc_removed": [{"violation": json.loads(key), "count": count} for key, count in (before_erc - after_erc).items()],
            "visual_review": "pending", "pcb_synchronization": "not-performed"}


def prepare_candidate(plan_path, kicad_cli):
    review = review_plan(plan_path)
    plan = read_json(Path(review["plan_path"]))
    project, schematic = _target(plan)
    tool = Path(kicad_cli).resolve(strict=True)
    _need(tool.is_file(), "kicad-cli 不是文件")
    output = external(initialize() / "kicad-schematic-candidates" / new_id("kicad-sch-candidate"))
    output.mkdir(parents=True, exist_ok=False)
    work = output / "project"
    work.mkdir()
    _copy_inputs(project.parent, work, {"project": project, "schematic": schematic})
    candidate = work / schematic.name
    plan_copy = write_new(output / "plan.json", plan)
    library_copies = []
    for library in plan.get("symbol_libraries", []):
        source_library = Path(library["path"]).resolve(strict=True)
        content = source_library.read_bytes()
        if hashlib.sha256(content).hexdigest() != library["sha256"]:
            raise ValueError(f"symbol library {library['nickname']} 在 candidate 制备前已变化")
        archive = output / "libraries" / f"{library['nickname']}.kicad_sym"
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_bytes(content)
        library_copies.append({"file": archive.relative_to(output).as_posix(), "sha256": _sha256(archive)})
    report = {"schema_version": 1, "kind": "kicad-schematic-candidate", "backend": "kicad",
              "created_at": now(), "plan_sha256": review["plan_sha256"], "plan_copy": str(plan_copy),
              "candidate_schematic": str(candidate), "source_target": plan["target"],
              "decision_context": plan.get("decision_context"),
              "symbol_library_copies": library_copies,
              "writes_original": False, "writes_editor": False, "limitations": plan["limitations"]}
    try:
        _reports(tool, candidate, output / "before")
        source = candidate.read_bytes().decode("utf-8")
        before_readability = analyze(source, plan.get("readability"), baseline=True)
        write_new(output / "before/readability.json", before_readability)
        for operation in plan["operations"]:
            source = _apply(source, operation, plan.get("symbol_libraries", []))
        candidate.write_bytes(source.encode("utf-8"))
        _reports(tool, candidate, output / "after")
        after_readability = analyze(source, plan.get("readability"))
        delta = compare_reports(before_readability, after_readability)
        after_readability["baseline_delta"] = delta
        after_readability["policy_passed"] = delta["policy_passed"]
        write_new(output / "after/readability.json", after_readability)
        report["readability"] = {"before": summary(before_readability), "after": summary(after_readability),
                                 "before_report": "before/readability.json", "after_report": "after/readability.json"}
        _target(plan)  # refuse success if source inputs/libraries changed during CLI work
        if any(item["operation"] == "add_branch_wire" for item in plan["operations"]):
            from .kicad_schematic_branch import baseline, readback
            _need(_netlist(output / "before/netlist.xml")[1] == baseline(plan),
                  "支路候选的实际 CLI 基线与绑定网表不一致")
            report["branch_readback"] = readback(plan, schematic.read_bytes().decode("utf-8"), source)
        _need(review_plan(plan_path)["plan_sha256"] == review["plan_sha256"], "原理图计划在 candidate 期间变化")
        comparison = _compare(output / "before", output / "after", plan)
        report["comparison"] = comparison
        checks_passed = (comparison["components_match_declared_changes"] and
                         comparison["pin_nets_match_declared_changes"] and not comparison["erc_added"])
        if plan.get("edit_intent") == "layout_only":
            checks_passed = checks_passed and not comparison["erc_removed"]
        report["readability_policy_passed"] = after_readability["policy_passed"]
        report["status"] = ("electrical_checks_passed_visual_review_pending"
                            if checks_passed and after_readability["policy_passed"] else "needs_review")
        report["candidate_sha256"] = _sha256(candidate)
    except Exception as exc:
        report["status"] = "failed"
        report["failure"] = f"{type(exc).__name__}: {exc}"
    report["artifacts"] = [{"file": path.relative_to(output).as_posix(), "sha256": _sha256(path)}
                           for path in sorted(output.rglob("*")) if path.is_file()]
    manifest_path = write_new(output / "manifest.json", report)
    return {**report, "manifest_path": str(manifest_path), "manifest_sha256": _sha256(manifest_path)}
