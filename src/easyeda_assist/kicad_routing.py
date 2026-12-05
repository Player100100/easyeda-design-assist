"""FreeRouting-backed, isolated KiCad autorouting candidates with DRC differencing."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess

from .kicad_capture import make_snapshot_source
from .kicad_plan_origin import check_origin
from .traceability import load_decision_evidence
from .kicad_exports import _copy_inputs, _project_inventory, _resolved_file, _sha256, PROJECT_SUFFIX, SCHEMATIC_SUFFIX, BOARD_SUFFIX
from .storage import external, initialize, new_id, now, read_json, write_new

MAX_SECONDS = 900
WORKER = Path(__file__).with_name("kicad_specctra_worker.py")


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _sha_bytes(value):
    return hashlib.sha256(value).hexdigest()


def _inventory(folder):
    return [{"path": item.relative_to(folder).as_posix(), "sha256": _sha256(item)}
            for item in _project_inventory(folder)]


def _unconnected_net_names(report):
    names = set()
    for index, item in enumerate(report.get("unconnected_items", [])):
        found = set()
        if isinstance(item, dict):
            for endpoint in item.get("items", []):
                description = endpoint.get("description", "") if isinstance(endpoint, dict) else ""
                found.update(re.findall(r"\[([^\]\r\n]+)\]", description))
        if len(found) != 1:
            raise ValueError(f"无法从第 {index + 1} 个 DRC 未连接项唯一识别网络；拒绝按网过滤路由")
        names.update(found)
    return names


def _snapshot_drc(snapshot_path, artifacts):
    record = next((item for item in artifacts if item.get("file") == "drc.json"), None)
    _need(record is not None, "KiCad snapshot 缺少可读的 drc.json artifact")
    path = snapshot_path.parent / record["file"]
    _need(_sha256(path) == record["sha256"], "KiCad DRC artifact SHA256 无效")
    return read_json(path)


def _scan_atom(source, index):
    while index < len(source) and source[index].isspace():
        index += 1
    if index >= len(source):
        return "", index
    if source[index] != '"':
        end = index
        while end < len(source) and not source[end].isspace() and source[end] not in "()":
            end += 1
        return source[index:end], end
    index += 1
    chars = []
    while index < len(source):
        char = source[index]
        index += 1
        if char == '"':
            return "".join(chars), index
        if char == "\\" and index < len(source):
            chars.append(source[index])
            index += 1
        else:
            chars.append(char)
    raise ValueError("Specctra DSN 含未闭合字符串")


def _matching_paren(source, start):
    depth, quoted, escaped = 0, False, False
    for index in range(start, len(source)):
        char = source[index]
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index + 1
    raise ValueError("Specctra DSN 括号不匹配")


def _node_head(source, start):
    kind, index = _scan_atom(source, start + 1)
    value, _ = _scan_atom(source, index)
    return kind, value


def _direct_nodes(source, start):
    end = _matching_paren(source, start)
    index = start + 1
    _, index = _scan_atom(source, index)
    nodes = []
    while index < end - 1:
        while index < end - 1 and source[index].isspace():
            index += 1
        if index >= end - 1:
            break
        if source[index] == "(":
            child_end = _matching_paren(source, index)
            nodes.append((index, child_end))
            index = child_end
        else:
            _, index = _scan_atom(source, index)
    return nodes


def filter_dsn_networks(source, selected_nets):
    """Remove unselected direct `(net ...)` entries while preserving all other DSN bytes."""
    selected = set(selected_nets)
    if not selected or any(not isinstance(item, str) or not item for item in selected):
        raise ValueError("DSN 网络过滤需要非空、非空名网络集合")
    # Specctra declares its quote character as a bare `"` atom in parser metadata.
    # Replace it with one same-width marker for scanning; all source offsets remain valid.
    scan_source = re.sub(r"(\(string_quote\s+)\"(?=\s*\))", r"\1_", source)
    root_start = next((index for index, char in enumerate(scan_source) if char == "("), None)
    if root_start is None or _node_head(scan_source, root_start)[0] != "pcb":
        raise ValueError("Specctra DSN 根节点不是 pcb")
    network = next((span for span in _direct_nodes(scan_source, root_start)
                    if _node_head(scan_source, span[0])[0] == "network"), None)
    if network is None:
        raise ValueError("Specctra DSN 缺少 network 节点")
    net_nodes = [(start, end, _node_head(scan_source, start)[1])
                 for start, end in _direct_nodes(scan_source, network[0])
                 if _node_head(scan_source, start)[0] == "net"]
    available = {name for _, _, name in net_nodes}
    if not selected <= available:
        raise ValueError("选定网络不在 KiCad 导出的 Specctra DSN 中：" + ", ".join(sorted(selected - available)))
    edits = [(start, end, "") for start, end, name in net_nodes if name not in selected]
    filtered = source
    for start, end, value in sorted(edits, reverse=True):
        filtered = filtered[:start] + value + filtered[end:]
    retained = {name for _, _, name in net_nodes if name in selected}
    if retained != selected:
        raise ValueError("Specctra DSN 过滤后网络集合与计划不一致")
    return filtered, {"selected_nets": sorted(selected), "network_definitions_before": len(net_nodes),
                      "network_definitions_after": len(retained), "network_definitions_removed": len(edits)}


def _project_target(project, schematic, board):
    project = _resolved_file(project, PROJECT_SUFFIX, "KiCad 工程")
    schematic = _resolved_file(schematic, SCHEMATIC_SUFFIX, "KiCad 原理图")
    board = _resolved_file(board, BOARD_SUFFIX, "KiCad PCB")
    _need(project.parent == schematic.parent == board.parent and
          project.stem.casefold() == schematic.stem.casefold() == board.stem.casefold(),
          "KiCad 工程、原理图和 PCB 必须同目录同主名")
    return project, schematic, board


def _validate_target(plan):
    check_origin(plan)
    _need(isinstance(plan, dict) and plan.get("schema_version") == 1 and
          plan.get("kind") == "kicad-autoroute-candidate-plan", "KiCad router plan 格式无效")
    _need(set(plan) - {"decision_context", "decision_evidence"} ==
          {"schema_version", "kind", "id", "created_at", "request", "target", "router", "routing", "limitations"},
          "KiCad router plan 字段不符合固定契约")
    target = plan["target"]
    project, schematic, board = _project_target(target.get("project"), target.get("schematic"), target.get("board"))
    _need(_inventory(project.parent) == target.get("project_inventory"), "router target 工程 inventory 已变化")
    for role, path in (("project", project), ("schematic", schematic), ("board", board)):
        _need(_sha256(path) == target.get(role + "_sha256"), f"router target {role} 源文件已变化")
    snapshot_path = external(Path(target["snapshot_path"]).expanduser().resolve(strict=True))
    snapshot_source = make_snapshot_source(snapshot_path)
    _need(snapshot_source["snapshot_sha256"] == target.get("snapshot_sha256"), "router snapshot 已变化")
    _need(snapshot_source["capture_state"] == "disk_files", "router candidate 只接收磁盘态工程快照")
    _need(snapshot_source["artifact_hashes"], "KiCad 快照缺少 artifact inventory")
    snapshot_record = read_json(snapshot_path)
    _need(snapshot_record.get("board", {}).get("drc", {}).get("unconnected_items") ==
          target.get("baseline_unconnected_items"), "snapshot DRC 的未连接项数量与计划不一致")
    router = plan["router"]
    router_path = Path(router.get("path", "")).expanduser().resolve(strict=True)
    _need(router_path.is_file() and router_path.suffix.casefold() == ".exe", "FreeRouting router 必须显式提供可执行文件")
    _need(_sha256(router_path) == router.get("sha256"), "FreeRouting 可执行文件 SHA256 已变化")
    routing = plan.get("routing")
    selected_nets = routing.get("selected_nets", []) if isinstance(routing, dict) else None
    _need(isinstance(routing, dict) and routing.get("scope") in {"all-unrouted-connections", "selected-nets"} and
          type(routing.get("max_passes")) is int and 1 <= routing["max_passes"] <= 100 and
          type(routing.get("threads")) is int and 1 <= routing["threads"] <= 64 and
          isinstance(selected_nets, list) and len(selected_nets) == len(set(selected_nets)) and
          all(isinstance(name, str) and name for name in selected_nets),
          "routing scope/pass/thread 参数无效")
    if routing["scope"] == "all-unrouted-connections":
        _need(not selected_nets, "all-unrouted-connections 不接受 selected_nets")
    else:
        _need(bool(selected_nets), "selected-nets 路由需要非空 selected_nets")
        drc_report = _snapshot_drc(snapshot_path, snapshot_source["artifact_hashes"])
        _need(set(selected_nets) <= _unconnected_net_names(drc_report),
              "selected_nets 必须全部来自快照中的未连接网络")
    return project, schematic, board, snapshot_path, router_path


def new_plan(snapshot_path, project, schematic, board, router, *, max_passes=10, threads=4, nets=None):
    project, schematic, board = _project_target(project, schematic, board)
    snapshot_path = external(Path(snapshot_path).expanduser().resolve(strict=True))
    snapshot_source = make_snapshot_source(snapshot_path)
    _need(snapshot_source["capture_state"] == "disk_files", "KiCad autoroute candidate 需要磁盘态快照")
    snapshot = read_json(snapshot_path)
    for role, path in (("project", project), ("schematic", schematic), ("board", board)):
        _need(snapshot.get("inputs", {}).get(role, {}).get("sha256") == _sha256(path),
              f"KiCad 快照与指定 {role} 文件不一致")
    drc = snapshot.get("board", {}).get("drc", {})
    _need(drc.get("unconnected_items", 0) > 0,
          "板上没有待连接项；不为已布通的板盲目运行 router optimization")
    router_path = Path(router).expanduser().resolve(strict=True)
    _need(router_path.is_file() and router_path.suffix.casefold() == ".exe", "router 必须是 FreeRouting CLI .exe")
    _need(type(max_passes) is int and 1 <= max_passes <= 100 and type(threads) is int and 1 <= threads <= 64,
          "FreeRouting pass/thread 参数超限")
    selected_nets = []
    scope = "all-unrouted-connections"
    if nets is not None:
        _need(isinstance(nets, list) and nets and len(nets) == len(set(nets)) and
              all(isinstance(name, str) and name for name in nets),
              "--net 必须是非空、不重复的未连接网络名")
        drc_report = _snapshot_drc(snapshot_path, snapshot_source["artifact_hashes"])
        available_nets = _unconnected_net_names(drc_report)
        _need(set(nets) <= available_nets,
              "指定网络不全在当前未连接项中：" + ", ".join(sorted(set(nets) - available_nets)))
        selected_nets = sorted(nets)
        scope = "selected-nets"
    target = {
        "snapshot_path": str(snapshot_path), "snapshot_sha256": snapshot_source["snapshot_sha256"],
        **{role: str(path) for role, path in (("project", project), ("schematic", schematic), ("board", board))},
        **{role + "_sha256": _sha256(path) for role, path in (("project", project), ("schematic", schematic), ("board", board))},
        "project_inventory": _inventory(project.parent),
        "baseline_unconnected_items": drc["unconnected_items"],
        "kicad_version": snapshot.get("kicad_version"),
    }
    plan = {"schema_version": 1, "kind": "kicad-autoroute-candidate-plan",
            "id": new_id("kicad-route-plan"), "created_at": now(),
            "request": ("在隔离 PCB candidate 中布通指定未连接网络：" + ", ".join(selected_nets)
                        if selected_nets else "在隔离 PCB candidate 中布通当前全部剩余连接"),
            "target": target,
            "router": {"name": "Freerouting", "version": "2.6.0",
                       "license": "GPL-3.0", "path": str(router_path), "sha256": _sha256(router_path)},
            "routing": {"scope": scope, "selected_nets": selected_nets,
                        "max_passes": max_passes, "threads": threads,
                        "refill_zones": "all-zones"},
            "limitations": ["输入先由 KiCad pcbnew 导出 Specctra DSN，Freerouting 2.6.0 生成 SES，再由 pcbnew 导入独立 candidate。",
                            ("只把 selected_nets 的 DSN network 定义交给 FreeRouting；必须保持其它既有网络走线几何不变。"
                             if selected_nets else "FreeRouting 会尝试整个工程的所有未完成连接，并可能优化/改动已有走线。"),
                            "导入后重填全板铜区并运行 DRC；候选中的新增 violations/warnings 必须逐项人工复核。",
                            "不写源工程或编辑器，不调用保存到原板，也不自动应用候选。",
                            "Freerouting 为 GPL-3.0 外部工具，本项目不捆绑；可执行文件路径和 SHA256 绑定到计划。"]}
    path = write_new(initialize() / "kicad-route-plans" / plan["id"] / "plan.json", plan)
    _validate_target(plan)
    return path


def review_plan(plan_path):
    path = external(Path(plan_path).expanduser().resolve(strict=True))
    plan = read_json(path)
    if plan.get("decision_evidence") is not None:
        records = plan["decision_evidence"]
        _need(isinstance(records, dict) and set(records) == {"project", "task"},
              "KiCad router decision_evidence 格式无效")
        from .kicad_apply import _records as _apply_records
        _apply_records(path.parent, [item for item in records.values() if item is not None])
        load_decision_evidence(plan.get("decision_context"), path.parent, records)
    project, schematic, board, snapshot, router = _validate_target(plan)
    _need(isinstance(plan.get("request"), str) and plan["request"].strip(), "router plan request 无效")
    return {"valid": True, "kind": plan["kind"], "plan_path": str(path),
            "decision_context": plan.get("decision_context"),
            "plan_sha256": _sha_bytes(json.dumps(plan, ensure_ascii=False, sort_keys=True,
                                                 separators=(",", ":"), allow_nan=False).encode("utf-8")),
            "target": {"project": str(project), "schematic": str(schematic), "board": str(board),
                       "snapshot": str(snapshot), "snapshot_sha256": plan["target"]["snapshot_sha256"]},
            "router": plan["router"], "routing": plan["routing"], "dispatch_available": True,
            "writes_original": False, "writes_editor": False, "limitations": plan["limitations"]}


def _worker(python, mode, board, output, *, dsn=None, ses=None, merge_nets=None):
    command = [str(python), str(WORKER), mode, "--board", str(board), "--summary", str(output)]
    if dsn is not None:
        command.extend(("--dsn", str(dsn)))
    if ses is not None:
        command.extend(("--ses", str(ses)))
    if merge_nets is not None:
        merge_path = output.parent / "selected-nets.json"
        merge_path.write_text(json.dumps(merge_nets, ensure_ascii=False) + "\n", encoding="utf-8")
        command.extend(("--merge-nets", str(merge_path)))
    try:
        completed = subprocess.run(command, cwd=board.parent, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=MAX_SECONDS, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"KiCad Specctra {mode} 超时") from exc
    if completed.returncode:
        raise ValueError(f"KiCad Specctra {mode} 失败：{(completed.stderr or completed.stdout)[-1800:]}")
    return read_json(output)


def _drc(cli, board, output):
    try:
        completed = subprocess.run([str(cli), "pcb", "drc", "--format", "json", "--severity-all",
                                    "--schematic-parity", "--output", str(output), str(board)],
                                   cwd=board.parent, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=MAX_SECONDS, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("KiCad candidate DRC 超时") from exc
    if completed.returncode:
        raise ValueError(f"KiCad candidate DRC 失败：{(completed.stderr or completed.stdout)[-1200:]}")
    return read_json(output)


def _records(report):
    return {key: Counter(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                         for item in report.get(key, []))
            for key in ("violations", "unconnected_items", "schematic_parity")}


def _restore_project_settings(project, candidate_work, output):
    """Keep pcbnew's project-file migration out of the candidate change set."""
    candidate = candidate_work / project.name
    original = project.read_bytes()
    migrated = candidate.read_bytes()
    if migrated == original:
        return False
    archive = output / "tool-migrated-project.kicad_pro"
    with archive.open("xb") as stream:
        stream.write(migrated)
    candidate.write_bytes(original)
    _need(candidate.read_bytes() == original,
          "恢复 router candidate 工程规则/设置字节失败")
    return True


def _diff(before, after):
    return {direction: {
        group: [{"finding": json.loads(item), "count": count}
                for item, count in sorted((right - left if direction == "added" else left - right).items())]
        for group, (left, right) in ((key, (before[key], after[key])) for key in before)}
        for direction in ("added", "removed")}


def _route_status(difference, unconnected_after, *, selected_nets=(), selected_nets_remaining=(),
                  net_parse_error=None, routing_verified=True):
    if (any(difference["added"].get(group) for group in
            ("violations", "unconnected_items", "schematic_parity")) or
            net_parse_error is not None or not routing_verified):
        return "candidate_requires_drc_review"
    if selected_nets:
        return ("candidate_requires_drc_review" if selected_nets_remaining else
                "candidate_selected_nets_routed_no_new_errors")
    return ("candidate_routed_no_new_errors" if unconnected_after == 0 else
            "candidate_requires_drc_review")


def prepare_candidate(plan_path, kicad_cli, kicad_python):
    review = review_plan(plan_path)
    plan = read_json(Path(review["plan_path"]))
    project, schematic, board, snapshot, router = _validate_target(plan)
    cli = Path(kicad_cli).expanduser().resolve(strict=True)
    python = Path(kicad_python).expanduser().resolve(strict=True)
    _need(cli.is_file() and python.is_file(), "KiCad CLI/Python 路径无效")
    output = external(initialize() / "kicad-route-candidates" / new_id("kicad-route-candidate"))
    output.mkdir(parents=True, exist_ok=False)
    candidate_dir, baseline_dir = output / "candidate_project", output / "baseline_project"
    candidate_dir.mkdir()
    baseline_dir.mkdir()
    roles = {"project": project, "schematic": schematic, "board": board}
    _copy_inputs(project.parent, candidate_dir, roles)
    _copy_inputs(project.parent, baseline_dir, roles)
    write_new(output / "plan.json", plan)
    candidate_board, baseline_board = candidate_dir / board.name, baseline_dir / board.name
    dsn_path = output / "board.dsn"
    before_summary = _worker(python, "export", candidate_board, output / "dsn-export.json", dsn=dsn_path)
    dsn_filter = None
    if plan["routing"].get("scope") == "selected-nets":
        full_dsn = output / "board-full.dsn"
        dsn_path.rename(full_dsn)
        filtered, dsn_filter = filter_dsn_networks(
            full_dsn.read_text(encoding="utf-8"), plan["routing"]["selected_nets"])
        dsn_path.write_text(filtered, encoding="utf-8", newline="\n")
    baseline_report = _drc(cli, baseline_board, output / "before-drc.json")
    if len(baseline_report.get("unconnected_items", [])) == 0:
        raise ValueError("路由计划绑定的源板已经没有未连接项；拒绝进行全板 router optimization")
    args = [str(router), "-de", str(output / "board.dsn"), "-do", str(output / "board.ses"),
            "--router.autorouter.max_passes=" + str(plan["routing"]["max_passes"]),
            "--router.max_threads=" + str(plan["routing"]["threads"]), "-l", "en"]
    try:
        completed = subprocess.run(args, cwd=output, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=MAX_SECONDS, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Freerouting autorouter 超时；隔离 candidate 保留现场") from exc
    log = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
    log_path = write_new(output / "freerouting-log.json", {"exit_code": completed.returncode, "log": log})
    _need(completed.returncode == 0 and (output / "board.ses").is_file(),
          f"Freerouting 没有生成 SES：{log[-1800:]}")
    router_version_match = re.search(r"Freerouting CLI v([0-9.]+)", log)
    _need(router_version_match is not None and router_version_match.group(1) == plan["router"]["version"],
          "FreeRouting CLI version 与 plan 绑定版本不一致")
    selected_nets = plan["routing"].get("selected_nets", [])
    after_summary = _worker(python, "import", candidate_board, output / "ses-import.json",
                            ses=output / "board.ses", merge_nets=selected_nets or None)
    project_migration_archived = _restore_project_settings(project, candidate_dir, output)
    candidate_report = _drc(cli, candidate_board, output / "after-drc.json")
    _validate_target(plan)
    baseline_inventory = {item["path"]: item["sha256"] for item in plan["target"]["project_inventory"]}
    candidate_inventory = {item["path"]: item["sha256"] for item in _inventory(candidate_dir)
                           if ".ses-staging." not in item["path"].casefold()}
    primary_name = board.name
    project_settings_preserved = (
        baseline_inventory.keys() == candidate_inventory.keys() and
        all(baseline_inventory[name] == candidate_inventory[name]
            for name in baseline_inventory if name != primary_name) and
        candidate_inventory.get(project.name) == _sha256(project))
    _need(project_settings_preserved,
          "KiCad router candidate 除 PCB 主文件外改变了工程或本地库 inventory")
    before_findings, after_findings = _records(baseline_report), _records(candidate_report)
    difference = _diff(before_findings, after_findings)
    errors_added = [item for item in difference["added"]["violations"]
                    if item["finding"].get("severity") == "error"]
    new_unconnected = difference["added"]["unconnected_items"]
    routed_remaining = len(candidate_report.get("unconnected_items", []))
    selected_nets_remaining = []
    net_parse_error = None
    if selected_nets:
        try:
            selected_nets_remaining = sorted(set(selected_nets) & _unconnected_net_names(candidate_report))
        except ValueError as exc:
            net_parse_error = str(exc)
    routing_verified = after_summary.get("unselected_track_geometry_preserved", True)
    status = _route_status(difference, routed_remaining, selected_nets=selected_nets,
                           selected_nets_remaining=selected_nets_remaining,
                           net_parse_error=net_parse_error, routing_verified=routing_verified)
    result = {"schema_version": 1, "kind": "kicad-autoroute-candidate", "backend": "kicad",
              "created_at": now(), "status": status,
              "plan_sha256": review["plan_sha256"], "plan_path": review["plan_path"],
              "decision_context": plan.get("decision_context"),
              "router": plan["router"], "routing": plan["routing"],
              "source": {"project_sha256": plan["target"]["project_sha256"],
                         "schematic_sha256": plan["target"]["schematic_sha256"],
                         "board_sha256": plan["target"]["board_sha256"],
                         "snapshot_sha256": plan["target"]["snapshot_sha256"]},
              "candidate_board": str(candidate_board), "candidate_board_sha256": _sha256(candidate_board),
              "tool_project_migration_archived": project_migration_archived,
              "project_settings_preserved": project_settings_preserved,
              "pcbnew_dsn_export": before_summary,
              "dsn_sha256": _sha256(dsn_path),
              "full_dsn_sha256": _sha256(output / "board-full.dsn") if dsn_filter else None,
              "dsn_filter": dsn_filter,
              "ses_sha256": _sha256(output / "board.ses"),
              "drc": {"before": baseline_report, "after": candidate_report, "difference": difference},
              "unconnected_before": len(baseline_report.get("unconnected_items", [])),
              "unconnected_after": routed_remaining, "errors_added": errors_added,
              "new_unconnected": new_unconnected, "pad_nets_preserved": after_summary["all_pad_nets_preserved"],
              "selected_nets_routed": selected_nets,
              "selected_nets_remaining": selected_nets_remaining,
              "selected_net_parse_error": net_parse_error,
              "unselected_track_geometry_preserved": routing_verified,
              "unselected_track_nets_checked": after_summary.get("preserved_net_names", []),
              "router_execution": {"log_path": str(log_path),
                                   "reported_version": router_version_match.group(1),
                                   "exit_code": completed.returncode},
              "writes_original": False, "writes_editor": False,
              "engineering_validation": "candidate-net-map-drc-delta-only",
              "limitations": plan["limitations"]}
    result["artifacts"] = [{"file": item.relative_to(output).as_posix(), "sha256": _sha256(item)}
                           for item in sorted(output.rglob("*")) if item.is_file()]
    manifest = write_new(output / "manifest.json", result)
    return {**result, "manifest_path": str(manifest), "manifest_sha256": _sha256(manifest)}
