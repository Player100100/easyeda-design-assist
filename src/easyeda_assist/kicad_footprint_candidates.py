"""Isolated PCB footprint-placement candidates sourced from a schematic netlist."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

from .kicad_capture import make_snapshot_source
from .kicad_plan_origin import check_origin, combine_origins
from .kicad_net_mapping import resolve_board_pad_nets
from .kicad_exports import (_copy_inputs, _project_inventory, _resolved_file, _sha256,
                            PROJECT_SUFFIX, SCHEMATIC_SUFFIX, BOARD_SUFFIX)
from .kicad_schematic import _symbols
from .kicad_sexpr import parse
from .storage import external, initialize, new_id, now, read_json, write_new

MAX_TOOL_SECONDS = 300
WORKER = Path(__file__).with_name("kicad_pcb_candidate_worker.py")
ALIAS_PATTERN = re.compile(r"[A-Za-z0-9_.+-]{1,128}\Z")
REFERENCE_PATTERN = re.compile(r"[A-Za-z]+[1-9][0-9]*\Z")


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _sha_bytes(content):
    return hashlib.sha256(content).hexdigest()


def _inventory(folder):
    return [{"path": path.relative_to(folder).as_posix(), "sha256": _sha256(path)}
            for path in _project_inventory(folder)]


def _parse_netlist(path):
    root = ET.parse(path).getroot()
    _need(root.tag == "export", "KiCad XML 网表根节点无效")
    components = {}
    for component in root.findall("./components/comp"):
        reference = component.get("ref")
        _need(isinstance(reference, str) and reference and reference not in components,
              "KiCad 网表位号缺失或重复")
        components[reference] = {
            "reference": reference,
            "value": component.findtext("value", ""),
            "footprint": component.findtext("footprint", ""),
            "datasheet": component.findtext("datasheet", ""),
            "pins": {},
        }
    for net in root.findall("./nets/net"):
        name = net.get("name", "")
        for node in net.findall("node"):
            ref, pin = node.get("ref"), node.get("pin")
            _need(ref in components and isinstance(pin, str) and pin, "网表含无效的器件/引脚映射")
            target = components[ref]["pins"]
            _need(pin not in target, f"引脚 {ref}.{pin} 被分配到多个网络")
            target[pin] = name or None
    return components


def _project_paths(project, schematic, board):
    project = _resolved_file(project, PROJECT_SUFFIX, "KiCad 工程")
    schematic = _resolved_file(schematic, SCHEMATIC_SUFFIX, "KiCad 原理图")
    board = _resolved_file(board, BOARD_SUFFIX, "KiCad PCB")
    files = (project, schematic, board)
    _need(len({path.parent for path in files}) == 1 and len({path.stem for path in files}) == 1,
          "KiCad 工程/原理图/PCB 必须同目录同主名")
    return project, schematic, board


def _target(plan):
    check_origin(plan)
    _need(isinstance(plan, dict) and plan.get("schema_version") == 1 and
          plan.get("kind") == "kicad-footprint-candidate-plan", "KiCad footprint plan 格式无效")
    target = plan.get("target")
    _need(isinstance(target, dict), "KiCad footprint plan 缺少 target")
    project, schematic, board = _project_paths(target.get("project"), target.get("schematic"), target.get("board"))
    _need(_inventory(project.parent) == target.get("project_inventory"), "源 KiCad 工程/库 inventory 已变化")
    for role, path in (("project", project), ("schematic", schematic), ("board", board)):
        _need(_sha256(path) == target.get(role + "_sha256"), f"源 KiCad {role} 文件已变化")
    library = plan.get("library")
    _need(isinstance(library, dict), "KiCad footprint plan 缺少 footprint library")
    _need(isinstance(library.get("nickname"), str) and ALIAS_PATTERN.fullmatch(library["nickname"]),
          "library nickname 无效")
    lib_dir = Path(library.get("path", "")).expanduser().resolve(strict=True)
    _need(lib_dir.is_dir() and lib_dir.suffix.casefold() == ".pretty", "library path 必须是 .pretty 文件夹")
    lib_name = library.get("footprint_name")
    _need(isinstance(lib_name, str) and re.fullmatch(r"[A-Za-z0-9_.+ -]{1,160}", lib_name), "footprint_name 无效")
    mod = (lib_dir / f"{lib_name}.kicad_mod").resolve(strict=True)
    _need(mod.parent == lib_dir and mod.is_file(), "KiCad footprint module 路径无效或越界")
    _need(_sha256(mod) == library.get("module_sha256"), "KiCad footprint .kicad_mod 已变化")
    snapshot_path = external(Path(target.get("snapshot_path", "")).expanduser().resolve(strict=True))
    source = make_snapshot_source(snapshot_path)
    _need(source["snapshot_sha256"] == target.get("snapshot_sha256"), "KiCad 磁盘快照已变化")
    _need(source["capture_state"] == "disk_files", "新增封装候选必须绑定 KiCad 磁盘态快照")
    return project, schematic, board, mod


def new_footprint_plan(snapshot_path, project, schematic, board, *, library_path, library_nickname,
                       footprint_name, reference, x_mm, y_mm, rotation_deg=0):
    project, schematic, board = _project_paths(project, schematic, board)
    snapshot_path = external(Path(snapshot_path).expanduser().resolve(strict=True))
    snapshot_source = make_snapshot_source(snapshot_path)
    _need(snapshot_source["capture_state"] == "disk_files", "KiCad footprint candidate 需要磁盘态快照")
    snapshot = read_json(snapshot_path)
    _need(snapshot["inputs"]["project"]["sha256"] == _sha256(project) and
          snapshot["inputs"]["schematic"]["sha256"] == _sha256(schematic) and
          snapshot["inputs"]["board"]["sha256"] == _sha256(board),
          "KiCad snapshot 的 project/schematic/board 与指定目标摘要不匹配")
    _need(isinstance(library_nickname, str) and ALIAS_PATTERN.fullmatch(library_nickname), "KiCad library nickname 无效")
    _need(isinstance(reference, str) and REFERENCE_PATTERN.fullmatch(reference), "KiCad reference 无效")
    _need(type(x_mm) in (str, int, float) and type(y_mm) in (str, int, float), "坐标必须是数值")
    try:
        x, y, rotation = float(x_mm), float(y_mm), float(rotation_deg)
    except (ValueError, TypeError) as exc:
        raise ValueError("位置/角度参数无效") from exc
    _need(all(abs(value) <= 10000 for value in (x, y, rotation)) and rotation == rotation % 360,
          "位置超限或角度须在 [0,360) 范围内")
    lib_dir = Path(library_path).expanduser().resolve(strict=True)
    _need(lib_dir.is_dir() and lib_dir.suffix.casefold() == ".pretty", "library_path 必须指向 .pretty 文件夹")
    mod = (lib_dir / f"{footprint_name}.kicad_mod").resolve(strict=True)
    _need(mod.parent == lib_dir and mod.is_file(), "library 中找不到 footprint .kicad_mod")
    source = schematic.read_bytes().decode("utf-8")
    root = parse(source)
    symbol = _symbols(root)
    _need(reference in symbol, f"位号 {reference} 不在绑定原理图中")
    symbol_node = symbol[reference]
    properties = {child.value(): child.value(2) for child in symbol_node.children("property")}
    expected_fp = f"{library_nickname}:{footprint_name}"
    _need(properties.get("Footprint") == expected_fp,
          f"原理图 {reference} 的 Footprint 必须精确等于 {expected_fp!r}，当前为 {properties.get('Footprint')!r}")
    _need(not any(item.get("reference") == reference for item in snapshot.get("board", {}).get("footprints", [])),
          f"位号 {reference} 已在目标 PCB 中；此入口只放置尚缺失的原理图器件")
    netlist_record = next((item for item in snapshot_source["artifact_hashes"]
                           if item["file"] == "netlist.xml"), None)
    _need(netlist_record is not None, "磁盘快照缺少网表")
    netlist_path = snapshot_path.parent / netlist_record["file"]
    _need(_sha256(netlist_path) == netlist_record["sha256"], "snapshot netlist SHA256 无效")
    components = _parse_netlist(netlist_path)
    _need(reference in components, f"位号 {reference} 不在 KiCad CLI 网表中")
    _need(components[reference]["footprint"] == expected_fp, "CLI 网表 footprint 属性与原理图属性不一致")
    _need(bool(components[reference]["pins"]), "位号在网表中没有连接的引脚；拒绝空 footprint mapping")
    module = parse(mod.read_bytes().decode("utf-8"))
    _need(module.kind in {"footprint", "module"}, "KiCad .kicad_mod 根节点无效")
    pad_numbers = [node.value(1) for node in module.children("pad")]
    _need(bool(pad_numbers) and len(set(pad_numbers)) == len(pad_numbers),
          "KiCad footprint 没有可唯一映射的 pad number")
    _need(set(components[reference]["pins"]) <= set(pad_numbers),
          "原理图网表含未映射到 footprint 的引脚编号")
    pad_nets = {number: components[reference]["pins"].get(number) for number in pad_numbers}
    board_pad_nets, mapping = resolve_board_pad_nets(board.read_bytes().decode("utf-8"), source, components, pad_nets)
    plan = {
        "schema_version": 1,
        "kind": "kicad-footprint-candidate-plan",
        "id": new_id("kicad-fp-plan"),
        "created_at": now(),
        "request": f"在隔离 PCB candidate 中放置原理图已有器件 {reference}",
        "target": {
            "snapshot_path": str(snapshot_path),
            "snapshot_sha256": snapshot_source["snapshot_sha256"],
            "project": str(project), "project_sha256": _sha256(project),
            "schematic": str(schematic), "schematic_sha256": _sha256(schematic),
            "board": str(board), "board_sha256": _sha256(board),
            "project_inventory": _inventory(project.parent),
            "kicad_version": snapshot.get("kicad_version"),
        },
        "library": {"path": str(lib_dir), "nickname": library_nickname,
                    "footprint_name": footprint_name, "module_sha256": _sha256(mod)},
        "placement": {"reference": reference, "value": components[reference]["value"],
                      "symbol_uuid": symbol_node.one("uuid").value(),
                      "position_mm": {"x": x, "y": y}, "rotation_deg": rotation,
                      "side": "F.Cu", "pad_nets": pad_nets},
        "limitations": ["仅生成与源项目隔离的 PCB candidate，不写当前编辑器或原工程。",
                        "从绑定原理图 netlist 映射 pad number → net，要求原理图 Footprint 与指定库身份完全匹配。",
                        "先期只支持正面 F.Cu，且要求原理图引脚号与 footprint pad number 完全匹配。",
                        "已有 zone 时新增封装后重填全板铜区；原理图/PCB 自动网名不同须有完整旧焊盘/符号 UUID 证明映射。",
                        "DRC/原理图差分及焊盘回读不替代布局、热、回流、电气设计和制造审核。"],
    }
    if mapping is not None:
        plan["board_net_mapping"] = mapping
        plan["placement"]["board_pad_nets"] = board_pad_nets
    result = write_new(initialize() / "kicad-footprint-plans" / plan["id"] / "plan.json", plan)
    _target(plan)
    return result


def review_footprint_plan(plan_path):
    path = external(Path(plan_path).expanduser().resolve(strict=True))
    plan = read_json(path)
    project, schematic, board, mod = _target(plan)
    _need(set(plan) - {"decision_context", "board_net_mapping"} == {"schema_version", "kind", "id", "created_at", "request", "target", "library",
                        "placement", "limitations"}, "footprint plan 字段不符合固定契约")
    _need(isinstance(plan.get("id"), str) and plan["id"].strip() and
          isinstance(plan.get("request"), str) and plan["request"].strip(), "footprint plan ID/request 无效")
    placement = plan.get("placement")
    _need(isinstance(placement, dict), "footprint candidate placement 无效")
    ref = placement.get("reference")
    _need(isinstance(ref, str) and REFERENCE_PATTERN.fullmatch(ref), "reference 无效")
    _need(placement.get("side") == "F.Cu", "首期 candidate 只开放 F.Cu 面封装放置")
    _need(isinstance(placement.get("symbol_uuid"), str) and placement["symbol_uuid"], "原理图 UUID 无效")
    _need(isinstance(placement.get("value"), str) and isinstance(placement.get("pad_nets"), dict) and
          placement["pad_nets"] and all(isinstance(key, str) and
          (value is None or isinstance(value, str)) for key, value in placement["pad_nets"].items()),
          "器件值或 pad→net 映射无效")
    point = placement.get("position_mm")
    _need(isinstance(point, dict) and set(point) == {"x", "y"}, "position_mm 无效")
    try:
        x, y, rotation = float(point["x"]), float(point["y"]), float(placement["rotation_deg"])
    except (TypeError, ValueError, KeyError) as exc:
        raise ValueError("位置/角度参数无效") from exc
    _need(abs(x) <= 10000 and abs(y) <= 10000 and rotation == rotation % 360,
          "位置超限或角度须在 [0,360) 范围内")
    _need(isinstance(plan.get("library"), dict) and
          ALIAS_PATTERN.fullmatch(str(plan["library"].get("nickname", ""))), "library nickname 无效")
    source = schematic.read_bytes().decode("utf-8")
    root = parse(source)
    symbols = _symbols(root)
    _need(ref in symbols and symbols[ref].one("uuid").value() == placement["symbol_uuid"],
          "原理图 symbol reference/UUID 与 plan 不一致")
    symbol_props = {child.value(): child.value(2) for child in symbols[ref].children("property")}
    expected_fp = f"{plan['library']['nickname']}:{plan['library']['footprint_name']}"
    _need(symbol_props.get("Footprint") == expected_fp, "原理图 Footprint 属性与候选 library 身份不匹配")
    snapshot_path = Path(plan["target"]["snapshot_path"])
    snapshot_source = make_snapshot_source(snapshot_path)
    snapshot = read_json(snapshot_path)
    _need(not any(item.get("reference") == ref for item in snapshot.get("board", {}).get("footprints", [])),
          f"位号 {ref} 已在绑定 PCB 快照中，拒绝候选重复放置")
    record = next((item for item in snapshot_source["artifact_hashes"] if item.get("file") == "netlist.xml"), None)
    _need(record is not None, "绑定 snapshot 缺少网表")
    components = _parse_netlist(snapshot_path.parent / record["file"])
    _need(ref in components and components[ref]["value"] == placement["value"] and
          components[ref]["footprint"] == expected_fp, "candidate reference/value/library 与绑定网表不符")
    module = parse(Path(plan["library"]["path"], plan["library"]["footprint_name"] + ".kicad_mod")
                   .read_bytes().decode("utf-8"))
    pad_numbers = [node.value(1) for node in module.children("pad")]
    expected_pads = {number: components[ref]["pins"].get(number) for number in pad_numbers}
    _need(placement["pad_nets"] == expected_pads, "candidate pad→net 图与绑定 CLI 网表/footprint 不一致")
    resolved, mapping = resolve_board_pad_nets(board.read_bytes().decode("utf-8"), source, components, expected_pads)
    _need(plan.get("board_net_mapping") == mapping and placement.get("board_pad_nets", placement["pad_nets"]) == resolved,
          "candidate PCB 网络映射或完整旧 pad witness 与当前绑定基线不一致")
    _need("operations" not in plan and "script" not in plan, "footprint plan 不接受任意 operation/script")
    _need(isinstance(placement.get("pad_nets"), dict) and placement["pad_nets"], "pad_nets 必须是显式网表映射")
    digest = _sha_bytes(json.dumps(plan, ensure_ascii=False, sort_keys=True,
                                   separators=(",", ":"), allow_nan=False).encode("utf-8"))
    return {"valid": True, "kind": plan["kind"], "plan_path": str(path), "plan_sha256": digest,
            "decision_context": plan.get("decision_context"),
            "target": {"project": str(project), "schematic": str(schematic), "board": str(board)},
            "library": plan["library"], "placement": placement,
            "board_net_mapping": mapping,
            "writes_original": False, "writes_editor": False, "dispatch_available": True,
            "limitations": plan["limitations"]}


def _run_cli(cli, args, cwd):
    try:
        completed = subprocess.run([str(cli), *map(str, args)], cwd=cwd, capture_output=True,
                                   text=True, encoding="utf-8", errors="replace",
                                   timeout=MAX_TOOL_SECONDS, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("KiCad CLI DRC candidate 超时") from exc
    if completed.returncode:
        raise ValueError(f"KiCad CLI 返回 {completed.returncode}: {(completed.stderr or completed.stdout)[-2000:]}")


def _violation_map(path):
    report = read_json(path)
    records = {}
    for group in ("violations", "unconnected_items", "schematic_parity"):
        entries = report.get(group, [])
        records[group] = Counter(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                                 for item in entries)
    return report, records


def _delta(before, after):
    added, removed = {}, {}
    for key in before.keys() | after.keys():
        a, b = before.get(key, Counter()), after.get(key, Counter())
        added[key] = [{"finding": json.loads(item), "count": count}
                      for item, count in sorted((b - a).items())]
        removed[key] = [{"finding": json.loads(item), "count": count}
                        for item, count in sorted((a - b).items())]
    return {"added": added, "removed": removed}


def _restore_project_settings(project, candidate_work, output):
    """SaveBoard may migrate .kicad_pro; retain it as evidence, not a CAD edit."""
    candidate = candidate_work / project.name
    original = project.read_bytes()
    migrated = candidate.read_bytes()
    if migrated == original:
        return False
    archive = output / "tool-migrated-project.kicad_pro"
    with archive.open("xb") as stream:
        stream.write(migrated)
    candidate.write_bytes(original)
    _need(candidate.read_bytes() == original, "恢复源工程规则/设置字节失败")
    return True


def prepare_footprint_candidate(plan_path, kicad_cli, kicad_python):
    review = review_footprint_plan(plan_path)
    plan = read_json(Path(review["plan_path"]))
    project, schematic, board, module = _target(plan)
    cli = Path(kicad_cli).expanduser().resolve(strict=True)
    python = Path(kicad_python).expanduser().resolve(strict=True)
    _need(cli.is_file() and python.is_file(), "KiCad CLI/Python 必须是文件")
    output = external(initialize() / "kicad-footprint-candidates" / new_id("kicad-fp-candidate"))
    output.mkdir(parents=True, exist_ok=False)
    candidate_work = output / "candidate_project"
    baseline_work = output / "baseline_project"
    candidate_work.mkdir()
    baseline_work.mkdir()
    roles = {"project": project, "schematic": schematic, "board": board}
    _copy_inputs(project.parent, candidate_work, roles)
    _copy_inputs(project.parent, baseline_work, roles)
    copy_board = candidate_work / board.name
    placement = plan["placement"]
    library = plan["library"]
    expected_board_nets = placement.get("board_pad_nets", placement["pad_nets"])
    net_json = write_new(output / "pad-nets.json", expected_board_nets)
    summary_path = output / "footprint-readback.json"
    worker_result = subprocess.run([
        str(python), str(WORKER), "--board", str(copy_board),
        "--library", library["path"], "--nickname", library["nickname"],
        "--footprint", library["footprint_name"], "--reference", placement["reference"],
        "--value", placement["value"], "--symbol-uuid", placement["symbol_uuid"],
        "--x-mm", str(placement["position_mm"]["x"]), "--y-mm", str(placement["position_mm"]["y"]),
        "--rotation", str(placement["rotation_deg"]), "--pad-nets", str(net_json), "--summary", str(summary_path),
    ], cwd=candidate_work, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=MAX_TOOL_SECONDS, check=False)
    if worker_result.returncode:
        raise ValueError(f"KiCad pcbnew footprint candidate 失败：{(worker_result.stderr or worker_result.stdout)[-1800:]}")
    settings_restored = _restore_project_settings(project, candidate_work, output)
    readback = read_json(summary_path)
    if readback.get("pad_nets") != expected_board_nets:
        raise ValueError("新增封装焊盘网络映射与绑定原理图网表不一致")
    readback["schematic_pad_nets"] = placement["pad_nets"]
    baseline_report, candidate_report = output / "before-drc.json", output / "after-drc.json"
    _run_cli(cli, ["pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity",
                   "--output", baseline_report, baseline_work / board.name], baseline_work)
    _run_cli(cli, ["pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity",
                   "--output", candidate_report, copy_board], candidate_work)
    baseline_original, baseline_counts = _violation_map(baseline_report)
    candidate, candidate_counts = _violation_map(candidate_report)
    difference = _delta(baseline_counts, candidate_counts)
    errors_added = [record for record in difference["added"]["violations"]
                    if record["finding"].get("severity") == "error"]
    regressions = any(difference["added"].get(group) for group in ("violations", "unconnected_items", "schematic_parity"))
    status = "candidate_placed_drc_review_required" if regressions else "candidate_placed_no_new_drc_errors"
    _target(plan)
    _need(review_footprint_plan(plan_path)["plan_sha256"] == review["plan_sha256"],
          "footprint plan 在 candidate 期间变化")
    _need(_sha256(candidate_work / project.name) == plan["target"]["project_sha256"],
          "候选 DRC 改变了源工程规则/设置")
    result = {"schema_version": 1, "kind": "kicad-footprint-candidate", "backend": "kicad",
              "created_at": now(), "status": status,
              "plan_sha256": review["plan_sha256"], "plan_path": review["plan_path"],
              "decision_context": plan.get("decision_context"),
              "board_net_mapping": plan.get("board_net_mapping"),
              "candidate_board": str(copy_board), "candidate_board_sha256": _sha256(copy_board),
              "readback": readback, "drc": {"before": baseline_original,
                                              "after": candidate, "difference": difference},
              "zones_refilled": readback.get("zones_refilled", False),
              "tool_project_migration_archived": settings_restored,
              "project_settings_preserved": True,
              "errors_added": errors_added,
              "writes_original": False, "writes_editor": False,
              "engineering_validation": "candidate-net-and-drc-delta-only",
              "limitations": plan["limitations"]}
    write_new(output / "plan.json", plan)
    result["artifacts"] = [{"file": item.relative_to(output).as_posix(), "sha256": _sha256(item)}
                           for item in sorted(output.rglob("*")) if item.is_file()]
    manifest = write_new(output / "manifest.json", result)
    return {**result, "manifest_path": str(manifest), "manifest_sha256": _sha256(manifest)}


def new_footprint_batch_plan(plan_paths):
    """Bind several independently reviewed placements to one isolated-board batch."""
    paths = [external(Path(value).expanduser().resolve(strict=True)) for value in plan_paths]
    _need(len(paths) >= 2, "批量封装计划至少需要两个单器件计划")
    _need(len(paths) == len(set(paths)), "批量封装计划不能重复引用同一计划")
    reviews = [review_footprint_plan(path) for path in paths]
    targets = [item["target"] for item in reviews]
    _need(all(item == targets[0] for item in targets[1:]),
          "批量封装计划必须绑定相同 project/schematic/board/snapshot")
    references = [item["placement"]["reference"] for item in reviews]
    _need(len(references) == len(set(references)), "批量封装计划不能重复放置同一位号")
    entries = [{"plan_path": str(path), "plan_sha256": _sha256(path)} for path in paths]
    plan = {
        "schema_version": 1,
        "kind": "kicad-footprint-batch-candidate-plan",
        "id": new_id("kicad-fp-batch-plan"),
        "created_at": now(),
        "request": f"在隔离 PCB candidate 中批量放置 {len(entries)} 个原理图器件",
        "target": targets[0],
        "entries": entries,
        "limitations": ["每个条目引用一个独立核验的缺失封装计划；全部计划必须绑定同一源工程与快照。",
                        "只在隔离副本执行，要求用户逐项提供精确位置；不自动布局、不写入原工程或编辑器。",
                        "候选按批次统一回读并运行前后 DRC；DRC/焊盘映射不代替视觉、机械和工程审核。"],
    }
    context = combine_origins(plan, [read_json(path) for path in paths])
    if context is not None:
        plan["decision_context"] = context
    result = write_new(initialize() / "kicad-footprint-batch-plans" / plan["id"] / "plan.json", plan)
    review_footprint_batch_plan(result)
    return result


def new_footprint_autoplace_plan(batch_plan_path, *, grid_mm=2.54, edge_margin_mm=2.0,
                                 footprint_clearance_mm=1.0, rotations_deg=(0, 90, 180, 270)):
    batch_path = external(Path(batch_plan_path).expanduser().resolve(strict=True))
    batch_review = review_footprint_batch_plan(batch_path)
    values = (grid_mm, edge_margin_mm, footprint_clearance_mm)
    _need(all(type(value) in (int, float) and math.isfinite(float(value)) for value in values),
          "KiCad autoplace 参数必须为有限数值")
    _need(0.5 <= float(grid_mm) <= 10 and 0 <= float(edge_margin_mm) <= 20 and
          0 <= float(footprint_clearance_mm) <= 10, "KiCad autoplace 网格/边距/间距超出范围")
    rotations = list(rotations_deg)
    _need(rotations and len(rotations) == len(set(rotations)) and
          all(type(angle) is int and angle in {0, 90, 180, 270} for angle in rotations),
          "KiCad autoplace 旋转候选仅接受不重复的 0/90/180/270 度")
    plan = {"schema_version": 1, "kind": "kicad-footprint-autoplace-plan",
            "id": new_id("kicad-fp-autoplace-plan"), "created_at": now(),
            "batch_plan_path": str(batch_path), "batch_plan_sha256": batch_review["plan_sha256"],
            "options": {"grid_mm": float(grid_mm), "edge_margin_mm": float(edge_margin_mm),
                        "footprint_clearance_mm": float(footprint_clearance_mm),
                        "rotations_deg": rotations},
            "limitations": ["按 KiCad 板框包围盒和现有 footprint bounding boxes 做确定性网格搜索。",
                            "目标仅最小化新增焊盘到同网现有焊盘/轨迹端点的最近距离，并避免 footprint 包围盒重叠。",
                            "实际板边轮廓、铜箔间距、器件方向/机械/热/装配约束仍由 KiCad DRC 和人工工程审核；不宣称全局最优。",
                            "只生成隔离 PCB candidate，不写原工程或编辑器；不会移动已有封装。"]}
    context = combine_origins(plan, [read_json(batch_path)])
    if context is not None:
        plan["decision_context"] = context
    path = write_new(initialize() / "kicad-footprint-autoplace-plans" / plan["id"] / "plan.json", plan)
    review_footprint_autoplace_plan(path)
    return path


def review_footprint_autoplace_plan(plan_path):
    path = external(Path(plan_path).expanduser().resolve(strict=True))
    plan = read_json(path)
    check_origin(plan)
    _need(isinstance(plan, dict) and plan.get("schema_version") == 1 and
          plan.get("kind") == "kicad-footprint-autoplace-plan", "KiCad autoplace plan 格式无效")
    _need(set(plan) - {"decision_context"} == {"schema_version", "kind", "id", "created_at", "batch_plan_path",
                        "batch_plan_sha256", "options", "limitations"},
          "KiCad autoplace plan 字段不符合固定契约")
    batch_path = external(Path(plan["batch_plan_path"]).expanduser().resolve(strict=True))
    batch_review = review_footprint_batch_plan(batch_path)
    context = combine_origins(plan, [read_json(batch_path)])
    _need(context == plan.get("decision_context"), "autoplace plan 不得丢失 batch 的共享决策来源")
    _need(batch_review["plan_sha256"] == plan["batch_plan_sha256"], "autoplace batch plan SHA256 已变化")
    options = plan.get("options")
    _need(isinstance(options, dict) and set(options) == {
        "grid_mm", "edge_margin_mm", "footprint_clearance_mm", "rotations_deg"},
        "KiCad autoplace options 格式无效")
    for key, low, high in (("grid_mm", 0.5, 10), ("edge_margin_mm", 0, 20),
                           ("footprint_clearance_mm", 0, 10)):
        value = options.get(key)
        _need(type(value) in (int, float) and math.isfinite(float(value)) and low <= value <= high,
              f"KiCad autoplace {key} 超出范围")
    rotations = options.get("rotations_deg")
    _need(isinstance(rotations, list) and rotations and len(rotations) == len(set(rotations)) and
          all(type(angle) is int and angle in {0, 90, 180, 270} for angle in rotations),
          "KiCad autoplace rotations 无效")
    _need(isinstance(plan.get("limitations"), list) and plan["limitations"] and
          all(isinstance(item, str) and item.strip() for item in plan["limitations"]),
          "KiCad autoplace limitations 无效")
    digest = _sha_bytes(json.dumps(plan, ensure_ascii=False, sort_keys=True,
                                   separators=(",", ":"), allow_nan=False).encode("utf-8"))
    return {"valid": True, "kind": plan["kind"], "plan_path": str(path), "plan_sha256": digest,
            "decision_context": plan.get("decision_context"),
            "batch_plan_path": str(batch_path), "batch_plan_sha256": batch_review["plan_sha256"],
            "target": batch_review["target"], "placement_count": len(batch_review["placements"]),
            "options": options, "writes_original": False, "writes_editor": False,
            "dispatch_available": True, "limitations": plan["limitations"]}


def review_footprint_batch_plan(plan_path):
    path = external(Path(plan_path).expanduser().resolve(strict=True))
    plan = read_json(path)
    check_origin(plan)
    _need(isinstance(plan, dict) and plan.get("schema_version") == 1 and
          plan.get("kind") == "kicad-footprint-batch-candidate-plan",
          "KiCad footprint batch plan 格式无效")
    _need(set(plan) - {"decision_context"} == {"schema_version", "kind", "id", "created_at", "request", "target", "entries", "limitations"},
          "footprint batch plan 字段不符合固定契约")
    _need(isinstance(plan["id"], str) and plan["id"].strip() and
          isinstance(plan["request"], str) and plan["request"].strip(), "footprint batch ID/request 无效")
    entries = plan["entries"]
    _need(isinstance(entries, list) and len(entries) >= 2, "footprint batch 至少需要两个条目")
    references, reviewed = set(), []
    for entry in entries:
        _need(isinstance(entry, dict) and set(entry) == {"plan_path", "plan_sha256"},
              "footprint batch 条目格式无效")
        source_path = external(Path(entry["plan_path"]).expanduser().resolve(strict=True))
        _need(_sha256(source_path) == entry["plan_sha256"], "批量计划引用的单器件计划已变化")
        item = review_footprint_plan(source_path)
        _need(item["target"] == plan["target"], "批量计划中的单器件目标与批次目标不一致")
        reference = item["placement"]["reference"]
        _need(reference not in references, f"批量计划重复位号 {reference}")
        references.add(reference)
        reviewed.append({"plan_path": str(source_path), "plan_sha256": entry["plan_sha256"],
                         "library": item["library"], "placement": item["placement"]})
    context = combine_origins(plan, [read_json(Path(item["plan_path"])) for item in reviewed])
    _need(context == plan.get("decision_context"), "footprint batch 不得丢失子计划的共享决策来源")
    _need(isinstance(plan.get("limitations"), list) and plan["limitations"] and
          all(isinstance(value, str) and value.strip() for value in plan["limitations"]),
          "footprint batch limitations 无效")
    digest = _sha_bytes(json.dumps(plan, ensure_ascii=False, sort_keys=True,
                                   separators=(",", ":"), allow_nan=False).encode("utf-8"))
    return {"valid": True, "kind": plan["kind"], "plan_path": str(path), "plan_sha256": digest,
            "decision_context": plan.get("decision_context"),
            "target": plan["target"], "placements": reviewed,
            "writes_original": False, "writes_editor": False, "dispatch_available": True,
            "limitations": plan["limitations"]}


def prepare_footprint_batch_candidate(plan_path, kicad_cli, kicad_python, *, auto_options=None,
                                     plan_sha256_override=None, plan_path_override=None,
                                     auto_limitations=None):
    review = review_footprint_batch_plan(plan_path)
    plan = read_json(Path(review["plan_path"]))
    # Re-review the referenced plans immediately before copying and executing.
    review = review_footprint_batch_plan(plan_path)
    first_plan = read_json(Path(review["placements"][0]["plan_path"]))
    project, schematic, board, _ = _target(first_plan)
    cli = Path(kicad_cli).expanduser().resolve(strict=True)
    python = Path(kicad_python).expanduser().resolve(strict=True)
    _need(cli.is_file() and python.is_file(), "KiCad CLI/Python 必须是文件")
    output = external(initialize() / "kicad-footprint-candidates" / new_id("kicad-fp-batch-candidate"))
    output.mkdir(parents=True, exist_ok=False)
    candidate_work, baseline_work = output / "candidate_project", output / "baseline_project"
    candidate_work.mkdir()
    baseline_work.mkdir()
    roles = {"project": project, "schematic": schematic, "board": board}
    _copy_inputs(project.parent, candidate_work, roles)
    _copy_inputs(project.parent, baseline_work, roles)
    copy_board = candidate_work / board.name
    placements_path = write_new(output / "placements.json", review["placements"])
    summary_path = output / "footprint-readback.json"
    worker = Path(__file__).with_name("kicad_pcb_batch_candidate_worker.py")
    worker_args = [str(python), str(worker), "--board", str(copy_board),
                   "--placements", str(placements_path), "--summary", str(summary_path)]
    auto_summary_path = None
    if auto_options is not None:
        options_path = write_new(output / "autoplace-options.json", auto_options)
        auto_summary_path = output / "autoplace-summary.json"
        worker_args.extend(("--placement-options", str(options_path),
                            "--auto-place-summary", str(auto_summary_path)))
    worker_result = subprocess.run(worker_args,
                                   cwd=candidate_work, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=MAX_TOOL_SECONDS, check=False)
    if worker_result.returncode:
        raise ValueError(f"KiCad pcbnew footprint batch candidate 失败：{(worker_result.stderr or worker_result.stdout)[-1800:]}")
    settings_restored = _restore_project_settings(project, candidate_work, output)
    readbacks = read_json(summary_path)
    _need(isinstance(readbacks, list) and len(readbacks) == len(review["placements"]),
          "批量新增封装回读数量不匹配")
    readback_by_ref = {item.get("reference"): item for item in readbacks if isinstance(item, dict)}
    _need(len(readback_by_ref) == len(readbacks), "批量封装回读位号重复或无效")
    for item in review["placements"]:
        observed = readback_by_ref.get(item["placement"]["reference"])
        _need(observed is not None and observed.get("pad_nets") == item["placement"].get("board_pad_nets", item["placement"]["pad_nets"]),
              f"{item['placement']['reference']} 的 pad→net 回读与绑定原理图网表不一致")
    baseline_report, candidate_report = output / "before-drc.json", output / "after-drc.json"
    _run_cli(cli, ["pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity",
                   "--output", baseline_report, baseline_work / board.name], baseline_work)
    _run_cli(cli, ["pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity",
                   "--output", candidate_report, copy_board], candidate_work)
    baseline_original, baseline_counts = _violation_map(baseline_report)
    candidate, candidate_counts = _violation_map(candidate_report)
    difference = _delta(baseline_counts, candidate_counts)
    errors_added = [record for record in difference["added"]["violations"]
                    if record["finding"].get("severity") == "error"]
    drc_regressions = (errors_added or difference["added"]["violations"] or
                       difference["added"]["unconnected_items"] or
                       difference["added"]["schematic_parity"])
    status = ("candidate_batch_placed_drc_review_required" if drc_regressions
              else "candidate_batch_placed_no_new_drc_errors")
    for item in review["placements"]:
        _target(read_json(Path(item["plan_path"])))
    _need(_sha256(candidate_work / project.name) == first_plan["target"]["project_sha256"],
          "候选 batch DRC 改变了源工程规则/设置")
    if plan_path_override:
        final_review = review_footprint_autoplace_plan(plan_path_override)
        _need(final_review["plan_sha256"] == plan_sha256_override, "autoplace plan 在 candidate 期间变化")
    else:
        _need(review_footprint_batch_plan(plan_path)["plan_sha256"] == review["plan_sha256"],
              "footprint batch plan 在 candidate 期间变化")
    result = {"schema_version": 1, "kind": "kicad-footprint-batch-candidate", "backend": "kicad",
              "created_at": now(), "status": status,
              "plan_sha256": plan_sha256_override or review["plan_sha256"],
              "plan_path": plan_path_override or review["plan_path"],
              "decision_context": read_json(Path(plan_path_override or review["plan_path"])).get("decision_context"),
              "batch_plan_sha256": review["plan_sha256"],
              "candidate_board": str(copy_board), "candidate_board_sha256": _sha256(copy_board),
              "readbacks": readbacks, "drc": {"before": baseline_original, "after": candidate,
                                                "difference": difference},
              "zones_refilled": all(item.get("zones_refilled", False) for item in readbacks),
              "tool_project_migration_archived": settings_restored,
              "project_settings_preserved": True,
              "board_net_mappings": [read_json(Path(item["plan_path"])).get("board_net_mapping")
                                     for item in review["placements"]],
              "errors_added": errors_added, "writes_original": False, "writes_editor": False,
              "engineering_validation": "candidate-pad-net-and-drc-delta-only",
              "limitations": plan["limitations"]}
    if auto_options is not None:
        result["placement_strategy"] = "automatic-net-anchor-grid-search"
        result["autoplace_plan_path"] = str(plan_path_override)
        result["autoplace"] = read_json(auto_summary_path)
        result["limitations"] = list(auto_limitations or []) + result["limitations"]
    write_new(output / "plan.json", read_json(Path(plan_path_override or review["plan_path"])))
    result["artifacts"] = [{"file": item.relative_to(output).as_posix(), "sha256": _sha256(item)}
                           for item in sorted(output.rglob("*")) if item.is_file()]
    manifest = write_new(output / "manifest.json", result)
    return {**result, "manifest_path": str(manifest), "manifest_sha256": _sha256(manifest)}


def prepare_footprint_autoplace_candidate(plan_path, kicad_cli, kicad_python):
    review = review_footprint_autoplace_plan(plan_path)
    plan = read_json(Path(review["plan_path"]))
    return prepare_footprint_batch_candidate(
        review["batch_plan_path"], kicad_cli, kicad_python,
        auto_options=plan["options"], plan_sha256_override=review["plan_sha256"],
        plan_path_override=review["plan_path"], auto_limitations=plan["limitations"])
