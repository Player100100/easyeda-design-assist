"""Feed KiCad execution evidence into the existing task/decision review workflow."""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import json
from pathlib import Path

from .feedback import origin_review_targets
from .kicad_apply import trace_execution
from .kicad_capture import make_snapshot_source
from .kicad_live import _sha256
from .project import validate_project
from .storage import digest, external, initialize, new_id, now, read_json, write_new
from .traceability import canonical_digest, load_decision_evidence, validate_decision_context


def apply_live_pcb_feedback(plan_path, snapshot_path=None, drc_difference_path=None):
    """Return live IPC execution to shared review without implying a saved document."""
    from .kicad_pcb_execution import trace_execution
    path = external(Path(plan_path).expanduser().resolve(strict=True))
    trace = trace_execution(path, snapshot_path)
    plan = read_json(path)
    findings = list(trace["findings"])
    frozen_project, task, origin_state = _origins(plan, path.parent, findings)
    context = plan.get("decision_context")
    origin = context["origin"] if context else {"task": None, "decisions": []}
    project, target_basis = frozen_project, "archived_project" if origin_state == "archived" else origin_state
    if context is not None:
        try:
            current = read_json(external(Path(context["project_path"])))
            validate_project(current)
            if current["id"] == context["project_id"]:
                project, target_basis = current, "current_project"
        except (OSError, ValueError, TypeError, KeyError):
            pass
    validation_items = []
    if task is not None and origin["task"] is not None:
        selected = {item["id"] for item in origin["task"]["recommendations"]}
        validation_items = [{"recommendation_id": item["id"], "validation": item["validation"]}
                            for item in task["recommendations"] if item["id"] in selected]
    drc_difference = None
    if drc_difference_path is not None:
        _need(trace["post_live_snapshot"] is not None and
              trace["live_editor_state"] == "matches_execution",
              "live DRC 差分需要绑定当前执行结果的 post snapshot")
        drc_difference = _verify_live_drc_difference(drc_difference_path, plan, trace)
    status = trace["execution_status"]
    actions = []

    def action(kind, description):
        actions.append({"action": kind, "description": description})

    if any(item["scope"] in {"decision_context", "origin_archive"} for item in findings):
        action("revisit_origin", "复核共享任务/决策来源及其显式依赖；不能用新决定替换历史执行来源。")
    if trace["live_editor_state"] in {"changed", "observed_after_partial"}:
        action("review_live_scene", "执行后编辑器源发生变化或只完成部分步骤，检查当前画布和撤销现场。")
    if trace["post_live_snapshot"] is None:
        action("capture_post_live_evidence", "重新采集当前 PCB IPC 快照；保存状态未知，不能用磁盘文件推断。")
    elif trace["post_live_snapshot"].get("unsaved_state") == "unknown":
        action("resolve_save_state", "KiCad 10 未提供 dirty 状态；明确保存状态或另行采集磁盘工程。")
    if trace["save_state"] == "unknown":
        action("resolve_document_persistence", "执行器不保存 editor 文档；不要推断内存修改已写入磁盘工程。")
    if drc_difference is None:
        action("capture_live_drc_difference", "对执行前后同一 live PCB 运行独立 DRC，并绑定相同磁盘原理图基线。")
    else:
        added = sum(item.get("count", 0) for item in (drc_difference["drc_changes"] or {}).get("added", []))
        parity = sum(item.get("count", 0) for item in (drc_difference["schematic_parity_changes"] or {}).get("added", []))
        unconnected = sum(item.get("count", 0) for item in (drc_difference["unconnected_changes"] or {}).get("added", []))
        if added or parity or unconnected:
            action("review_live_drc_delta", "逐项复核 live DRC 新增 violation、未连接项和原理图一致性问题。")
    action("visual_and_physical_review", "继续复核编辑器画布、机械、回流、热和制造约束；IPC 回读不关闭工程验收。")
    needs_review = (bool(findings) or status != "operations_verified" or
                    trace["live_editor_state"] != "matches_execution" or
                    trace["save_state"] == "unknown" or
                    trace["post_live_snapshot"] is None or
                    trace["post_live_snapshot"].get("unsaved_state") == "unknown" or
                    drc_difference is None)
    if drc_difference is not None:
        needs_review = needs_review or any(
            sum(item.get("count", 0) for item in (drc_difference[key] or {}).get("added", []))
            for key in ("drc_changes", "unconnected_changes", "schematic_parity_changes"))
    targets = origin_review_targets(project, origin, needs_review) if project is not None else []
    final_trace = trace_execution(path, snapshot_path)
    _need(final_trace == trace, "KiCad live execution/快照在反馈生成期间变化，请重新读取")
    record = {"schema_version": 1, "kind": "drawing-feedback", "backend": "kicad",
              "execution_provider": "kicad-pcb-ipc", "created_at": now(),
              "project_id": context["project_id"] if context else None,
              "plan_path": str(path), "plan_sha256": trace["plan_sha256"], "origin": origin,
              "decision_context": context, "origin_evidence_state": origin_state,
              "execution_status": status, "execution": None if trace["result"] is None else {
                  "path": trace["result_path"], "sha256": digest(Path(trace["result_path"])),
                  "content_sha256": canonical_digest(trace["result"])},
              "current_target_state": trace["live_editor_state"],
              "save_state": trace["save_state"],
              "source_findings": findings, "live_snapshot": trace["post_live_snapshot"],
              "live_drc_difference": drc_difference, "needs_review": needs_review,
              "review_targets": targets, "review_targets_basis": target_basis,
              "next_actions": actions, "original_validation_items": validation_items,
              "engineering_verified": False,
              "limitations": ["live IPC 回读只描述编辑器内存文档，不证明文件已保存；save_state unknown 保持需复核。",
                              "live DRC 和磁盘原理图/ERC 是独立证据，不能混为同一快照。",
                              "反馈不修改任务决定、项目状态、approval、claim 或 CAD。"]}
    return write_new(initialize() / "drawing-feedback" / trace["plan_sha256"] / (new_id("feedback") + ".json"), record)


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _origins(plan, root, findings):
    context = plan.get("decision_context")
    if context is None:
        findings.append({"scope": "origin", "message": "应用计划未绑定共享决策来源。"})
        return None, None, "not_bound"
    if plan.get("decision_evidence") is not None:
        frozen = load_decision_evidence(context, root, plan["decision_evidence"])
        return frozen["project"], frozen["task"], "archived"
    try:
        project = validate_decision_context(context)
        ref = context["origin"]["task"]
        task = read_json(external(Path(ref["path"]))) if ref else None
        return project, task, "validated_current_source"
    except (OSError, ValueError, KeyError, TypeError) as exc:
        findings.append({"scope": "origin_archive", "message": "旧计划缺少冻结来源，当前原件不可复核：" + str(exc)})
        return None, None, "unavailable"


def _delta(before, after):
    """Retain individual findings and multiplicity, including warning/parity changes."""
    left = Counter(canonical_digest(item) for item in before)
    right = Counter(canonical_digest(item) for item in after)
    return {"before": len(before), "after": len(after), "added": sum((right - left).values()),
            "removed": sum((left - right).values())}


def _verify_live_drc_difference(difference_path, plan, trace):
    path = external(Path(difference_path).expanduser().resolve(strict=True))
    difference = read_json(path)
    _need(difference.get("schema_version") == 1 and
          difference.get("kind") == "kicad-live-drc-difference" and
          difference.get("identity") == plan.get("target", {}).get("identity") and
          difference.get("engineering_validation") == "not-established-by-drc-difference",
          "live DRC difference 与 PCB plan 身份/边界不符")
    _need(difference.get("same_disk_schematic_and_project_baseline") is True,
          "live DRC before/after 的磁盘 schematic/project baseline 未证明相同")
    expected_snapshots = {"before_summary": plan["target"]["snapshot_sha256"],
                          "after_summary": trace["post_live_snapshot"]["sha256"]}
    baseline_snapshot = read_json(Path(plan["target"]["snapshot_path"]))
    reports, summaries = {}, {}
    for key, expected_snapshot in expected_snapshots.items():
        reference = difference.get(key)
        _need(isinstance(reference, dict) and isinstance(reference.get("path"), str) and
              isinstance(reference.get("sha256"), str) and _sha256(Path(reference["path"])) == reference["sha256"],
              "live DRC difference 引用的 summary 缺失或 hash 无效")
        summary_path = external(Path(reference["path"]).expanduser().resolve(strict=True))
        summary = read_json(summary_path)
        _need(summary.get("kind") == "kicad-live-board-drc" and
              summary.get("capture_state") == "derived_from_live_ipc_board_source" and
              summary.get("identity") == difference["identity"] and
              summary.get("kicad_version") == difference.get("kicad_version"),
              "live DRC summary 工程身份/版本不符")
        _need(summary.get("snapshot_sha256") == expected_snapshot and
              reference.get("snapshot_sha256") == expected_snapshot,
              "live DRC before/after summary 未绑定计划基线/执行后 snapshot")
        expected_board_source = (plan["target"]["board_source_sha256"] if key == "before_summary"
                                 else trace["post_live_snapshot"]["board_source_sha256"])
        _need(summary.get("board_source_sha256") == expected_board_source and
              reference.get("board_source_sha256") == expected_board_source,
              "live DRC before/after PCB 源摘要与对应 IPC 快照不符")
        inputs = summary.get("source_inputs", {})
        identity = plan["target"]["identity"]
        project_file = Path(identity["project_file"])
        _need(inputs.get("project_sha256") == _sha256(project_file) and
              inputs.get("project_inventory") == baseline_snapshot.get("inputs", {}).get("project_inventory"),
              "live DRC 的磁盘工程/库基线与计划不一致")
        record = next((item for item in summary.get("artifacts", []) if item.get("file") == "drc.json"), None)
        _need(isinstance(record, dict) and isinstance(record.get("sha256"), str),
              "live DRC summary 缺少原始报告摘要")
        raw_path = summary_path.parent / record["file"]
        _need(_sha256(raw_path) == record["sha256"], "live DRC 原始报告 hash 无效")
        reports[key], summaries[key] = read_json(raw_path), summary

    def records(before, after):
        left = Counter(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                      for item in before)
        right = Counter(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                       for item in after)
        return {"added": [{"count": count, "finding": json.loads(value)}
                          for value, count in sorted((right - left).items())],
                "removed": [{"count": count, "finding": json.loads(value)}
                            for value, count in sorted((left - right).items())]}

    before, after = reports["before_summary"], reports["after_summary"]
    expected = {
        "drc_changes": {**records(before.get("violations", []), after.get("violations", [])),
                        "net_added_items": len(after.get("violations", [])) - len(before.get("violations", []))},
        "unconnected_changes": records(before.get("unconnected_items", []), after.get("unconnected_items", [])),
        "schematic_parity_changes": records(before.get("schematic_parity", []), after.get("schematic_parity", [])),
    }
    _need(all(difference.get(key) == value for key, value in expected.items()),
          "live DRC difference 与原始前后 KiCad 报告重算不一致")
    return {"path": str(path), "sha256": digest(path), **expected,
            "same_disk_schematic_and_project_baseline": True,
            "kicad_version": difference["kicad_version"],
            "engineering_validation": difference["engineering_validation"]}


def _capture_evidence(plan, trace, root, snapshot_path):
    _need(trace["execution_status"] == "applied_and_verified",
          "KiCad 写后快照只能绑定已完成回读的应用；未知执行先核对现场")
    _need(trace["current_target_state"] == "matches_execution", "当前目标已偏离执行版本，不能绑定为本次写后快照")
    path = external(Path(snapshot_path).expanduser().resolve(strict=True))
    source = make_snapshot_source(path)
    snapshot = read_json(path)
    _need(source["capture_state"] == "disk_files" and
          snapshot.get("capture_method") == "kicad-cli-and-pcbnew-temporary-copy" and
          not snapshot.get("archived_handoff") and not snapshot.get("imported_handoff"),
          "反馈需要当前目标的 CLI 磁盘态重采集；交接历史或 live 快照不能代替")
    inputs = snapshot.get("inputs", {})
    project = Path(plan["target_project"])
    directory = inputs.get("project_directory")
    _need(isinstance(directory, str) and Path(directory).resolve() == project.parent.resolve(),
          "KiCad 写后快照未绑定本次应用的目标目录")
    changed = {item["path"]: item["after_sha256"] for item in plan["changes"]}
    expected = {item["path"]: changed.get(item["path"], item["sha256"])
                for item in plan["project_inventory"]}
    _need({item["path"]: item["sha256"] for item in inputs.get("project_directory_files", [])} == expected,
          "KiCad 写后快照的工程/本地库 inventory 与本次应用版本不符")
    for role, suffix in (("project", ".kicad_pro"), ("schematic", ".kicad_sch"), ("board", ".kicad_pcb")):
        name = project.with_suffix(suffix).name
        _need(inputs.get(role, {}).get("file") == name and
              inputs[role].get("sha256") == expected.get(name),
              "KiCad 写后快照的 " + role + " 与本次应用版本不符")
    try:
        captured_at = datetime.fromisoformat(snapshot["captured_at_utc"])
        executed_at = datetime.fromisoformat(trace["result"]["created_at"])
        _need(captured_at >= executed_at, "KiCad 写后快照早于应用执行")
    except (KeyError, TypeError) as exc:
        raise ValueError("KiCad 快照/执行时间无效，不能判定写后重采集") from exc
    artifacts = {item["file"]: item for item in source["artifact_hashes"]}
    _need({"drc.json", "erc.json", "netlist.xml"} <= artifacts.keys(), "写后快照缺少 CLI 网表/ERC/DRC 原件")
    drc, erc = read_json(path.parent / "drc.json"), read_json(path.parent / "erc.json")
    _need(drc.get("kicad_version") == snapshot.get("kicad_version"), "写后 DRC 与 snapshot KiCad 版本不符")
    groups = {name: drc.get(name) for name in ("violations", "unconnected_items", "schematic_parity")}
    _need(all(isinstance(items, list) and all(isinstance(item, dict) for item in items)
              for items in groups.values()) and isinstance(erc.get("sheets"), list), "写后 CLI 报告格式无效")
    erc_items = [item for sheet in erc["sheets"] for item in sheet.get("violations", [])]
    counts = {name: len(items) for name, items in groups.items()}
    counts.update(erc=len(erc_items), errors=sum(item.get("severity") == "error" for item in groups["violations"]),
                  warnings=sum(item.get("severity") == "warning" for item in groups["violations"]))
    summary = snapshot.get("board", {}).get("drc", {})
    _need(summary.get("total_violations") == counts["violations"] and
          summary.get("unconnected_items") == counts["unconnected_items"] and
          summary.get("schematic_parity_issues") == counts["schematic_parity"] and
          snapshot.get("schematic", {}).get("erc", {}).get("total_violations") == counts["erc"],
          "写后 snapshot 汇总与 CLI 报告原件不符")
    report = read_json(root / "candidate/evidence/candidate-manifest.json")
    available = {item["file"] for item in report["artifacts"]}
    delta = None
    if "before-drc.json" in available:
        baseline = read_json(root / "candidate/evidence/candidate/before-drc.json")
        if baseline.get("kicad_version") == drc.get("kicad_version"):
            delta = {group: _delta(baseline.get(group, []), items) for group, items in groups.items()}
    erc_delta = None
    if "before/erc.json" in available:
        baseline = read_json(root / "candidate/evidence/candidate/before/erc.json")
        erc_before = [item for sheet in baseline.get("sheets", []) for item in sheet.get("violations", [])]
        if baseline.get("kicad_version") == erc.get("kicad_version"):
            erc_delta = _delta(erc_before, erc_items)
    reference = {"path": str(path), "sha256": source["snapshot_sha256"], "artifact_hashes": source["artifact_hashes"]}
    # Recheck the report and current input files after reading all derived evidence.
    _need(make_snapshot_source(path) == source, "写后快照在反馈生成期间变化")
    return {"reference": reference, "capture_state": "disk_files", "counts": counts,
            "drc_delta": delta, "erc_delta": erc_delta, "current_inputs_match_execution": True,
            "derived_evidence": "hash-bound-cli-capture-after-execution",
            "no_added_drc_findings": None if delta is None else all(item["added"] == 0 for item in delta.values()),
            "engineering_verified": False}


def apply_feedback(plan_path, snapshot_path=None):
    """Write an independent feedback artifact; never change task choices or CAD files."""
    path = external(Path(plan_path).expanduser().resolve(strict=True))
    trace = trace_execution(path)
    plan = read_json(path)
    findings = list(trace["findings"])
    frozen_project, task, origin_state = _origins(plan, path.parent, findings)
    context = plan.get("decision_context")
    origin = context["origin"] if context else {"task": None, "decisions": []}
    project, target_basis = frozen_project, "archived_project" if origin_state == "archived" else origin_state
    if context is not None:
        try:
            current = read_json(external(Path(context["project_path"])))
            validate_project(current)
            if current["id"] == context["project_id"]:
                project, target_basis = current, "current_project"
        except (OSError, ValueError, TypeError, KeyError):
            pass  # Frozen inputs, when available, still describe the historical design.
    validation_items = []
    if task is not None and origin["task"] is not None:
        selected = {item["id"] for item in origin["task"]["recommendations"]}
        validation_items = [{"recommendation_id": item["id"], "validation": item["validation"]}
                            for item in task["recommendations"] if item["id"] in selected]
    capture = _capture_evidence(plan, trace, path.parent, snapshot_path) if snapshot_path is not None else None
    status = trace["execution_status"]
    actions = []

    def action(kind, description):
        actions.append({"action": kind, "description": description})

    if any(item["scope"] in {"decision_context", "origin", "origin_archive"} for item in findings):
        action("revisit_origin", "复核共享任务/决策来源及受影响对象；历史来源不可替换为当前新建议。")
    if trace["current_target_state"] in {"changed", "unknown"}:
        action("review_current_target", "当前工程与执行版本不同或不可读取；保留历史结果并重新采集。")
    if status == "not_executed":
        action("prepare_plan", "复核具体计划、展示差异并取得真实认可；反馈不提供写入授权。")
    elif status != "applied_and_verified":
        action("inspect_scene_and_request", "检查执行结果、backup、intent 和锁；未知状态禁止自动重试或回滚。")
    else:
        if capture is None:
            action("capture_post_apply_evidence", "对本次应用的目标工程运行 kicad-capture，并将其快照绑定本反馈。")
        else:
            if any(capture["counts"].values()):
                action("review_cad_findings", "逐项复核 ERC、DRC、未连接项和原理图一致性问题，既有问题同样保留。")
            if capture["drc_delta"] is None and capture["erc_delta"] is None:
                action("review_baseline_comparison", "候选缺少可比较的原始检查基线或工具版本不一致，须补充前后复核。")
        action("visual_and_physical_review", "独立复核图纸/PCB 视觉、机械、回流、热及制造条件。")
        action("engineering_validation", "继续原建议验证动作、计算与实板检查；CAD 应用不关闭共享项目工程验收。")
    needs_review = (bool(findings) or status != "applied_and_verified" or capture is None or
                    any(capture["counts"].values()) or capture["no_added_drc_findings"] is False or
                    (capture["drc_delta"] is None and capture["erc_delta"] is None) or
                    (capture["erc_delta"] is not None and capture["erc_delta"]["added"] != 0))
    targets = origin_review_targets(project, origin, needs_review) if project is not None else []
    # Preserve both origin changes and later target changes observed during this read-only operation.
    final_trace = trace_execution(path)
    _need(final_trace == trace, "KiCad 执行/目标/来源在反馈生成期间变化，请重新读取")
    record = {"schema_version": 1, "kind": "drawing-feedback", "backend": "kicad",
              "execution_provider": "kicad-candidate-apply", "created_at": now(),
              "project_id": context["project_id"] if context else None,
              "plan_path": str(path), "plan_sha256": trace["plan_sha256"], "origin": origin,
              "decision_context": context, "origin_evidence_state": origin_state,
              "execution_status": status, "execution": None if trace["result"] is None else {
                  "path": trace["result_path"], "sha256": digest(Path(trace["result_path"])),
                  "content_sha256": canonical_digest(trace["result"])},
              "current_target_state": trace["current_target_state"], "source_findings": findings,
              "comparison_reference": capture["reference"] if capture else None, "comparison": capture,
              "needs_review": needs_review, "review_targets": targets, "review_targets_basis": target_basis,
              "next_actions": actions, "original_validation_items": validation_items,
              "engineering_verified": False,
              "limitations": ["独立反馈复用共享任务/决策和显式依赖图，不修改原任务决定、项目状态、认可、claim 或 CAD。",
                              "旧计划未冻结来源时只使用 hash 匹配的当前原件；缺失来源明确为 unavailable。",
                              "CLI 磁盘态证据不包含 editor 未保存状态，哈希绑定与差分不证明工程通过。"]}
    return write_new(initialize() / "drawing-feedback" / trace["plan_sha256"] / (new_id("feedback") + ".json"), record)
