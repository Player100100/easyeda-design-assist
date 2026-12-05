"""Plan and generate isolated whole-board layout candidates for existing footprints."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import subprocess

from .kicad_capture import make_snapshot_source
from .kicad_exports import _copy_inputs, _sha256
from .kicad_plan_origin import check_origin
from .kicad_sexpr import parse
from .kicad_footprint_candidates import (_project_paths, _inventory, _need, _run_cli,
                                         _violation_map, _delta)
from .storage import external, initialize, new_id, now, read_json, write_new


def _options(options):
    required = {"grid_mm", "edge_margin_mm", "footprint_clearance_mm", "rotations_deg", "max_passes", "fixed_references"}
    _need(isinstance(options, dict) and required <= set(options) <= required | {"route_intents"},
        "KiCad layout options 字段无效")
    for key, low, high in (("grid_mm", 0.5, 10), ("edge_margin_mm", 0, 20), ("footprint_clearance_mm", 0, 10)):
        value = options[key]
        _need(type(value) in (int, float) and math.isfinite(value) and low <= value <= high,
              f"KiCad layout {key} 超出范围")
    _need(type(options["max_passes"]) is int and 1 <= options["max_passes"] <= 10,
          "KiCad layout max_passes 超出 [1,10]")
    rotations = options["rotations_deg"]
    _need(isinstance(rotations, list) and rotations and all(type(angle) is int and angle in {0, 90, 180, 270}
          for angle in rotations) and len(rotations) == len(set(rotations)), "KiCad layout 旋转仅允许不重复正交角")
    fixed = options["fixed_references"]
    _need(isinstance(fixed, list) and fixed and all(isinstance(ref, str) and ref for ref in fixed) and
          len(fixed) == len(set(fixed)), "整板布局须明确至少一个固定器件（连接器/安装孔等），位号不能重复")
    intents = options.get("route_intents", [])
    _need(isinstance(intents, list) and len(intents) <= 200, "KiCad route_intents 必须是最多 200 条的数组")
    endpoint_owners = {}
    bundle_orders = set()
    bundle_endpoints = {}
    seen_routes = set()
    for intent in intents:
        _need(isinstance(intent, dict) and
              {"net", "source", "target", "priority", "layer"} <= set(intent) <=
              {"net", "source", "target", "priority", "layer", "bundle", "source_order", "target_order"},
              "KiCad route intent 字段无效")
        _need(isinstance(intent["net"], str) and intent["net"].strip(), "route intent net 必须是精确网络名")
        _need(type(intent["priority"]) is int and 1 <= intent["priority"] <= 100,
              "route intent priority 必须在 [1,100]")
        _need(isinstance(intent["layer"], str) and intent["layer"] in {"F.Cu", "B.Cu"} |
              {f"In{index}.Cu" for index in range(1, 31)}, "route intent layer 必须是铜层名")
        endpoints = []
        for name in ("source", "target"):
            endpoint = intent[name]
            _need(isinstance(endpoint, dict) and set(endpoint) == {"reference", "pad", "pad_kiid"} and
                  all(isinstance(endpoint[key], str) and endpoint[key].strip()
                      for key in ("reference", "pad", "pad_kiid")),
                  f"route intent {name} 必须指定位号、焊盘号和焊盘 KIID")
            endpoints.append((endpoint["reference"], endpoint["pad"], endpoint["pad_kiid"]))
        _need(endpoints[0] != endpoints[1], "route intent 起点和终点不能是同一焊盘")
        route_key = (intent["net"], *endpoints, intent["layer"])
        _need(route_key not in seen_routes, "route intent 重复")
        seen_routes.add(route_key)
        for reference, _, pad_kiid in endpoints:
            previous_net = endpoint_owners.setdefault((reference, pad_kiid), intent["net"])
            _need(previous_net == intent["net"], "同一焊盘不能被不同网络的 route intent 共用")
        has_bundle = "bundle" in intent or "source_order" in intent or "target_order" in intent
        _need(not has_bundle or (isinstance(intent.get("bundle"), str) and intent["bundle"].strip() and
                                 type(intent.get("source_order")) is int and intent["source_order"] >= 0 and
                                 type(intent.get("target_order")) is int and intent["target_order"] >= 0),
              "bundle、source_order 和 target_order 必须同时提供有效值")
        if has_bundle:
            bundle_ends = (intent["source"]["reference"], intent["target"]["reference"])
            previous_ends = bundle_endpoints.setdefault(intent["bundle"], bundle_ends)
            _need(previous_ends == bundle_ends, "同一 bundle 必须保持一致的源/目标连接器")
            source_key = (intent["bundle"], bundle_ends[0], intent["source_order"])
            target_key = (intent["bundle"], bundle_ends[1], intent["target_order"])
            _need(source_key not in bundle_orders and target_key not in bundle_orders,
                  "同一线束端点的顺序号不能重复")
            bundle_orders.update((source_key, target_key))


def new_plan(snapshot_path, project, schematic, board, *, fixed_references, grid_mm=2.54,
             edge_margin_mm=2, footprint_clearance_mm=0.5, max_passes=2, route_intents=None):
    project, schematic, board = _project_paths(project, schematic, board)
    snapshot_path = external(Path(snapshot_path).expanduser().resolve(strict=True))
    source = make_snapshot_source(snapshot_path)
    _need(source["capture_state"] == "disk_files", "KiCad 整板布局需要磁盘快照")
    snapshot = read_json(snapshot_path)
    options = {"grid_mm": grid_mm, "edge_margin_mm": edge_margin_mm,
               "footprint_clearance_mm": footprint_clearance_mm, "max_passes": max_passes,
               "fixed_references": list(fixed_references), "rotations_deg": [0, 90, 180, 270],
               "route_intents": list(route_intents or [])}
    _options(options)
    snapshot_nets = set(snapshot.get("board", {}).get("net_names") or [])
    _need(all(intent["net"] in snapshot_nets for intent in options["route_intents"]),
          "KiCad route intent 含不在绑定快照中的网络")
    for role, path in (("project", project), ("schematic", schematic), ("board", board)):
        _need(snapshot.get("inputs", {}).get(role, {}).get("sha256") == _sha256(path),
              f"KiCad layout {role} 与磁盘快照不符")
    target = {"snapshot_path": str(snapshot_path), "snapshot_sha256": source["snapshot_sha256"],
              "project_inventory": _inventory(project.parent),
              **{role: str(path) for role, path in (("project", project), ("schematic", schematic), ("board", board))},
              **{role + "_sha256": _sha256(path) for role, path in
                 (("project", project), ("schematic", schematic), ("board", board))}}
    plan = {"schema_version": 1, "kind": "kicad-existing-footprint-layout-plan", "id": new_id("kicad-layout-plan"),
            "created_at": now(), "request": "在隔离副本优化整板已有器件布局，保留固定与锁定器件", "target": target,
            "options": options, "limitations": [
                "只处理没有 track/via/zone 的 PCB；不删除现有铜来绕过前置条件。",
                "布局移动 F.Cu 已有器件；锁定、明确固定的连接器/安装孔保持，背面及非正交器件须固定。",
                "确定性网格先按包围盒面积放置，再按全网 HPWL 迭代优化；只保证给定搜索范围内的候选。",
                "显式 route_intents 会加入焊盘端点、同层正交路径、封装障碍和线束序号反转风险的粗评分；它不替代 KiCad DRC 或详细布线。",
                "板框/器件包围盒是粗约束，禁布、复杂外形、装配、热、回流和关键网络条件须人工复核与 DRC。",
                "只生成隔离 candidate，可另存新工程；不修改源工程或当前 editor。",
            ]}
    path = write_new(initialize() / "kicad-layout-plans" / plan["id"] / "plan.json", plan)
    review_plan(path)
    return path


def review_plan(plan_path):
    path = external(Path(plan_path).expanduser().resolve(strict=True))
    plan = read_json(path)
    check_origin(plan)
    _need(isinstance(plan, dict) and plan.get("schema_version") == 1 and
          plan.get("kind") == "kicad-existing-footprint-layout-plan", "KiCad layout plan 格式无效")
    _need(set(plan) - {"decision_context"} == {"schema_version", "kind", "id", "created_at", "request", "target", "options", "limitations"},
          "KiCad layout plan 字段无效")
    _options(plan["options"])
    target = plan["target"]
    project, schematic, board = _project_paths(target.get("project"), target.get("schematic"), target.get("board"))
    _need(_inventory(project.parent) == target.get("project_inventory"), "KiCad layout 工程 inventory 已变化")
    for role, item in (("project", project), ("schematic", schematic), ("board", board)):
        _need(_sha256(item) == target.get(role + "_sha256"), f"KiCad layout {role} SHA256 已变化")
    source = make_snapshot_source(target["snapshot_path"])
    _need(source["snapshot_sha256"] == target["snapshot_sha256"] and source["capture_state"] == "disk_files",
          "KiCad layout snapshot 失效")
    snapshot = read_json(Path(target["snapshot_path"]))
    counts = snapshot.get("board", {}).get("counts", {})
    _need(all(type(counts.get(key)) is int and counts[key] == 0 for key in ("tracks", "vias", "zones")),
          "整板已有器件布局拒绝已布线/铺铜 PCB；必须为 track/via/zone 均为 0 的基线")
    footprint_count = counts.get("footprints")
    _need(type(footprint_count) is int and footprint_count > len(plan["options"]["fixed_references"]),
          "KiCad layout 固定器件数量必须小于 PCB 封装数量")
    root = parse(board.read_bytes().decode("utf-8"))
    net_table = {item.value(1): item.value(2) for item in root.children("net")
                 if len(item.items) == 3 and item.value(1).isdigit()}
    references = [next((prop.value(2) for prop in item.children("property") if prop.value() == "Reference"),
                       next((text.value(2) for text in item.children("fp_text") if text.value() == "reference"), None))
                  for item in root.children("footprint")]
    _need(len(references) == footprint_count and len(references) == len(set(references)) and
          all(isinstance(ref, str) and ref for ref in references), "KiCad layout 源板封装位号/计数无效")
    _need(set(plan["options"]["fixed_references"]) < set(references), "KiCad layout 固定位号缺失或没有剩余可优化器件")
    _need(all(endpoint["reference"] in references for intent in plan["options"].get("route_intents", [])
              for endpoint in (intent["source"], intent["target"])),
          "KiCad route intent 引用了源板不存在的位号")
    for intent in plan["options"].get("route_intents", []):
        for endpoint in (intent["source"], intent["target"]):
            footprint = next(item for item in root.children("footprint")
                             if next((prop.value(2) for prop in item.children("property")
                                      if prop.value() == "Reference"),
                                     next((text.value(2) for text in item.children("fp_text")
                                           if text.value() == "reference"), None)) == endpoint["reference"])
            pad = next((item for item in footprint.children("pad") if item.value() == endpoint["pad"]), None)
            _need(pad is not None and len(pad.children("uuid") + pad.children("tstamp")) == 1 and
                  (pad.children("uuid") + pad.children("tstamp"))[0].value() == endpoint["pad_kiid"],
                  f"KiCad route intent pad KIID/number 与源板不匹配：{endpoint['reference']}.{endpoint['pad']}")
            pad_net = pad.children("net")
            actual_net = (net_table.get(pad_net[0].value(1)) if len(pad_net) == 1 and
                          len(pad_net[0].items) == 3 else None)
            _need(actual_net == intent["net"],
                  f"KiCad route intent 网络与源板焊盘网络不匹配：{endpoint['reference']}.{endpoint['pad']}")
    _need(isinstance(plan["limitations"], list) and plan["limitations"] and
          all(isinstance(item, str) and item for item in plan["limitations"]), "KiCad layout 缺少 limitations")
    _need(isinstance(plan["request"], str) and plan["request"], "KiCad layout 缺少 request")
    digest = hashlib.sha256(json.dumps(plan, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
    return {"valid": True, "plan_path": str(path), "plan_sha256": digest, "target": target,
            "decision_context": plan.get("decision_context"),
            "options": plan["options"], "footprint_count": footprint_count, "writes_original": False,
            "writes_editor": False, "limitations": plan["limitations"]}


def prepare_candidate(plan_path, kicad_cli, kicad_python):
    review = review_plan(plan_path)
    plan = read_json(Path(review["plan_path"]))
    target = plan["target"]
    project, schematic, board = _project_paths(target["project"], target["schematic"], target["board"])
    cli, python = Path(kicad_cli).resolve(strict=True), Path(kicad_python).resolve(strict=True)
    _need(cli.is_file() and python.is_file(), "KiCad layout CLI/Python 必须是文件")
    output = external(initialize() / "kicad-layout-candidates" / new_id("kicad-layout-candidate"))
    output.mkdir(parents=True, exist_ok=False)
    candidate_dir, baseline_dir = output / "candidate_project", output / "baseline_project"
    candidate_dir.mkdir()
    baseline_dir.mkdir()
    roles = {"project": project, "schematic": schematic, "board": board}
    _copy_inputs(project.parent, candidate_dir, roles)
    _copy_inputs(project.parent, baseline_dir, roles)
    candidate_board = candidate_dir / board.name
    write_new(output / "plan.json", plan)
    options_path = write_new(output / "layout-options.json", plan["options"])
    summary_path = output / "layout-summary.json"
    result = {"schema_version": 1, "kind": "kicad-existing-footprint-layout-candidate", "backend": "kicad",
              "created_at": now(), "plan_sha256": review["plan_sha256"], "candidate_board": str(candidate_board),
              "decision_context": plan.get("decision_context"),
              "writes_original": False, "writes_editor": False, "limitations": plan["limitations"],
              "engineering_validation": "candidate-footprint-pad-net-identity-and-drc-delta-only"}
    try:
        worker = Path(__file__).with_name("kicad_layout_worker.py")
        result["implementation"] = {"worker_sha256": _sha256(worker),
                                     "solver_sha256": _sha256(Path(__file__).with_name("kicad_layout_solver.py"))}
        completed = subprocess.run([str(python), str(worker), "--board", str(candidate_board), "--options", str(options_path),
                                    "--summary", str(summary_path)], cwd=candidate_dir, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=300, check=False)
        _need(completed.returncode == 0, "KiCad layout worker 失败：" + (completed.stderr or completed.stdout)[-1800:])
        summary = read_json(summary_path)
        _need(summary.get("all_footprint_identities_and_pad_nets_preserved") is True and
              summary.get("fixed_footprints_preserved") is True, "KiCad layout 身份/固定器件验证未通过")
        for folder, item in ((baseline_dir, output / "before-drc.json"), (candidate_dir, output / "after-drc.json")):
            _run_cli(cli, ["pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity", "--output", item,
                           folder / board.name], folder)
        before, before_records = _violation_map(output / "before-drc.json")
        after, after_records = _violation_map(output / "after-drc.json")
        difference = _delta(before_records, after_records)
        regression = any(difference["added"].get(group) for group in ("violations", "schematic_parity"))
        regression |= len(after.get("unconnected_items", [])) > len(before.get("unconnected_items", []))
        route_metrics = summary.get("final_route_metrics", {})
        route_review = bool(route_metrics.get("route_intents"))
        route_conflicts = (route_metrics.get("crossings", 0) or route_metrics.get("overlaps", 0) or
                           route_metrics.get("bundle_inversions", 0) or route_metrics.get("obstructed_routes", 0))
        _need(review_plan(plan_path)["plan_sha256"] == review["plan_sha256"], "KiCad layout 输入在制备期间变化")
        status = ("candidate_layout_drc_review_required" if regression else
                  "candidate_layout_routeability_review_required" if route_review and route_conflicts else
                  "candidate_layout_requires_detailed_routing" if route_review else
                  "candidate_layout_no_new_drc_errors")
        result.update(status=status,
                      layout={key: value for key, value in summary.items() if key not in {"before", "after", "placements"}},
                      routeability={"metrics": route_metrics, "proxy_only": True,
                                    "requires_detailed_routing": route_review,
                                    "route_intents_sha256": hashlib.sha256(json.dumps(
                                        plan["options"].get("route_intents", []), ensure_ascii=False,
                                        sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()},
                      drc={"before": before, "after": after, "difference": difference},
                      unconnected_before=len(before.get("unconnected_items", [])),
                      unconnected_after=len(after.get("unconnected_items", [])),
                      candidate_board_sha256=_sha256(candidate_board))
    except Exception as exc:
        result.update(status="failed", failure=f"{type(exc).__name__}: {exc}")
    result["artifacts"] = [{"file": item.relative_to(output).as_posix(), "sha256": _sha256(item)}
                           for item in sorted(output.rglob("*")) if item.is_file()]
    manifest = write_new(output / "manifest.json", result)
    return {**result, "manifest_path": str(manifest), "manifest_sha256": _sha256(manifest)}
