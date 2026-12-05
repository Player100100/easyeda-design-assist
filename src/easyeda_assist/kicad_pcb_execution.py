"""Bounded live PCB edits through the official KiCad IPC API."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from .kicad_capture import make_snapshot_source
from .kicad_plan_origin import check_origin
from .kicad_live import _connect, _footprint_identity
from .storage import data_root, digest, external, initialize, new_id, now, read_json, write_new
from .traceability import load_decision_evidence, validate_decision_context


OPERATIONS = {"move_footprint", "rotate_footprint", "remove_footprint", "add_track", "add_via", "remove_track", "remove_via",
              "add_graphic_segment", "add_zone", "set_footprint_property", "refill_zones"}
FOOTPRINT_FIELDS = {"datasheet": "datasheet_field", "description": "description_field",
                    "value": "value_field"}


def _canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _write_execution_result(run_directory, result):
    result_path = write_new(run_directory / "result.json", result)
    receipt = {"schema_version": 1, "kind": "kicad-pcb-execution-receipt",
               "plan_sha256": result["plan_sha256"], "result_path": str(result_path),
               "result_sha256": digest(result_path), "created_at": now()}
    write_new(run_directory / "result-receipt.json", receipt)
    return result_path


def _snapshot_for_plan(snapshot_path):
    path = external(Path(snapshot_path).expanduser().resolve(strict=True))
    source = make_snapshot_source(path)
    if source["capture_state"] != "live_ipc":
        raise ValueError("KiCad PCB 写入方案必须绑定 live_ipc 快照")
    if read_json(path).get("archived_handoff"):
        raise ValueError("handoff 历史快照不能作为 live 写入基线；请重新采集当前 editor")
    return path, source


def new_plan(snapshot_path, request: str) -> Path:
    if not isinstance(request, str) or not request.strip():
        raise ValueError("KiCad PCB 方案 request 必须是非空字符串")
    path, source = _snapshot_for_plan(snapshot_path)
    snapshot = read_json(path)
    plan = {
        "schema_version": 1,
        "kind": "kicad-pcb-plan",
        "id": new_id("kicad-pcb-plan"),
        "created_at": now(),
        "request": request.strip(),
        "target": {
            "kicad_version": snapshot.get("kicad_version"),
            "identity": snapshot["identity"],
            "snapshot_path": str(path),
            "snapshot_sha256": source["snapshot_sha256"],
            "board_source_sha256": snapshot["live_document"]["board_source_sha256"],
        },
        "operations": [],
        "limitations": [
            "此计划仅覆盖当前项目内明确列出的 PCB IPC 操作。",
            "计划认可只表示允许执行这些具体操作；读取回显不代替 DRC、完整网表、ERC、工程审核或实板验证。",
        ],
    }
    folder = external(initialize() / "kicad-pcb-plans" / plan["id"])
    folder.mkdir(parents=True, exist_ok=False)
    return write_new(folder / "plan.json", plan)


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _valid_point(value):
    return (isinstance(value, dict) and set(value) == {"x_nm", "y_nm"} and
            type(value["x_nm"]) is int and type(value["y_nm"]) is int and
            abs(value["x_nm"]) <= 10**12 and abs(value["y_nm"]) <= 10**12)


def _valid_polygon(points):
    vertices = [(item["x_nm"], item["y_nm"]) for item in points]
    if vertices[0] == vertices[-1]:
        vertices.pop()
    if len(vertices) < 3 or len(set(vertices)) < 3:
        return False
    area = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(vertices, vertices[1:] + vertices[:1]))
    if area == 0:
        return False

    def orientation(a, b, c):
        value = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return (value > 0) - (value < 0)

    def intersects(a, b, c, d):
        if {a, b} & {c, d}:
            return False
        return orientation(a, b, c) * orientation(a, b, d) < 0 and \
            orientation(c, d, a) * orientation(c, d, b) < 0

    edges = list(zip(vertices, vertices[1:] + vertices[:1]))
    for first in range(len(edges)):
        for second in range(first + 1, len(edges)):
            if abs(first - second) <= 1 or (first == 0 and second == len(edges) - 1):
                continue
            if intersects(*edges[first], *edges[second]):
                return False
    return True


def _live_footprints(snapshot):
    return {item["kiid"]: item for item in snapshot["board"]["footprints"]}


def review_plan(plan_path) -> dict:
    path = external(Path(plan_path).expanduser().resolve(strict=True))
    plan = read_json(path)
    check_origin(plan)
    _need(isinstance(plan, dict) and plan.get("schema_version") == 1 and
          plan.get("kind") == "kicad-pcb-plan", "KiCad PCB plan 格式无效")
    if plan.get("decision_evidence") is not None:
        records = plan["decision_evidence"]
        if not isinstance(records, dict) or set(records) != {"project", "task"}:
            raise ValueError("KiCad PCB plan decision_evidence 格式无效")
        from .kicad_apply import _records
        _records(path.parent, [item for item in records.values() if item is not None])
        load_decision_evidence(plan.get("decision_context"), path.parent, records)
    elif plan.get("decision_context") is not None:
        validate_decision_context(plan["decision_context"])
    _need(isinstance(plan.get("id"), str) and plan["id"].strip(), "KiCad PCB plan 缺少 ID")
    _need(isinstance(plan.get("request"), str) and plan["request"].strip(), "KiCad PCB plan 缺少 request")
    target = plan.get("target")
    _need(isinstance(target, dict) and isinstance(target.get("snapshot_path"), str), "KiCad plan target 无效")
    snapshot_path, source = _snapshot_for_plan(target["snapshot_path"])
    _need(source["snapshot_sha256"] == target.get("snapshot_sha256"), "绑定的 KiCad live snapshot 已变化")
    snapshot = read_json(snapshot_path)
    _need(snapshot.get("live_document", {}).get("board_source_sha256") == target.get("board_source_sha256"),
          "绑定的 KiCad live PCB 源摘要不符")
    _need(snapshot.get("identity") == target.get("identity"), "KiCad plan 目标文档身份已变化")
    operations = plan.get("operations")
    _need(isinstance(operations, list) and bool(operations), "KiCad PCB plan 至少包含一项操作")
    seen_ids = set()
    footprints = _live_footprints(snapshot)
    predicted = {}
    predicted_angles = {}
    edited_footprints = set()
    predicted_properties = {}
    removed_footprints = set()
    for operation in operations:
        _need(isinstance(operation, dict), "KiCad plan operation 必须是对象")
        op_id, kind, params = operation.get("id"), operation.get("operation"), operation.get("parameters")
        _need(isinstance(op_id, str) and op_id.strip() and op_id not in seen_ids, "KiCad operation ID 缺失或重复")
        seen_ids.add(op_id)
        _need(kind in OPERATIONS, f"KiCad PCB operation 未实现：{kind}")
        _need(isinstance(operation.get("rationale"), str) and operation["rationale"].strip(),
              f"KiCad operation {op_id} 缺少 rationale")
        _need(isinstance(params, dict), f"KiCad operation {op_id} 的 parameters 无效")
        if kind in {"move_footprint", "rotate_footprint"}:
            _need(set(params) == {"kiid", "reference", "before", "after"},
                  f"KiCad operation {op_id} 参数字段无效")
            kiid = params["kiid"]
            _need(kiid in footprints, f"KiCad operation {op_id} 的目标 KIID 不在基线中")
            _need(kiid not in removed_footprints, f"KiCad operation {op_id} 的目标封装已在本批次删除")
            item = footprints[kiid]
            _need(params["reference"] == item["reference"], f"KiCad operation {op_id} 的位号与 KIID 不匹配")
            _need(not item.get("locked"), f"KiCad operation {op_id} 的目标封装已锁定")
            if kind == "move_footprint":
                _need(_valid_point(params["before"]) and _valid_point(params["after"]),
                      f"KiCad operation {op_id} 的位置必须使用整数纳米坐标")
                expected = predicted.get(kiid, item["position_nm"])
                _need(params["before"] == expected, f"KiCad operation {op_id} 的 before 与顺序基线不匹配")
                predicted[kiid] = params["after"]
            else:
                _need(type(params["before"]) in (int, float) and type(params["after"]) in (int, float),
                      f"KiCad operation {op_id} 的角度必须是数值")
                expected_before = predicted_angles.get(kiid, item["orientation_deg"])
                _need(params["before"] == expected_before,
                      f"KiCad operation {op_id} 的 before 角度与基线不匹配")
                _need(0 <= params["after"] < 360, f"KiCad operation {op_id} 的目标角度超出 [0,360)")
                predicted_angles[kiid] = params["after"]
            edited_footprints.add(kiid)
        elif kind == "remove_footprint":
            _need(set(params) == {"kiid", "reference", "value", "library_id", "position_nm", "orientation_deg", "layer",
                                  "datasheet", "description", "pads"},
                  f"KiCad operation {op_id} 删除封装参数字段无效")
            kiid = params["kiid"]
            _need(kiid in footprints, f"KiCad operation {op_id} 的目标 KIID 不在基线中")
            _need(kiid not in removed_footprints, f"KiCad operation {op_id} 的目标封装已在本批次删除")
            _need(kiid not in edited_footprints,
                  f"KiCad operation {op_id} 不允许本批次先编辑再按旧基线删除同一封装")
            item = footprints[kiid]
            _need(not item.get("locked"), f"KiCad operation {op_id} 的目标封装已锁定")
            _need(isinstance(item.get("library_id"), str), "删除封装需要包含 library_id 的新 live 快照")
            _need(sum(other["reference"] == item["reference"] for other in footprints.values()) == 1,
                  f"KiCad operation {op_id} 的目标封装位号不唯一")
            _need(all(params[key] == item.get(key) for key in
                      ("reference", "value", "library_id", "position_nm", "orientation_deg", "layer", "datasheet", "description", "pads")),
                  f"KiCad operation {op_id} 的封装身份、完整位置或 pad/net 基线不一致")
            _need(_valid_point(params["position_nm"]) and isinstance(params["pads"], list) and
                  all(isinstance(pad, dict) and set(pad) == {"kiid", "number", "net", "position_nm"} and
                      isinstance(pad.get("kiid"), str) and isinstance(pad.get("number"), str) and
                      isinstance(pad.get("net"), str) and _valid_point(pad.get("position_nm"))
                      for pad in params["pads"]), f"KiCad operation {op_id} 的 pads 几何/net 清单无效")
            removed_footprints.add(kiid)
        elif kind == "set_footprint_property":
            _need(set(params) == {"kiid", "reference", "field", "before", "after"},
                  f"KiCad operation {op_id} 参数字段无效")
            kiid = params["kiid"]
            _need(kiid in footprints, f"KiCad operation {op_id} 的目标 KIID 不在基线中")
            _need(kiid not in removed_footprints, f"KiCad operation {op_id} 的目标封装已在本批次删除")
            item = footprints[kiid]
            _need(params["reference"] == item["reference"], f"KiCad operation {op_id} 的位号与 KIID 不匹配")
            _need(params["field"] in FOOTPRINT_FIELDS, f"KiCad operation {op_id} 的封装字段未开放")
            _need(not item.get("locked"), f"KiCad operation {op_id} 的目标封装已锁定")
            _need(isinstance(params["before"], str) and isinstance(params["after"], str) and
                  len(params["after"]) <= 1000,
                  f"KiCad operation {op_id} 的封装字段值必须是至多1000字符的字符串")
            field_key = (kiid, params["field"])
            _need(predicted_properties.get(field_key, item.get(params["field"])) == params["before"],
                  f"KiCad operation {op_id} 的 before 字段值与基线不匹配")
            predicted_properties[field_key] = params["after"]
            edited_footprints.add(kiid)
            if params["field"] == "reference":
                _need(bool(params["after"].strip()) and not any(
                    other["reference"] == params["after"] and other["kiid"] != kiid
                    for other in footprints.values()), "KiCad 新位号为空或已被占用")
        elif kind == "add_track":
            _need(set(params) == {"net", "layer", "start", "end", "width_nm"},
                  f"KiCad operation {op_id} 参数字段无效")
            _need(isinstance(params["net"], str) and params["net"] in snapshot["board"]["nets"],
                  f"KiCad operation {op_id} 的网络不在基线中")
            enabled_layers = {item["layer"] for item in snapshot["board"]["stackup"] if item.get("enabled")}
            _need(isinstance(params["layer"], str) and params["layer"].endswith(".Cu") and
                  params["layer"] in enabled_layers,
                  f"KiCad operation {op_id} 只能在当前启用的铜层添加走线")
            _need(_valid_point(params["start"]) and _valid_point(params["end"]) and
                  params["start"] != params["end"], f"KiCad operation {op_id} 的走线路径无效")
            _need(type(params["width_nm"]) is int and 1 <= params["width_nm"] <= 100_000_000,
                  f"KiCad operation {op_id} 的线宽超出范围")
        elif kind == "add_via":
            _need(set(params) == {"net", "position", "diameter_nm", "drill_nm"},
                  f"KiCad operation {op_id} 参数字段无效")
            _need(isinstance(params["net"], str) and params["net"] in snapshot["board"]["nets"],
                  f"KiCad operation {op_id} 的网络不在基线中")
            _need(_valid_point(params["position"]), f"KiCad operation {op_id} 的过孔坐标无效")
            _need(type(params["diameter_nm"]) is int and type(params["drill_nm"]) is int and
                  1 <= params["drill_nm"] < params["diameter_nm"] <= 100_000_000,
                  f"KiCad operation {op_id} 的过孔尺寸无效")
        elif kind == "remove_track":
            _need(set(params) == {"kiid", "net", "layer", "start", "end", "width_nm"},
                  f"KiCad operation {op_id} 删除走线参数字段无效")
            matches = [item for item in snapshot["board"]["tracks"] if item.get("kiid") == params["kiid"]]
            _need(len(matches) == 1, f"KiCad operation {op_id} 的目标 track KIID 不在基线中")
            item = matches[0]
            _need(item.get("kind") == "Track" and not item.get("locked"),
                  f"KiCad operation {op_id} 只允许删除未锁定直线 Track，不支持其它线对象")
            _need(all(params[key] == item.get(key) for key in ("net", "layer", "width_nm")) and
                  params["start"] == item.get("start_nm") and params["end"] == item.get("end_nm"),
                  f"KiCad operation {op_id} 的目标 track 网络/几何/层/线宽与基线不一致")
            _need(isinstance(params["net"], str) and params["net"], "删除目标走线网络无效")
        elif kind == "remove_via":
            _need(set(params) == {"kiid", "net", "position", "diameter_nm", "drill_nm"},
                  f"KiCad operation {op_id} 删除过孔参数字段无效")
            matches = [item for item in snapshot["board"]["vias"] if item.get("kiid") == params["kiid"]]
            _need(len(matches) == 1, f"KiCad operation {op_id} 的目标 via KIID 不在基线中")
            item = matches[0]
            _need(not item.get("locked"), f"KiCad operation {op_id} 的目标 via 已锁定")
            _need(all(params[key] == item.get(key) for key in ("net", "diameter_nm", "drill_nm")) and
                  params["position"] == item.get("position_nm"),
                  f"KiCad operation {op_id} 的目标 via 网络/几何与基线不一致")
            _need(isinstance(params["net"], str) and params["net"], "删除目标过孔网络无效")
        elif kind == "add_graphic_segment":
            _need(set(params) == {"layer", "start", "end", "width_nm"},
                  f"KiCad operation {op_id} 参数字段无效")
            available_layers = {item["layer"] for item in snapshot["board"]["stackup"]}
            _need(isinstance(params["layer"], str) and params["layer"] in available_layers,
                  f"KiCad operation {op_id} 的图层不在当前板中")
            _need(_valid_point(params["start"]) and _valid_point(params["end"]) and
                  params["start"] != params["end"], f"KiCad operation {op_id} 的线段端点无效")
            _need(type(params["width_nm"]) is int and 1 <= params["width_nm"] <= 100_000_000,
                  f"KiCad operation {op_id} 的图形线宽超出范围")
        elif kind == "add_zone":
            _need(set(params) == {"name", "net", "layers", "outline", "clearance_nm", "min_thickness_nm"},
                  f"KiCad operation {op_id} 参数字段无效")
            _need(isinstance(params["name"], str) and params["name"].strip(),
                  f"KiCad operation {op_id} 的铜区名称无效")
            _need(isinstance(params["net"], str) and params["net"].strip() and
                  params["net"] in snapshot["board"]["nets"], f"KiCad operation {op_id} 的铜区网络无效")
            stackup_copper = {item["layer"] for item in snapshot["board"]["stackup"]
                              if item.get("enabled") and item["layer"].endswith(".Cu")}
            _need(isinstance(params["layers"], list) and bool(params["layers"]) and
                  len(params["layers"]) == len(set(params["layers"])) and
                  set(params["layers"]) <= stackup_copper,
                  f"KiCad operation {op_id} 的铜区必须使用有效且已启用的铜层")
            _need(isinstance(params["outline"], list) and all(_valid_point(item) for item in params["outline"]) and
                  _valid_polygon(params["outline"]),
                  f"KiCad operation {op_id} 的铜区边界必须是有效、非自交且面积非零的多边形")
            _need(type(params["clearance_nm"]) is int and 0 <= params["clearance_nm"] <= 100_000_000 and
                  type(params["min_thickness_nm"]) is int and 1 <= params["min_thickness_nm"] <= 100_000_000,
                  f"KiCad operation {op_id} 的铜区规则尺寸无效")
        elif kind == "refill_zones":
            _need(params == {"scope": "all-zones"},
                  f"KiCad operation {op_id} 必须声明 refill_zones 的全板影响范围")
            _need(snapshot["board"]["counts"]["zones"] > 0 or any(
                item["operation"] == "add_zone" for item in operations
            ), f"KiCad operation {op_id} 没有任何需要重填的铜区")

    geometry_changes = {"move_footprint", "rotate_footprint", "remove_footprint", "add_track", "add_via",
                        "remove_track", "remove_via", "add_zone"}
    if ((snapshot["board"]["counts"]["zones"] and any(
            item["operation"] in geometry_changes for item in operations)) or
            any(item["operation"] == "add_zone" for item in operations)):
        last_change = max(index for index, item in enumerate(operations) if item["operation"] in geometry_changes)
        _need(any(item["operation"] == "refill_zones" for item in operations[last_change + 1:]),
              "封装/线路/过孔/铜区编辑后必须明确计划一次 refill_zones(scope=all-zones)")

    digest = _sha(_canonical(plan))
    return {"valid": True, "plan_path": str(path), "plan_sha256": digest,
            "decision_context": plan.get("decision_context"),
            "target": target["identity"], "operations": [
                {"id": item["id"], "operation": item["operation"], "parameters": item["parameters"],
                 "rationale": item["rationale"]} for item in operations],
            "dispatch_available": True,
            "limitations": plan["limitations"]}


def approve_plan(plan_path, *, shown_plan_sha256: str, user_message: str, reference: str) -> Path:
    review = review_plan(plan_path)
    if review["plan_sha256"] != shown_plan_sha256:
        raise ValueError("KiCad PCB plan 与已展示版本不同")
    revocation_path = Path(review["plan_path"]).resolve().parent / "revocation.json"
    if revocation_path.is_file() and read_json(revocation_path).get("plan_sha256") == review["plan_sha256"]:
        raise ValueError("当前 KiCad PCB plan 已撤销；请修订到新计划后再取得真实认可")
    if not isinstance(user_message, str) or not user_message.strip() or not isinstance(reference, str) or not reference.strip():
        raise ValueError("必须记录具体认可原话和对话/实验引用")
    approval = {
        "schema_version": 1,
        "kind": "kicad-pcb-approval",
        "created_at": now(),
        "plan_path": review["plan_path"],
        "plan_sha256": review["plan_sha256"],
        "user_message": user_message,
        "reference": reference,
    }
    return write_new(Path(plan_path).resolve().parent / "approval.json", approval)


def _find_target(client, snapshot, document_type):

    identity = snapshot["identity"]
    documents = list(client.get_open_documents(document_type))
    matches = [
        document for document in documents
        if document.board_filename == identity["board_filename"] and
        document.project.name == identity["project_name"] and
        Path(document.project.path).resolve() == Path(identity["project_path"]).resolve()
    ]
    if len(matches) != 1:
        raise ValueError("当前 KiCad IPC 实例中的 PCB 工程/板身份与认可方案不唯一或不匹配")
    return client.get_board()


def _id_to_proto(value):
    try:
        from kipy.proto.common.types import KIID
        return KIID(value=value)
    except ImportError:
        return SimpleNamespace(value=value)


def _vector2(x, y):
    try:
        from kipy.geometry import Vector2
        return Vector2.from_xy(x, y)
    except ImportError:
        return SimpleNamespace(x=x, y=y)


def _apply(board, operation):
    kind, params = operation["operation"], operation["parameters"]
    if kind == "remove_footprint":
        identifier = params["kiid"]
        items = board.get_items_by_id(_id_to_proto(identifier))
        if len(items) != 1:
            raise ValueError(f"删除目标封装 KIID {identifier} 不唯一或已不存在")
        item = items[0]
        actual = _footprint_identity(item, board)
        del actual["locked"]
        expected = params
        if item.locked or actual != expected:
            raise ValueError(f"删除目标封装 KIID {identifier} 当前完整身份/焊盘映射与计划不一致")
        board.remove_items_by_id(_id_to_proto(identifier))
        return [], {"kiid": identifier, "reference": params["reference"], "removed": True}

    if kind in {"move_footprint", "rotate_footprint", "set_footprint_property"}:
        item_id = _id_to_proto(params["kiid"])
        items = board.get_items_by_id(item_id)
        if len(items) != 1:
            raise ValueError(f"目标 KIID {params['kiid']} 回读到 {len(items)} 个对象")
        item = items[0]
        if item.reference_field.text.value != params["reference"]:
            raise ValueError(f"KIID {params['kiid']} 对应位号已改变")
        if kind == "set_footprint_property":
            field = getattr(item, FOOTPRINT_FIELDS[params["field"]])
            if field.text.value != params["before"]:
                raise ValueError(f"封装 {params['reference']} 的 {params['field']} 在执行前已变化")
            field.text.value = params["after"]
            expected = params["after"]
        elif kind == "move_footprint":
            item.position = _vector2(params["after"]["x_nm"], params["after"]["y_nm"])
            expected = params["after"]
        else:
            try:
                from kipy.geometry import Angle
            except ImportError:
                Angle = SimpleNamespace(from_degrees=lambda value: value)
            item.orientation = Angle.from_degrees(params["after"])
            expected = params["after"]
        return board.update_items(item), expected

    if kind == "add_track":
        from kipy.board_types import Track
        net = next((item for item in board.get_nets() if item.name == params["net"]), None)
        if net is None:
            raise ValueError(f"目标网络在当前板中不存在：{params['net']}")
        item = Track()
        item.start = _vector2(params["start"]["x_nm"], params["start"]["y_nm"])
        item.end = _vector2(params["end"]["x_nm"], params["end"]["y_nm"])
        item.layer = board.get_layer_by_name(params["layer"])
        item.width = params["width_nm"]
        item.net = net
        return board.create_items(item), {"net": params["net"], "layer": params["layer"],
                                         "start": params["start"], "end": params["end"],
                                         "width_nm": params["width_nm"]}

    if kind == "add_via":
        from kipy.board_types import Via
        net = next((item for item in board.get_nets() if item.name == params["net"]), None)
        if net is None:
            raise ValueError(f"目标网络在当前板中不存在：{params['net']}")
        item = Via()
        item.position = _vector2(params["position"]["x_nm"], params["position"]["y_nm"])
        item.net = net
        item.diameter = params["diameter_nm"]
        item.drill_diameter = params["drill_nm"]
        return board.create_items(item), {"net": params["net"], "position": params["position"],
                                         "diameter_nm": params["diameter_nm"], "drill_nm": params["drill_nm"]}

    if kind in {"remove_track", "remove_via"}:
        identifier = params["kiid"]
        objects = board.get_items_by_id(_id_to_proto(identifier))
        if len(objects) != 1:
            raise ValueError(f"删除目标 KIID {identifier} 不唯一或已不存在")
        item = objects[0]
        if getattr(getattr(item, "net", None), "name", None) != params["net"]:
            raise ValueError(f"删除目标 KIID {identifier} 网络已变化")
        if kind == "remove_track":
            actual = {"kind": type(item).__name__, "layer": board.get_layer_name(item.layer),
                      "start": {"x_nm": item.start.x, "y_nm": item.start.y},
                      "end": {"x_nm": item.end.x, "y_nm": item.end.y}, "width_nm": item.width}
            expected = {"kind": "Track", "layer": params["layer"], "start": params["start"],
                        "end": params["end"], "width_nm": params["width_nm"]}
            if actual != expected or item.locked:
                raise ValueError(f"删除目标 track {identifier} 的回读与绑定计划不同")
        else:
            actual = {"position": {"x_nm": item.position.x, "y_nm": item.position.y},
                      "diameter_nm": item.diameter, "drill_nm": item.drill_diameter}
            expected = {"position": params["position"], "diameter_nm": params["diameter_nm"],
                        "drill_nm": params["drill_nm"]}
            if actual != expected or item.locked:
                raise ValueError(f"删除目标 via {identifier} 的回读与绑定计划不同")
        board.remove_items_by_id(_id_to_proto(identifier))
        return [], {"kiid": identifier, "net": params["net"], "removed": True, **actual}

    if kind == "add_graphic_segment":
        from kipy.board_types import BoardSegment
        from kipy.common_types import GraphicAttributes
        item = BoardSegment()
        item.start = _vector2(params["start"]["x_nm"], params["start"]["y_nm"])
        item.end = _vector2(params["end"]["x_nm"], params["end"]["y_nm"])
        item.layer = board.get_layer_by_name(params["layer"])
        attributes = GraphicAttributes()
        attributes.stroke.width = params["width_nm"]
        item.attributes = attributes
        return board.create_items(item), {"layer": params["layer"], "start": params["start"],
                                         "end": params["end"], "width_nm": params["width_nm"]}
    if kind == "add_zone":
        from kipy.board_types import Zone
        from kipy.geometry import PolygonWithHoles, PolyLineNode
        net = next((item for item in board.get_nets() if item.name == params["net"]), None)
        if net is None:
            raise ValueError(f"目标网络在当前板中不存在：{params['net']}")
        item = Zone()
        item.name = params["name"]
        item.net = net
        item.layers = [board.get_layer_by_name(name) for name in params["layers"]]
        item.clearance = params["clearance_nm"]
        item.min_thickness = params["min_thickness_nm"]
        outline = PolygonWithHoles()
        for point in params["outline"]:
            outline.outline.append(PolyLineNode.from_point(_vector2(point["x_nm"], point["y_nm"])))
        outline.outline.closed = True
        item.outline = outline
        return board.create_items(item), {"name": params["name"], "net": params["net"],
                                          "layers": params["layers"], "outline": params["outline"],
                                          "clearance_nm": params["clearance_nm"],
                                          "min_thickness_nm": params["min_thickness_nm"]}
    if kind == "refill_zones":
        zones_before = len(board.get_zones())
        board.refill_zones()
        return [], {"scope": "all-zones", "zones": zones_before}
    raise ValueError("KiCad IPC 操作未实现")


def _readback(board, operation, outputs):
    kind, params = operation["operation"], operation["parameters"]
    if kind == "refill_zones":
        zones = list(board.get_zones())
        filled = sum(bool(item.filled_polygons) for item in zones)
        if not zones or filled != len(zones):
            raise ValueError(f"铜区重填后只有 {filled}/{len(zones)} 个铜区具有填充几何")
        return {"zones": len(zones), "zones_with_filled_polygons": filled,
                "scope": "all-zones"}
    if kind in {"remove_footprint", "remove_track", "remove_via"}:
        identifier = params["kiid"]
        remaining = board.get_items_by_id(_id_to_proto(identifier))
        if remaining:
            raise ValueError(f"KiCad 删除目标 KIID {identifier} 写后仍回读到 {len(remaining)} 个对象")
        if kind == "remove_footprint":
            for pad in params["pads"]:
                if board.get_items_by_id(_id_to_proto(pad["kiid"])):
                    raise ValueError(f"KiCad 删除封装后焊盘 KIID {pad['kiid']} 仍存在")
            if any(item.id.value == identifier or item.reference_field.text.value == params["reference"]
                   for item in board.get_footprints()):
                raise ValueError("KiCad 删除封装后位号/身份仍在完整封装清单中")
            return {"kiid": identifier, "reference": params["reference"], "removed": True}
        return {"kiid": identifier, "removed": True}
    if kind in {"move_footprint", "rotate_footprint", "set_footprint_property"}:
        item_id = _id_to_proto(params["kiid"])
        items = board.get_items_by_id(item_id)
        if len(items) != 1:
            raise ValueError(f"目标 KIID {params['kiid']} 写后回读数量为 {len(items)}")
        item = items[0]
        if kind == "set_footprint_property":
            actual = getattr(item, FOOTPRINT_FIELDS[params["field"]]).text.value
            if actual != params["after"]:
                raise ValueError(f"封装 {params['reference']} 的 {params['field']} 回读不符：{actual!r}")
        elif kind == "move_footprint":
            actual = {"x_nm": item.position.x, "y_nm": item.position.y}
            if actual != params["after"]:
                raise ValueError(f"器件位置回读不符：{actual}")
        else:
            actual = item.orientation.degrees
            if actual != params["after"]:
                raise ValueError(f"器件角度回读不符：{actual}")
        return actual

    if len(outputs) != 1:
        raise ValueError("KiCad 创建操作没有返回唯一对象身份")
    item_id = outputs[0].id
    found = board.get_items_by_id(item_id)
    if len(found) != 1:
        raise ValueError("KiCad 新建对象无法按 KIID 独立回读")
    item = found[0]
    expected = params
    if kind == "add_track":
        actual = {"net": item.net.name, "layer": board.get_layer_name(item.layer),
                  "start": {"x_nm": item.start.x, "y_nm": item.start.y},
                  "end": {"x_nm": item.end.x, "y_nm": item.end.y}, "width_nm": item.width}
    elif kind == "add_via":
        actual = {"net": item.net.name, "position": {"x_nm": item.position.x, "y_nm": item.position.y},
                  "diameter_nm": item.diameter, "drill_nm": item.drill_diameter}
    elif kind == "add_zone":
        actual = {"name": item.name, "net": item.net.name,
                  "layers": [board.get_layer_name(layer) for layer in item.layers],
                  "outline": [{"x_nm": node.point.x, "y_nm": node.point.y} for node in item.outline.outline],
                  "clearance_nm": item.clearance, "min_thickness_nm": item.min_thickness,
                  "filled_layers": len(item.filled_polygons)}
        filled_layers = actual.pop("filled_layers")
        expected = params.copy()
    else:
        actual = {"layer": board.get_layer_name(item.layer),
                  "start": {"x_nm": item.start.x, "y_nm": item.start.y},
                  "end": {"x_nm": item.end.x, "y_nm": item.end.y},
                  "width_nm": item.attributes.stroke.width}
    if actual != expected:
        raise ValueError(f"KiCad 新建图元回读不符：预期 {expected}，实际 {actual}")
    observed = {"kiid": item.id.value, **actual}
    if kind == "add_zone":
        observed["filled_layers"] = filled_layers
    return observed


def execute_plan(plan_path, approval_path, *, socket_path=None, client=None, document_type=None) -> dict:
    review = review_plan(plan_path)
    revocation_path = Path(review["plan_path"]).resolve().parent / "revocation.json"
    if revocation_path.is_file():
        revocation = read_json(revocation_path)
        if revocation.get("plan_sha256") == review["plan_sha256"]:
            raise ValueError("KiCad PCB plan 已撤销，禁止执行")
    approval = read_json(external(Path(approval_path).expanduser().resolve(strict=True)))
    if (approval.get("schema_version") != 1 or approval.get("kind") != "kicad-pcb-approval" or
            approval.get("plan_path") != review["plan_path"] or
            approval.get("plan_sha256") != review["plan_sha256"]):
        raise ValueError("KiCad PCB plan approval 缺失、失效或绑定了其他计划")
    if not approval.get("user_message") or not approval.get("reference"):
        raise ValueError("KiCad PCB plan approval 缺少认可原话/引用")
    approval_path = external(Path(approval_path).expanduser().resolve(strict=True))
    approval_bytes = approval_path.read_bytes()
    approval_sha256 = _sha(approval_bytes)
    _need(json.loads(approval_bytes.decode("utf-8-sig")) == approval,
          "KiCad PCB approval 在初次读取期间变化")
    plan = read_json(Path(review["plan_path"]))
    _need(_sha(_canonical(plan)) == review["plan_sha256"], "KiCad PCB plan 在预检后变化")
    target = plan["target"]
    snapshot = read_json(Path(target["snapshot_path"]))
    if client is None:
        client = _connect(socket_path)
    if document_type is None:
        from kipy.proto.common.types import DocumentType
        document_type = DocumentType.DOCTYPE_PCB
    if str(client.get_version()) != str(target["kicad_version"]):
        raise ValueError("当前 KiCad 版本与已批准的计划不同")
    board = _find_target(client, snapshot, document_type)
    initial_source = board.get_as_string()
    if _sha(initial_source.encode("utf-8")) != target["board_source_sha256"]:
        raise ValueError("当前 KiCad PCB 源已变化；须重新采集快照并修订方案")

    def persist_claim():
        claim = {
            "schema_version": 1, "kind": "kicad-pcb-claim", "created_at": now(),
            "plan_sha256": review["plan_sha256"], "approval_path": str(approval_path),
            "approval_sha256": approval_sha256,
            "target": target["identity"], "execution_directory": str(run_directory),
        }
        return write_new(Path(review["plan_path"]).resolve().parent / "claim.json", claim)

    run_directory = external(initialize() / "kicad-pcb-executions" / new_id("kicad-pcb"))
    run_directory.mkdir(parents=True, exist_ok=False)
    intent_path = write_new(run_directory / "intent-000.json", {
        "schema_version": 1, "kind": "kicad-pcb-execution-intent", "created_at": now(),
        "plan_sha256": review["plan_sha256"], "approval_path": str(approval_path),
        "approval_sha256": approval_sha256,
        "target": target["identity"], "board_source_sha256": target["board_source_sha256"],
        "operations": plan["operations"],
    })
    try:
        claim_path = persist_claim()
    except FileExistsError:
        conflict = {"schema_version": 1, "kind": "kicad-pcb-execution", "status": "claimed",
                    "created_at": now(), "plan_path": review["plan_path"],
                    "plan_sha256": review["plan_sha256"], "approval_path": str(approval_path),
                    "target": target["identity"], "intent_path": str(intent_path),
                    "execution_directory": str(run_directory),
                    "failure": "该 KiCad PCB plan 已被其他执行尝试领取；保留锁并禁止重放。"}
        conflict_path = write_new(run_directory / "result.json", conflict)
        return {**conflict, "result_path": str(conflict_path)}
    write_new(run_directory / "plan.json", plan)
    approval_archive = run_directory / "approval.json"
    with approval_archive.open("xb") as stream:
        stream.write(approval_bytes)
    _need(_sha(approval_archive.read_bytes()) == approval_sha256,
          "KiCad PCB approval 归档回读摘要不符")
    steps = []
    expected_source = initial_source
    try:
        for index, operation in enumerate(plan["operations"], start=1):
            check_origin(plan)
            before_source = board.get_as_string()
            if before_source != expected_source:
                raise ValueError("KiCad PCB 在操作步骤之间发生外部编辑；停止后续写入")
            intent = {
                "schema_version": 1, "kind": "kicad-pcb-operation-intent", "created_at": now(),
                "plan_sha256": review["plan_sha256"], "operation_id": operation["id"],
                "operation": operation["operation"], "parameters": operation["parameters"],
                "board_source_sha256_before": _sha(board.get_as_string().encode("utf-8")),
            }
            intent_path = write_new(run_directory / f"intent-{index:03d}.json", intent)
            if operation["operation"] == "refill_zones":
                outputs, expected = _apply(board, operation)
            else:
                commit = board.begin_commit()
                try:
                    outputs, expected = _apply(board, operation)
                    board.push_commit(commit, f"Codex approved KiCad operation {operation['id']}")
                except Exception:
                    try:
                        board.drop_commit(commit)
                    except Exception:
                        pass
                    raise
            step = {"operation_id": operation["id"], "operation": operation["operation"],
                    "intent_path": str(intent_path), "expected": expected,
                    "status": "committed-awaiting-readback"}
            steps.append(step)
            actual = _readback(board, operation, outputs)
            step["observed"] = actual
            step["status"] = "verified"
            expected_source = board.get_as_string()
    except Exception as exc:
        result = {"schema_version": 1, "kind": "kicad-pcb-execution", "status": "partial",
                  "created_at": now(), "plan_path": review["plan_path"], "plan_sha256": review["plan_sha256"],
                  "approval_path": str(Path(approval_path).resolve()), "target": target["identity"],
                  "claim_path": str(claim_path), "intent_path": str(intent_path),
                  "completed_steps": steps, "failure": f"{type(exc).__name__}: {exc}",
                  "execution_directory": str(run_directory),
                  "approval_sha256": approval_sha256,
                  "observed_after_source_sha256": _sha(board.get_as_string().encode("utf-8")),
                  "decision_context": plan.get("decision_context"),
                  "engineering_validation": "not-established-by-cad-execution"}
        result_path = _write_execution_result(run_directory, result)
        return {**result, "result_path": str(result_path)}

    final_source = board.get_as_string()
    result = {"schema_version": 1, "kind": "kicad-pcb-execution", "status": "operations_verified",
              "decision_context": plan.get("decision_context"),
              "created_at": now(), "plan_path": review["plan_path"], "plan_sha256": review["plan_sha256"],
              "approval_path": str(Path(approval_path).resolve()), "target": target["identity"],
              "claim_path": str(claim_path), "intent_path": str(intent_path),
              "steps": steps, "before_source_sha256": target["board_source_sha256"],
              "after_source_sha256": _sha(final_source.encode("utf-8")),
              "execution_directory": str(run_directory),
              "approval_sha256": approval_sha256,
              "document_saved": False,
              "engineering_validation": "not-established-by-cad-execution",
              "limitations": [
                  "CAD 写入仅发生在已绑定的 KiCad PCB 编辑器内存文档；本适配器不调用保存。",
                  "每个成功步骤都创建独立撤销事务；失败时保留已完成步骤和当前画布状态，不自动重试或补偿。",
                  "IPC 对象回读不运行 DRC/ERC，不验证电气功能、制造规则或实板行为。",
              ]}
    result_path = _write_execution_result(run_directory, result)
    return {**result, "result_path": str(result_path)}

def trace_execution(plan_path, live_snapshot_path=None) -> dict:
    """Trace an editor-memory batch without claiming that KiCad saved the document."""
    path = external(Path(plan_path).expanduser().resolve(strict=True))
    plan_bytes = path.read_bytes()
    plan = json.loads(plan_bytes.decode("utf-8-sig"))
    _need(isinstance(plan, dict) and plan.get("schema_version") == 1 and
          plan.get("kind") == "kicad-pcb-plan", "KiCad live plan 格式无效")
    plan_hash = _sha(_canonical(plan))
    context = plan.get("decision_context")
    findings = []
    if context is not None:
        try:
            check_origin(plan)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            findings.append({"scope": "decision_context", "message": str(exc)})
    if plan.get("decision_evidence") is not None:
        try:
            records = plan["decision_evidence"]
            from .kicad_apply import _records
            _records(path.parent, [item for item in records.values() if item is not None])
            load_decision_evidence(context, path.parent, records)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            findings.append({"scope": "origin_archive", "message": str(exc)})
    claim_path = path.parent / "claim.json"
    claim = read_json(claim_path) if claim_path.is_file() else None
    if claim is not None:
        _need(claim.get("kind") == "kicad-pcb-claim" and claim.get("plan_sha256") == plan_hash,
              "KiCad PCB claim 与计划不一致")
    run_directory = None
    if claim is not None and isinstance(claim.get("execution_directory"), str):
        run_directory = external(Path(claim["execution_directory"]).resolve(strict=True))
    elif claim is not None:
        # Backward-compatible trace for historical claims that predate this link.
        matches = []
        base = external(data_root() / "kicad-pcb-executions")
        if base.is_dir():
            for candidate in base.iterdir():
                if (candidate / "result.json").is_file():
                    value = read_json(candidate / "result.json")
                    if value.get("plan_sha256") == plan_hash:
                        matches.append(candidate)
        _need(len(matches) <= 1, "多个 KiCad execution result 绑定同一计划；必须人工判定")
        run_directory = matches[0] if matches else None
    result = None
    result_path = None
    if run_directory is not None and (run_directory / "result.json").is_file():
        archived_plan = run_directory / "plan.json"
        if archived_plan.is_file():
            archived = json.loads(archived_plan.read_text(encoding="utf-8-sig"))
            _need(_sha(_canonical(archived)) == plan_hash, "KiCad live execution 归档计划摘要不符")
        elif claim is not None and claim.get("execution_directory"):
            findings.append({"scope": "execution", "message": "执行目录缺少归档计划；须检查历史现场。"})
        result_path = run_directory / "result.json"
        result = read_json(result_path)
        _need(result.get("plan_sha256") == plan_hash and result.get("kind") == "kicad-pcb-execution",
              "KiCad live execution result 不匹配")
        if result.get("execution_directory") not in (None, str(run_directory)):
            raise ValueError("KiCad live execution result 目录引用不匹配")
        receipt_path = run_directory / "result-receipt.json"
        if receipt_path.is_file():
            receipt = read_json(receipt_path)
            _need(receipt.get("kind") == "kicad-pcb-execution-receipt" and
                  receipt.get("plan_sha256") == plan_hash and
                  receipt.get("result_path") == str(result_path) and
                  receipt.get("result_sha256") == digest(result_path),
                  "KiCad live execution result receipt SHA256 不匹配")
        else:
            findings.append({"scope": "execution", "message": "live execution result 缺少 hash receipt，须独立复核。"})
        archived_approval = run_directory / "approval.json"
        if archived_approval.is_file():
            approval = read_json(archived_approval)
            _need(approval.get("kind") == "kicad-pcb-approval" and approval.get("plan_sha256") == plan_hash,
                  "KiCad live approval 归档不匹配")
            _need(digest(archived_approval) == result.get("approval_sha256"),
                  "KiCad live approval 归档摘要不匹配")
        else:
            findings.append({"scope": "execution", "message": "历史 live 执行未归档 approval 原件。"})
    status = result.get("status") if result is not None else ("claimed_without_result" if claim else "not_executed")
    live_state, post_source = "unknown", None
    live_snapshot_ref = None
    if live_snapshot_path is not None:
        snapshot_path, source = _snapshot_for_plan(live_snapshot_path)
        snapshot = read_json(snapshot_path)
        _need(snapshot.get("identity") == plan.get("target", {}).get("identity"),
              "执行后 IPC 快照与计划目标身份不同")
        live_document = snapshot.get("live_document", {})
        post_source = live_document.get("board_source_sha256")
        _need(isinstance(post_source, str) and len(post_source) == 64,
              "执行后 IPC 快照缺少完整 PCB 源摘要")
        capture_time = snapshot.get("captured_at_utc")
        if capture_time is None:
            findings.append({"scope": "live_capture_time", "message": "执行后 live 快照缺少采集时间，无法证明其在执行后取得。"})
        elif result is not None:
            try:
                captured_at = datetime.fromisoformat(capture_time)
                executed_at = datetime.fromisoformat(result["created_at"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("KiCad live execution/capture 时间戳无效") from exc
            _need(captured_at >= executed_at, "执行后 IPC 快照早于执行结果")
        baseline = read_json(Path(plan["target"]["snapshot_path"]))
        _need(snapshot.get("inputs", {}).get("project_inventory") ==
              baseline.get("inputs", {}).get("project_inventory"),
              "执行后 live snapshot 的工程/库 inventory 与计划基线不同")
        if result is not None and status == "operations_verified":
            live_state = "matches_execution" if post_source == result.get("after_source_sha256") else "changed"
        elif result is not None and status == "partial":
            live_state = ("observed_after_partial" if post_source ==
                          result.get("observed_after_source_sha256") else "changed")
        else:
            live_state = "matches_baseline" if post_source == plan["target"].get("board_source_sha256") else "changed"
        live_snapshot_ref = {"path": str(snapshot_path), "sha256": source["snapshot_sha256"],
                             "board_source_sha256": post_source,
                             "contains_unsaved_edits": snapshot.get("inputs", {}).get("board", {}).get(
                                 "contains_unsaved_edits"),
                             "unsaved_state": snapshot.get("inputs", {}).get("board", {}).get("unsaved_state", "unknown")}
        if status == "operations_verified" and live_state != "matches_execution":
            findings.append({"scope": "live_target", "message": "执行后 live PCB 源与执行回读摘要不同。"})
    return {"valid": True, "kind": "kicad-pcb-execution-trace", "plan_path": str(path),
            "plan_sha256": plan_hash, "decision_context": context,
            "origin_archive_available": plan.get("decision_evidence") is not None,
            "execution_status": status, "claimed": claim is not None,
            "result_path": str(result_path) if result_path else None, "result": result,
            "execution_directory": str(run_directory) if run_directory else None,
            "live_editor_state": live_state, "post_live_snapshot": live_snapshot_ref,
            "document_saved": False, "save_state": "unknown",
            "feedback_paths": [str(item) for item in sorted(
                external(data_root() / "drawing-feedback" / plan_hash).glob("feedback-*.json"))],
            "findings": findings, "needs_review": bool(findings) or status != "operations_verified" or
                           live_state not in {"matches_execution", "unknown"},
            "engineering_verified": False,
            "limitations": ["IPC 步骤回读记录编辑器内存变化，不证明文档已保存到磁盘。",
                            "contains_unsaved_edits=null 或缺失时保存状态保持 unknown。",
                            "live IPC capture 不包含 DRC；DRC 差分必须独立绑定前后 live-board DRC summary。",
                            "执行反馈不替代视觉、ERC/DRC、机械/制造或工程验收。"]}
