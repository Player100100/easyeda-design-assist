"""Fixed board-outline and copper-zone edits on isolated KiCad project copies."""
from __future__ import annotations

from decimal import Decimal
import hashlib
import json
from pathlib import Path
import subprocess
from uuid import UUID

from .kicad_capture import make_snapshot_source
from .kicad_exports import _copy_inputs, _sha256
from .kicad_plan_origin import check_origin
from .kicad_footprint_candidates import _project_paths, _inventory, _need, _run_cli, _violation_map, _delta
from .kicad_sexpr import Atom, Node, parse, quoted, replace
from .storage import external, initialize, new_id, now, read_json, write_new

OPERATIONS = {"add_board_outline", "add_copper_zone", "replace_zone_outline", "remove_copper_zone", "refill_zones"}
FILL_NODES = {"filled_polygon", "fill_segments"}


def _hash(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _id(node):
    nodes = node.children("uuid") + node.children("tstamp")
    _need(len(nodes) == 1, f"KiCad {node.kind} 缺少唯一 UUID/tstamp")
    return nodes[0].value()


def _uuid(value):
    _need(isinstance(value, str), "KiCad 对象 UUID 必须是字符串")
    try:
        _need(str(UUID(value)) == value, "KiCad 对象 UUID 必须为标准小写格式")
    except ValueError as exc:
        raise ValueError("KiCad 对象 UUID 无效") from exc


def _mm(nm):
    return format(Decimal(nm) / 1_000_000, "f")


def _nm(value):
    result = Decimal(value) * 1_000_000
    _need(result.is_finite() and result == int(result), "KiCad 坐标不能精确表达为整数纳米")
    return int(result)


def _polygon(points):
    _need(isinstance(points, list) and 3 <= len(points) <= 128, "边界必须含 3–128 个顶点")
    _need(all(isinstance(point, dict) and set(point) == {"x_nm", "y_nm"} and
              all(type(point[key]) is int and abs(point[key]) <= 2_000_000_000 for key in point) for point in points),
          "边界坐标必须为有限范围的整数纳米")
    vertices = [(point["x_nm"], point["y_nm"]) for point in points]
    _need(len(set(vertices)) == len(vertices), "边界不得重复顶点或重复闭合终点")
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(vertices, vertices[1:] + vertices[:1]))
    _need(area != 0, "边界面积必须非零")

    def cross(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def on(a, b, p):
        return cross(a, b, p) == 0 and min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) and \
            min(a[1], b[1]) <= p[1] <= max(a[1], b[1])

    edges = list(zip(vertices, vertices[1:] + vertices[:1]))
    for index, (a, b) in enumerate(edges):
        c = vertices[(index + 2) % len(vertices)]
        _need(cross(a, b, c) != 0, "边界不接受共线连续边")
        for other in range(index + 1, len(edges)):
            if other == index + 1 or (index == 0 and other == len(edges) - 1):
                continue
            c, d = edges[other]
            intersects = (cross(a, b, c) * cross(a, b, d) < 0 and cross(c, d, a) * cross(c, d, b) < 0)
            _need(not (intersects or on(a, b, c) or on(a, b, d) or on(c, d, a) or on(c, d, b)),
                  "边界自交或非相邻边接触")


def _outline(node):
    polygons = node.children("polygon")
    _need(len(polygons) == 1, "仅支持一个外边界、无孔洞的铜区")
    return [{"x_nm": _nm(point.value()), "y_nm": _nm(point.value(2))}
            for point in polygons[0].one("pts").children("xy")]


def _locked(node):
    return any(isinstance(item, Atom) and item.value == "locked" for item in node.items) or \
        any(item.value() in {"yes", "true"} for item in node.children("locked"))


def _walk(node):
    yield node
    for child in node.items:
        if isinstance(child, Node):
            yield from _walk(child)


def _zones(root):
    result = {}
    for zone in root.children("zone"):
        identifier = _id(zone)
        _need(identifier not in result, "PCB 存在重复铜区 UUID")
        result[identifier] = zone
    return result


def _net_name(zone):
    names = zone.children("net_name")
    if names:
        return zone.one("net_name").value()
    if not zone.children("net") and zone.children("keepout"):
        return ""
    return zone.one("net").value()


def _net_bindings(root):
    legacy = root.children("net")
    if legacy:
        return {node.value(2): node.value() for node in legacy}
    return {node.value(): None for parent in _walk(root) for node in parent.children("net")
            if len(node.items) == 2}


def _edge_nodes(root):
    return [node for node in _walk(root) if any(layer.value() == "Edge.Cuts" for layer in node.children("layer"))]


def inspect_board(board_path):
    path = Path(board_path).expanduser().resolve(strict=True)
    _need(path.is_file() and path.suffix.casefold() == ".kicad_pcb", "board 必须是 .kicad_pcb 文件")
    source = path.read_bytes().decode("utf-8")
    root = parse(source)
    _need(root.kind == "kicad_pcb", "需要 KiCad PCB 根节点")
    records = []
    for identifier, node in _zones(root).items():
        record = {"kiid": identifier, "sha256": _hash(source[node.start:node.end]), "locked": _locked(node),
                  "keepout": bool(node.children("keepout")),
                  "net": _net_name(node),
                  "layers": ([node.one("layer").value()] if node.children("layer") else
                             [item.value for item in node.one("layers").items[1:]]),
                  "filled_polygons": len(node.children("filled_polygon"))}
        try:
            record["outline_nm"] = _outline(node)
        except ValueError as exc:
            record["outline_limitation"] = str(exc)
        records.append(record)
    return {"board_path": str(path), "board_sha256": _sha256(path), "edge_cut_records": len(_edge_nodes(root)),
            "zones": records, "limitations": ["磁盘 PCB context，不包含 editor 未保存修改。"]}


def new_plan(snapshot_path, project, schematic, board, *, request):
    project, schematic, board = _project_paths(project, schematic, board)
    source = make_snapshot_source(snapshot_path)
    _need(source["capture_state"] == "disk_files", "板框/铜区候选需要 disk_files 快照")
    _need(isinstance(request, str) and request.strip(), "KiCad board plan 需要 request")
    snapshot = read_json(Path(source["reference"]))
    for role, path in (("project", project), ("schematic", schematic), ("board", board)):
        _need(snapshot.get("inputs", {}).get(role, {}).get("sha256") == _sha256(path), f"{role} 与磁盘快照不符")
    plan = {"schema_version": 1, "kind": "kicad-board-edit-plan", "id": new_id("kicad-board-plan"),
            "created_at": now(), "request": request.strip(),
            "target": {"snapshot_path": source["reference"], "snapshot_sha256": source["snapshot_sha256"],
                       "project_inventory": _inventory(project.parent),
                       **{role: str(path) for role, path in (("project", project), ("schematic", schematic), ("board", board))},
                       **{role + "_sha256": _sha256(path) for role, path in
                          (("project", project), ("schematic", schematic), ("board", board))}},
            "operations": [], "limitations": [
                "固定板框和铜区操作只处理隔离副本，不修改源工程或 editor。",
                "新增板框要求原板和封装均无 Edge.Cuts；单一闭合简单多边形，不处理圆弧/内孔/开槽。",
                "铜区轮廓替换和删除绑定完整原 zone SHA256/UUID，锁定/keepout 对象拒绝。",
                "编辑后必须明确重填全板剩余铜区；其填充几何均可能变化，并运行前后 DRC。",
                "只更新声明的板框/铜区及填充记录；封装/焊盘/走线/其它图元保持原始记录并经 KiCad 回读。",
                "DRC、铜区填充和 pad/net 一致不能代替回流、载流、热、机械和制造审核。",
            ]}
    return write_new(initialize() / "kicad-board-plans" / plan["id"] / "plan.json", plan)


def _target(plan):
    check_origin(plan)
    _need(isinstance(plan, dict) and plan.get("schema_version") == 1 and plan.get("kind") == "kicad-board-edit-plan",
          "KiCad board edit plan 格式无效")
    _need(set(plan) - {"decision_context"} == {"schema_version", "kind", "id", "created_at", "request", "target", "operations", "limitations"},
          "KiCad board plan 字段无效")
    target = plan["target"]
    project, schematic, board = _project_paths(target["project"], target["schematic"], target["board"])
    _need(_inventory(project.parent) == target["project_inventory"], "KiCad board 源工程 inventory 已变化")
    snapshot_source = make_snapshot_source(target["snapshot_path"])
    _need(snapshot_source["capture_state"] == "disk_files" and snapshot_source["snapshot_sha256"] == target["snapshot_sha256"],
          "KiCad board plan snapshot 已变化")
    snapshot = read_json(Path(snapshot_source["reference"]))
    for role, path in (("project", project), ("schematic", schematic), ("board", board)):
        _need(_sha256(path) == target[role + "_sha256"] == snapshot["inputs"][role]["sha256"],
              f"KiCad board plan {role} 与 snapshot 基线不符")
    return project, schematic, board


def _apply(source, operation):
    root = parse(source)
    _need(root.kind == "kicad_pcb", "KiCad board operation 需要 kicad_pcb 根节点")
    kind, params = operation["operation"], operation["parameters"]
    _need(kind in OPERATIONS, f"KiCad board operation 未实现：{kind}")
    zones = _zones(root)
    if kind == "refill_zones":
        _need(params == {"scope": "all-zones"} and zones, "refill_zones 必须声明全板且存在剩余铜区")
        return source
    if kind == "add_board_outline":
        _need(set(params) == {"outline_nm", "edge_ids", "width_nm"}, "新增板框参数无效")
        _need(not _edge_nodes(root), "原板或封装已有 Edge.Cuts，拒绝叠加/替换板框")
        _polygon(params["outline_nm"])
        _need(type(params["width_nm"]) is int and 1 <= params["width_nm"] <= 1_000_000, "板框线宽无效")
        identifiers = params["edge_ids"]
        _need(isinstance(identifiers, list) and len(identifiers) == len(params["outline_nm"]), "每条板框边必须绑定 UUID")
        for identifier in identifiers:
            _uuid(identifier)
        existing_ids = {_id(node) for node in _walk(root) if node.children("uuid") or node.children("tstamp")}
        _need(len(set(identifiers)) == len(identifiers) and not set(identifiers) & existing_ids, "新增板框 UUID 已被占用或重复")
        vertices = params["outline_nm"]
        records = [f'(gr_line (start {_mm(a["x_nm"])} {_mm(a["y_nm"])}) '
                   f'(end {_mm(b["x_nm"])} {_mm(b["y_nm"])}) (stroke (width {_mm(params["width_nm"])})(type default)) '
                   f'(layer "Edge.Cuts") (uuid {quoted(identifier)}))'
                   for identifier, a, b in zip(identifiers, vertices, vertices[1:] + vertices[:1])]
        return replace(source, [(root.end - 1, root.end - 1, "\n" + "\n".join(records) + "\n")])
    if kind == "add_copper_zone":
        _need(set(params) == {"kiid", "name", "net", "layers", "outline_nm", "clearance_nm", "min_thickness_nm",
                              "thermal_gap_nm", "thermal_bridge_width_nm"}, "新增铜区参数字段无效")
        _uuid(params["kiid"])
        existing_ids = {_id(node) for node in _walk(root) if node.children("uuid") or node.children("tstamp")}
        _need(params["kiid"] not in existing_ids, "新增铜区 UUID 已存在")
        _need(isinstance(params["name"], str) and 0 < len(params["name"]) <= 200, "新增铜区名称无效")
        nets = _net_bindings(root)
        _need(isinstance(params["net"], str) and params["net"] and params["net"] in nets, "新增铜区网络不在 PCB 中")
        copper_layers = {node.value(1) for node in root.one("layers").items[1:]
                         if isinstance(node, Node) and len(node.items) > 1 and node.value(1).endswith(".Cu")}
        layers = params["layers"]
        _need(isinstance(layers, list) and layers and all(isinstance(layer, str) for layer in layers) and
              len(set(layers)) == len(layers) and set(layers) <= copper_layers, "铜区图层必须为 PCB 启用铜层")
        for key in ("clearance_nm", "min_thickness_nm", "thermal_gap_nm", "thermal_bridge_width_nm"):
            _need(type(params[key]) is int and 1 <= params[key] <= 100_000_000, f"铜区 {key} 无效")
        _polygon(params["outline_nm"])
        _need(_edge_nodes(root), "新增铜区要求存在板框，先完成闭合板框计划")
        points = " ".join(f'(xy {_mm(point["x_nm"])} {_mm(point["y_nm"])})' for point in params["outline_nm"])
        code = nets[params["net"]]
        record = (f'(zone (net {code}) (net_name {quoted(params["net"])}) ' if code is not None else
                  f'(zone (net {quoted(params["net"])}) ')
        record += (f'(layer {quoted(layers[0])}) ' if len(layers) == 1 else
                   "(layers " + " ".join(quoted(layer) for layer in layers) + ") ")
        id_field = "tstamp" if int(root.one("version").value()) < 20240101 else "uuid"
        record += f'({id_field} {quoted(params["kiid"])}) (name {quoted(params["name"])}) (hatch edge 0.5) '
        record += f'(connect_pads (clearance {_mm(params["clearance_nm"])})) (min_thickness {_mm(params["min_thickness_nm"])} ) '
        if code is not None:
            record += '(filled_areas_thickness no) '
        record += f'(fill yes (thermal_gap {_mm(params["thermal_gap_nm"])})(thermal_bridge_width {_mm(params["thermal_bridge_width_nm"])})) '
        record += f'(polygon (pts {points})))'
        return replace(source, [(root.end - 1, root.end - 1, "\n" + record + "\n")])
    _need(set(params) == ({"kiid", "before_sha256", "outline_nm"} if kind == "replace_zone_outline" else
                          {"kiid", "before_sha256"}), "编辑/删除铜区参数无效")
    node = zones.get(params["kiid"])
    _need(node is not None and _hash(source[node.start:node.end]) == params["before_sha256"], "铜区 UUID/完整源 SHA256 与基线不符")
    _need(not _locked(node) and not node.children("keepout"), "锁定或 keepout 铜区不允许编辑/删除")
    if kind == "remove_copper_zone":
        return replace(source, [(node.start, node.end, "")])
    _outline(node)
    _polygon(params["outline_nm"])
    points = " ".join(f'(xy {_mm(point["x_nm"])} {_mm(point["y_nm"])})' for point in params["outline_nm"])
    old_outline = node.one("polygon")
    edits = [(old_outline.start, old_outline.end, f'(polygon (pts {points}))')]
    edits += [(child.start, child.end, "") for child in node.items if isinstance(child, Node) and child.kind in FILL_NODES]
    return replace(source, edits)


def review_plan(plan_path):
    path = external(Path(plan_path).expanduser().resolve(strict=True))
    plan = read_json(path)
    _, _, board = _target(plan)
    _need(all(isinstance(plan[key], str) and plan[key].strip() for key in ("id", "request", "created_at")), "KiCad board plan 缺少 ID/request/time")
    _need(isinstance(plan["limitations"], list) and plan["limitations"] and
          all(isinstance(item, str) and item for item in plan["limitations"]), "KiCad board plan 缺少限制说明")
    operations = plan["operations"]
    _need(isinstance(operations, list) and 1 <= len(operations) <= 100, "KiCad board plan 需要 1–100 项固定操作")
    source, seen, geometry_changed = board.read_bytes().decode("utf-8"), set(), False
    for index, operation in enumerate(operations):
        _need(isinstance(operation, dict) and set(operation) == {"id", "operation", "rationale", "parameters"}, "board operation 字段无效")
        _need(isinstance(operation["id"], str) and operation["id"] and operation["id"] not in seen, "board operation ID 重复或为空")
        seen.add(operation["id"])
        _need(isinstance(operation["rationale"], str) and operation["rationale"].strip() and
              isinstance(operation["parameters"], dict), "board operation 缺少 rationale/parameters")
        if operation["operation"] == "refill_zones":
            _need(index == len(operations) - 1, "refill_zones 必须是最后一项操作")
        else:
            geometry_changed = True
        source = _apply(source, operation)
    if geometry_changed and _zones(parse(source)):
        _need(operations[-1]["operation"] == "refill_zones", "几何编辑后必须明确全板 refill_zones")
    return {"valid": True, "kind": plan["kind"], "plan_path": str(path), "plan_sha256": _hash(_canonical(plan)),
            "decision_context": plan.get("decision_context"),
            "operations": operations, "target": plan["target"], "candidate_definition_sha256": _hash(source),
            "writes_original": False, "writes_editor": False, "limitations": plan["limitations"]}


def _merge_fills(source, filled_source):
    original, filled = _zones(parse(source)), _zones(parse(filled_source))
    _need(set(original) == set(filled), "KiCad refill 改变了铜区 UUID 清单")
    edits = []
    for identifier, zone in original.items():
        edits.extend((child.start, child.end, "") for child in zone.items if isinstance(child, Node) and child.kind in FILL_NODES)
        fills = [filled_source[child.start:child.end] for child in filled[identifier].items
                 if isinstance(child, Node) and child.kind in FILL_NODES]
        edits.append((zone.end - 1, zone.end - 1, "\n" + "\n".join(fills) + "\n"))
    return replace(source, edits)


def _without_fills(source):
    root = parse(source)
    return replace(source, [(child.start, child.end, "") for zone in root.children("zone") for child in zone.items
                            if isinstance(child, Node) and child.kind in FILL_NODES])


def prepare_candidate(plan_path, kicad_cli, kicad_python):
    review = review_plan(plan_path)
    plan = read_json(Path(review["plan_path"]))
    project, schematic, board = _target(plan)
    cli, python = Path(kicad_cli).resolve(strict=True), Path(kicad_python).resolve(strict=True)
    _need(cli.is_file() and python.is_file(), "KiCad CLI/Python 路径无效")
    output = external(initialize() / "kicad-board-candidates" / new_id("kicad-board-candidate"))
    output.mkdir(parents=True, exist_ok=False)
    work, baseline, staging = (output / name for name in ("candidate_project", "baseline_project", "refill_project"))
    roles = {"project": project, "schematic": schematic, "board": board}
    for folder in (work, baseline, staging):
        folder.mkdir()
        copied = _copy_inputs(project.parent, folder, roles)
        _need(copied == plan["target"]["project_inventory"], "KiCad board 工程在复制期间变化")
    write_new(output / "plan.json", plan)
    candidate = work / board.name
    report = {"schema_version": 1, "kind": "kicad-board-edit-candidate", "backend": "kicad", "created_at": now(),
              "plan_sha256": review["plan_sha256"], "source_target": plan["target"],
              "decision_context": plan.get("decision_context"),
              "candidate_board": str(candidate), "writes_original": False, "writes_editor": False,
              "engineering_validation": "candidate-records-pad-net-and-drc-delta-only", "limitations": plan["limitations"]}
    try:
        report["implementation"] = {"worker_sha256": _sha256(Path(__file__).with_name("kicad_board_edit_worker.py")),
                                    "adapter_sha256": _sha256(Path(__file__))}
        source = board.read_bytes().decode("utf-8")
        for operation in plan["operations"]:
            source = _apply(source, operation)
        _need(_hash(source) == review["candidate_definition_sha256"], "candidate definition 与 review 不符")
        (staging / board.name).write_bytes(source.encode("utf-8"))
        if plan["operations"][-1]["operation"] == "refill_zones":
            _run_cli(cli, ["pcb", "drc", "--refill-zones", "--save-board", "--format", "json", "--severity-all",
                           "--output", output / "refill-drc.json", staging / board.name], staging)
            source = _merge_fills(source, (staging / board.name).read_bytes().decode("utf-8"))
        candidate.write_bytes(source.encode("utf-8"))
        # Only filled geometry from KiCad is merged; source records outside the plan retain their exact bytes.
        predicted = board.read_bytes().decode("utf-8")
        for operation in plan["operations"]:
            predicted = _apply(predicted, operation)
        _need(_without_fills(source) == _without_fills(predicted) or
              _canonical(_semantic(parse(_without_fills(source)))) == _canonical(_semantic(parse(_without_fills(predicted)))),
              "重填改变了声明之外的非填充记录")
        for folder, name in ((baseline, "before-drc.json"), (work, "after-drc.json")):
            _run_cli(cli, ["pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity", "--output",
                           output / name, folder / board.name], folder)
        # The CLI checks the final dialect first; pcbnew can show a hidden GUI error dialog when loading invalid boards.
        worker = Path(__file__).with_name("kicad_board_edit_worker.py")
        summary_path = output / "board-readback.json"
        try:
            completed = subprocess.run([str(python), str(worker), "--before", str(baseline / board.name), "--after",
                                        str(candidate), "--summary", str(summary_path)], cwd=work, capture_output=True,
                                       text=True, encoding="utf-8", errors="replace", timeout=45, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("KiCad board 回读超过 45 秒，候选及前后 DRC 已保留") from exc
        _need(completed.returncode == 0, "KiCad board readback 失败：" + (completed.stderr or completed.stdout)[-1800:])
        readback = read_json(summary_path)
        _need(readback.get("footprints_pads_tracks_preserved") is True, "KiCad board 身份/网络回读未通过")
        before, before_counts = _violation_map(output / "before-drc.json")
        after, after_counts = _violation_map(output / "after-drc.json")
        difference = _delta(before_counts, after_counts)
        regressed = any(difference["added"].get(group) for group in difference["added"])
        _need(review_plan(plan_path)["plan_sha256"] == review["plan_sha256"], "board plan 在 candidate 期间变化")
        report.update(status="candidate_board_edit_drc_review_required" if regressed else "candidate_board_edit_no_new_findings",
                      candidate_board_sha256=_sha256(candidate), board_edit_readback=readback,
                      drc={"before": before, "after": after, "difference": difference},
                      non_fill_records_match_plan=True, zones_refilled=plan["operations"][-1]["operation"] == "refill_zones")
    except Exception as exc:
        report.update(status="failed", failure=f"{type(exc).__name__}: {exc}")
    report["artifacts"] = [{"file": item.relative_to(output).as_posix(), "sha256": _sha256(item)}
                           for item in sorted(output.rglob("*")) if item.is_file()]
    manifest = write_new(output / "manifest.json", report)
    return {**report, "manifest_path": str(manifest), "manifest_sha256": _sha256(manifest)}


def _semantic(node):
    return [_semantic(item) if isinstance(item, Node) else item.value for item in node.items]
