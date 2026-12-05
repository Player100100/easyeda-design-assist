"""Agent-facing task packets and frozen handoff artifacts."""
from __future__ import annotations

from copy import deepcopy
import hashlib
from pathlib import Path, PureWindowsPath

from .contracts import MODES, validate_task
from .guidance import guide
from .storage import data_root, digest, external, initialize, new_id, now, read_json, write_new
from .workflow import (INTERACTIONS, checkpoint_instructions, checkpoint_records,
                       context as workflow_context, decision_protocol_for)


def _kicad_feedback_for_task(task_id: str):
    """Find immutable KiCad feedback belonging to a task for handoff.

    Feedback is deliberately selected by the frozen origin task id.  A plan
    path or project id alone is not a safe relationship after a handoff, and
    filename matching would make unrelated feedback portable by accident.
    """
    root = data_root() / "drawing-feedback"
    if not root.is_dir():
        return []
    selected = []
    for candidate in sorted(root.rglob("*.json")):
        try:
            record = read_json(candidate)
        except (OSError, ValueError, TypeError):
            continue
        if record.get("kind") != "drawing-feedback" or record.get("backend") != "kicad":
            continue
        origin_task = (record.get("origin") or {}).get("task")
        if not isinstance(origin_task, dict) or origin_task.get("task_id") != task_id:
            continue
        selected.append((candidate, record, digest(candidate)))
    return selected


def create_task(mode: str, goal: str, constraints: list[str], context=None, *,
                interaction="advice", scope="module", signals=(), missing=(), sources=(),
                pcb_phase=None) -> Path:
    if mode == "pcb":
        pcb_phase = pcb_phase or "layout"
        if pcb_phase not in {"layout", "routing"}:
            raise ValueError("PCB 阶段必须是 layout 或 routing")
    elif pcb_phase is not None:
        raise ValueError("pcb_phase 仅适用于 PCB 任务")
    task = {"schema_version": 1, "id": new_id("task"), "mode": mode,
            "goal": goal, "created_at": now(), "status": "draft",
            "context": context, "constraints": constraints,
            "missing_inputs": list(MODES[mode][1]), "sources": list(sources), "recommendations": [],
            "workflow": workflow_context(interaction, scope, signals, missing,
                                         task_mode=mode if interaction == "co_decision" else None)}
    if pcb_phase is not None:
        task["pcb_phase"] = pcb_phase
    if interaction == "co_decision":
        task["checkpoint_records"] = checkpoint_records(mode, interaction)
    validate_task(task)
    root = external(initialize() / "tasks" / task["id"])
    root.mkdir(exist_ok=False)
    path = write_new(root / "task.json", task)
    # Evidence is separate from the editable task to preserve the original context.
    write_new(root / "initial-context.json", context)
    decision_instructions = ""
    if interaction == "co_decision":
        decision_instructions = (
            "\n\n## 协同决策流程\n\n"
            + "\n".join(f"{index}. {step}" for index, step in enumerate(decision_protocol_for(mode), 1))
            + "\n\n每轮决策将推荐项和候选项分别记录为 recommendations，使用相同 decision_point 标识关联同一选择，并将 candidate_role 设为 recommended 或 alternative；"
              "仅在用户明确决定后填写 decision/decision_record。"
            + "\n\n### 本任务人工检查点\n\n"
            + "\n".join(checkpoint_instructions(mode, interaction))
            + "\n\n每个检查点都必须记录 status、decision 和 decision_record；检查点通过不等于 CAD 写入认可，具体绘图方案仍须单独认可。"
        )
    source_instructions = ""
    if task["sources"]:
        source_instructions = (
            "\n\n## 已绑定的 KiCad 证据\n\n"
            + "\n".join(
                f"- {item['id']}: {item['reference']}（{item['locator']}；候选来源，使用前先复核）"
                for item in task["sources"]
            )
            + "\n\n使用 `kicad-inspect <snapshot.json> --designator <位号>` 或 `--net <网络名>` 查询原理图连接；"
              "磁盘快照不包含编辑器中尚未保存的修改。`validate-task` 会重新核对绑定的 snapshot 和原始 artifact 哈希。"
        )
    (root / "brief.md").write_text(
        f"# {MODES[mode][0]}\n\n目标：{goal}\n\n"
        f"交互模式：{INTERACTIONS[task['workflow']['interaction']]}（{task['workflow']['interaction']}）\n\n"
        f"分析范围：{task['workflow']['analysis_scope']}；范围信号：{', '.join(task['workflow']['scope_signals']) or '无'}。\n\n"
        "模式与分析范围不授予 CAD 写入权限；具体方案认可和执行预检仍独立进行。\n\n"
        "请按 docs/workflow.md 补充工况与来源，更新 task.json。初稿不包含分析结论。\n\n"
        "待补输入：\n\n" + "\n".join(f"- {x}" for x in task["missing_inputs"]) +
        "\n\n记录完整性校验：`python -B src/design_assist.py validate-task <task.json>`" +
        decision_instructions + source_instructions + "\n\n" +
        (f"PCB 当前阶段：{pcb_phase}。后续阶段知识按需通过 `guide --mode pcb --pcb-phase routing` 加载。\n\n"
         if pcb_phase is not None else "") + guide(mode, pcb_phase=pcb_phase, compact_pcb=(mode == "pcb")),
        encoding="utf-8")
    return path


def handoff(task_path: Path, *, include_kicad_sources: bool = False) -> Path:
    task = read_json(task_path)
    validate_task(task)
    frozen_task = deepcopy(task)
    root = external(initialize() / "handoffs" / new_id("handoff"))
    root.mkdir(exist_ok=False)
    source_files = []
    feedback_entries = []
    if include_kicad_sources:
        from .kicad_capture import validate_snapshot_source
        source_manifest = []
        source_index = 0
        frozen_sources = {item["id"]: item for item in frozen_task["sources"]}
        for source in task["sources"]:
            if source.get("kind") != "kicad_snapshot":
                continue
            snapshot = validate_snapshot_source(source)
            original = Path(source["reference"]).expanduser().resolve(strict=True)
            source_index += 1
            archived_dir = root / "sources" / f"kicad-{source_index:03d}"
            archived_dir.mkdir(parents=True, exist_ok=False)
            snapshot_copy = archived_dir / "snapshot.json"
            with snapshot_copy.open("xb") as stream:
                stream.write(original.read_bytes())
            if digest(snapshot_copy) != source["snapshot_sha256"]:
                raise ValueError("KiCad snapshot 在交接复制期间发生变化")
            source_files.append({"path": snapshot_copy.relative_to(root).as_posix(),
                                 "sha256": digest(snapshot_copy)})
            for artifact in source["artifact_hashes"]:
                artifact_path = original.parent / artifact["file"]
                if digest(artifact_path) != artifact["sha256"]:
                    raise ValueError(f"KiCad source artifact {artifact['file']} SHA256 已变化")
                artifact_copy = archived_dir / artifact["file"]
                with artifact_copy.open("xb") as stream:
                    stream.write(artifact_path.read_bytes())
                if digest(artifact_copy) != artifact["sha256"]:
                    raise ValueError("KiCad artifact 在交接复制期间发生变化")
                source_files.append({"path": artifact_copy.relative_to(root).as_posix(),
                                     "sha256": digest(artifact_copy)})
            project_copy = None
            project_directory = (str(Path(snapshot["identity"]["project_file"]).resolve().parent)
                                 if source["capture_state"] == "live_ipc" else
                                 snapshot.get("inputs", {}).get("project_directory"))
            inventory_key = "project_inventory" if source["capture_state"] == "live_ipc" else "project_directory_files"
            if project_directory:
                from .kicad_release import _records
                project_dir = Path(project_directory).expanduser().resolve(strict=True)
                project_copy = archived_dir / "disk-project"
                records = _records(project_dir, snapshot["inputs"].get(inventory_key))
                inventory_hashes = {relative: expected for relative, expected, _ in records}
                roles = (("project", ".kicad_pro"), ("board", ".kicad_pcb"))
                if source["capture_state"] == "disk_files":
                    roles += (("schematic", ".kicad_sch"),)
                for role, suffix in roles:
                    record = snapshot["inputs"][role]
                    if (Path(record["file"]).name != record["file"] or Path(record["file"]).suffix != suffix or
                            inventory_hashes.get(record["file"]) != record.get("disk_sha256", record.get("sha256"))):
                        raise ValueError("KiCad 磁盘工程 inventory 未绑定全部主文件")
                for relative, expected, dependency in records:
                    copied = project_copy / relative
                    copied.parent.mkdir(parents=True, exist_ok=True)
                    content = dependency.read_bytes()
                    if hashlib.sha256(content).hexdigest() != expected:
                        raise ValueError("KiCad 来源的磁盘依赖在复制期间变化")
                    with copied.open("xb") as stream:
                        stream.write(content)
                    source_files.append({"path": copied.relative_to(root).as_posix(), "sha256": expected})
            archived_source = dict(source)
            archived_source["reference"] = str(snapshot_copy.resolve())
            validate_snapshot_source(archived_source)
            frozen_sources[source["id"]]["reference"] = str(snapshot_copy.resolve())
            source_manifest.append({"source_id": source["id"], "capture_state": source["capture_state"],
                                    "source_snapshot_sha256": source["snapshot_sha256"],
                                    "archived_path": snapshot_copy.relative_to(root).as_posix(),
                                    "project_copy": project_copy.relative_to(root).as_posix() if project_copy else None,
                                    "artifact_hashes": source["artifact_hashes"]})
        if source_manifest:
            source_manifest_path = write_new(root / "sources" / "manifest.json", {
                "schema_version": 1, "kind": "kicad-source-handoff-manifest", "task_id": task["id"],
                "sources": source_manifest,
                "limitations": ["复制 KiCad snapshot/artifacts；带 project directory 的新 disk 快照及 live 来源附带绑定磁盘 inventory。",
                                "旧 disk 快照无 source directory 时只携带报告；不自动复制外部全局库。",
                                "接收方运行 import-handoff <包/manifest.json> 重新绑定相对位置；原 task 与 snapshot 保留为证据。",
                                "磁盘态 snapshot 不含编辑器未保存状态；复制哈希不等于工程正确性审核。"]})
            source_files.append({"path": source_manifest_path.relative_to(root).as_posix(),
                                 "sha256": digest(source_manifest_path)})
        # A KiCad handoff must carry the execution feedback that belongs to
        # the same frozen task.  Feedback is evidence for review only; its
        # CAD/plan paths are never treated as a writable baseline by import.
        for index, (feedback_path, feedback, feedback_sha256) in enumerate(
                _kicad_feedback_for_task(task["id"]), 1):
            archived_feedback = root / "feedback" / f"kicad-{index:03d}.json"
            archived_feedback.parent.mkdir(parents=True, exist_ok=True)
            with archived_feedback.open("xb") as stream:
                stream.write(feedback_path.read_bytes())
            if digest(archived_feedback) != feedback_sha256:
                raise ValueError("KiCad drawing-feedback 在交接复制期间发生变化")
            relative = archived_feedback.relative_to(root).as_posix()
            feedback_entries.append({
                "archived_path": relative,
                "sha256": feedback_sha256,
                "kind": feedback["kind"],
                "backend": feedback["backend"],
                "plan_sha256": feedback.get("plan_sha256"),
                "project_id": feedback.get("project_id"),
                "origin_task_id": task["id"],
                "purpose": "historical-review-evidence-not-live-write-baseline",
            })
            source_files.append({"path": relative, "sha256": feedback_sha256})
        if feedback_entries:
            feedback_manifest = write_new(root / "feedback" / "manifest.json", {
                "schema_version": 1,
                "kind": "kicad-feedback-handoff-manifest",
                "task_id": task["id"],
                "feedback": feedback_entries,
                "limitations": [
                    "反馈是历史 review evidence；不携带可写入的 plan、approval 或 editor 状态。",
                    "反馈中的绝对 plan/snapshot 路径只保留原始文字，接收方必须重新采集当前工程。",
                ],
            })
            source_files.append({"path": feedback_manifest.relative_to(root).as_posix(),
                                 "sha256": digest(feedback_manifest)})
            frozen_task["handoff_feedback"] = [
                {"path": item["archived_path"], "sha256": item["sha256"],
                 "plan_sha256": item["plan_sha256"], "project_id": item["project_id"],
                 "purpose": item["purpose"]}
                for item in feedback_entries
            ]
    validate_task(frozen_task)
    frozen = write_new(root / "task.json", frozen_task)
    manifest = {"schema_version": 1, "created_at": now(), "task_id": task["id"],
                "scope": "设计意图与建议记录，须由审核流程独立核验",
                "files": [{"path": "task.json", "sha256": digest(frozen)}, *source_files],
                "limitations": ["仅在显式选择时复制 KiCad snapshot/artifacts 和同一任务的 drawing-feedback；外部手册、计算文件和完整工程仍由接收方核对。",
                                "未绑定冻结的 .epro2 版本，不能作为该版本已审核的证明。"]}
    return write_new(root / "manifest.json", manifest)


def import_handoff(manifest_path):
    """Verify and import a moved handoff without trusting sender-machine paths."""
    from .kicad_capture import make_snapshot_source
    from .kicad_release import _records, _relative

    path = external(Path(manifest_path).expanduser().resolve(strict=True))
    original_hash = digest(path)
    manifest = read_json(path)
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1 or not manifest.get("task_id"):
        raise ValueError("handoff manifest 格式无效")
    records = _records(path.parent, manifest.get("files"))
    hashes = {relative: expected for relative, expected, _ in records}
    if "task.json" not in hashes:
        raise ValueError("handoff 缺少绑定的 task.json")
    task = read_json(path.parent / "task.json")
    if not isinstance(task, dict) or task.get("id") != manifest["task_id"]:
        raise ValueError("handoff task ID 不符")
    sources = task.get("sources")
    if not isinstance(sources, list) or not all(isinstance(item, dict) for item in sources):
        raise ValueError("handoff task sources 无效")
    entries = {}
    if any(source.get("kind") == "kicad_snapshot" for source in sources):
        if "sources/manifest.json" not in hashes:
            raise ValueError("handoff 未携带 KiCad 来源；请重新 handoff --include-kicad-sources")
        source_manifest = read_json(path.parent / "sources" / "manifest.json")
        if (not isinstance(source_manifest, dict) or source_manifest.get("schema_version") != 1 or
                source_manifest.get("kind") != "kicad-source-handoff-manifest" or
                source_manifest.get("task_id") != task["id"]):
            raise ValueError("handoff KiCad source manifest 身份不符")
        entries_list = source_manifest.get("sources")
        if not isinstance(entries_list, list) or not all(isinstance(item, dict) for item in entries_list):
            raise ValueError("handoff source entries 格式无效")
        for entry in entries_list:
            source_id = entry.get("source_id")
            if not isinstance(source_id, str) or source_id in entries:
                raise ValueError("handoff KiCad source ID 重复或无效")
            entries[source_id] = entry
    feedback_entries = []
    handoff_feedback = task.get("handoff_feedback", [])
    if handoff_feedback:
        if not isinstance(handoff_feedback, list) or any(not isinstance(item, dict) for item in handoff_feedback):
            raise ValueError("handoff task 的 KiCad feedback 清单格式无效")
        if "feedback/manifest.json" not in hashes:
            raise ValueError("handoff task 声明了 KiCad feedback 但缺少 feedback manifest")
        feedback_manifest = read_json(path.parent / "feedback" / "manifest.json")
        if (not isinstance(feedback_manifest, dict) or feedback_manifest.get("schema_version") != 1 or
                feedback_manifest.get("kind") != "kicad-feedback-handoff-manifest" or
                feedback_manifest.get("task_id") != task["id"]):
            raise ValueError("handoff KiCad feedback manifest 身份不符")
        listed = feedback_manifest.get("feedback")
        if not isinstance(listed, list) or len(listed) != len(handoff_feedback):
            raise ValueError("handoff KiCad feedback 清单数量不符")
        by_path = {}
        for item in listed:
            relative = _relative(item.get("archived_path")).as_posix()
            if relative in by_path or not relative.startswith("feedback/"):
                raise ValueError("handoff KiCad feedback 路径重复或越界")
            if (item.get("kind") != "drawing-feedback" or item.get("backend") != "kicad" or
                    item.get("origin_task_id") != task["id"] or
                    not isinstance(item.get("sha256"), str) or len(item["sha256"]) != 64 or
                    any(char not in "0123456789abcdef" for char in item["sha256"])):
                raise ValueError("handoff KiCad feedback 绑定信息无效")
            if hashes.get(relative) != item["sha256"]:
                raise ValueError("handoff KiCad feedback SHA256 未绑定")
            by_path[relative] = item
        for item in handoff_feedback:
            relative = _relative(item.get("path")).as_posix()
            manifest_item = by_path.get(relative)
            if (manifest_item is None or item.get("sha256") != manifest_item["sha256"] or
                    item.get("plan_sha256") != manifest_item.get("plan_sha256") or
                    item.get("project_id") != manifest_item.get("project_id") or
                    item.get("purpose") != manifest_item.get("purpose")):
                raise ValueError("handoff task 的 KiCad feedback 引用与 manifest 不符")
            feedback_path = path.parent / relative
            feedback = read_json(feedback_path)
            origin_task = (feedback.get("origin") or {}).get("task")
            if (feedback.get("kind") != "drawing-feedback" or feedback.get("backend") != "kicad" or
                    not isinstance(origin_task, dict) or origin_task.get("task_id") != task["id"] or
                    feedback.get("plan_sha256") != item.get("plan_sha256") or
                    feedback.get("project_id") != item.get("project_id")):
                raise ValueError("handoff KiCad feedback 原件与任务来源不符")
            if digest(feedback_path) != item["sha256"]:
                raise ValueError("handoff KiCad feedback 原件 SHA256 不符")
            feedback_entries.append({**item, "path": relative})
    elif "feedback/manifest.json" in hashes:
        raise ValueError("handoff 含 KiCad feedback manifest 但任务未声明反馈")
    root = external(initialize() / "handoff-imports" / new_id("handoff-import"))
    root.mkdir(parents=True, exist_ok=False)
    try:
        for relative, expected, source_path in records:
            content = source_path.read_bytes()
            if hashlib.sha256(content).hexdigest() != expected:
                raise ValueError("handoff 文件在导入期间变化")
            copied = root / "package" / relative
            copied.parent.mkdir(parents=True, exist_ok=True)
            with copied.open("xb") as stream:
                stream.write(content)
        write_new(root / "package" / "original-manifest.json", manifest)
        task = read_json(root / "package" / "task.json")
        sources = task["sources"]
        if feedback_entries:
            task["handoff_feedback"] = [
                {**item, "path": str(root / "package" / item["path"]),
                 "imported_from": {"path": item["path"], "sha256": item["sha256"]},
                 "purpose": "historical-review-evidence-not-live-write-baseline"}
                for item in feedback_entries
            ]
        if entries:
            archived_source_manifest = read_json(root / "package" / "sources" / "manifest.json")
            entries = {entry["source_id"]: entry for entry in archived_source_manifest["sources"]}
        for index, source in enumerate(sources, 1):
            if source.get("kind") != "kicad_snapshot":
                continue
            entry = entries.get(source["id"])
            if not isinstance(entry, dict):
                raise ValueError("handoff 来源清单缺少任务引用的 KiCad source")
            relative = _relative(entry.get("archived_path")).as_posix()
            previous_reference = source["reference"]
            if (not isinstance(previous_reference, str) or
                    (not Path(previous_reference).is_absolute() and
                     not PureWindowsPath(previous_reference).is_absolute() and previous_reference != relative) or
                    hashes.get(relative) != source.get("snapshot_sha256") or
                    entry.get("source_snapshot_sha256") != source.get("snapshot_sha256") or
                    entry.get("artifact_hashes") != source.get("artifact_hashes") or
                    entry.get("capture_state") != source.get("capture_state")):
                raise ValueError("handoff snapshot/artifact/state 与任务绑定不符")
            snapshot_path = root / "package" / relative
            if source["capture_state"] == "live_ipc" or entry.get("project_copy"):
                snapshot = read_json(snapshot_path)
                live = source["capture_state"] == "live_ipc"
                project_relative = entry.get("project_copy")
                if not project_relative:
                    raise ValueError("旧 live handoff 没有磁盘依赖；请重新导出交接包")
                project_dir = root / "package" / _relative(project_relative)
                inventory_key = "project_inventory" if live else "project_directory_files"
                for record in snapshot["inputs"][inventory_key]:
                    dependency = _relative(project_relative + "/" + record["path"]).as_posix()
                    if hashes.get(dependency) != record["sha256"]:
                        raise ValueError("handoff 磁盘依赖未被完整绑定")
                roles = (("project", ".kicad_pro"), ("board", ".kicad_pcb"))
                if not live:
                    roles += (("schematic", ".kicad_sch"),)
                for role, suffix in roles:
                    name = snapshot["inputs"][role]["file"]
                    relative_name = _relative(name)
                    dependency = _relative(project_relative + "/" + name).as_posix()
                    if (len(relative_name.parts) != 1 or relative_name.suffix.casefold() != suffix or
                            hashes.get(dependency) != snapshot["inputs"][role].get("disk_sha256", snapshot["inputs"][role].get("sha256"))):
                        raise ValueError("handoff live 主文件身份未被磁盘依赖绑定")
                if live:
                    original_identity = deepcopy(snapshot["identity"])
                    snapshot["identity"].update(
                        project_file=str(project_dir / snapshot["inputs"]["project"]["file"]),
                        board_file=str(project_dir / snapshot["inputs"]["board"]["file"]), project_path=str(project_dir))
                    snapshot["archived_handoff"] = {
                        "original_snapshot_sha256": source["snapshot_sha256"], "original_identity": original_identity,
                        "purpose": "historical-evidence-only-not-live-write-baseline"}
                else:
                    snapshot["imported_handoff"] = {
                        "original_snapshot_sha256": source["snapshot_sha256"],
                        "original_project_directory": snapshot["inputs"]["project_directory"]}
                    snapshot["inputs"]["project_directory"] = str(project_dir)
                # Keep raw historical snapshot unchanged; only a new derivative carries local paths.
                snapshot_path = write_new(root / "rebound-sources" / f"kicad-{index:03d}" / "snapshot.json", snapshot)
                if not live:
                    for artifact in snapshot["artifacts"]:
                        artifact_name = _relative(artifact["file"])
                        artifact_relative = (Path(relative).parent / artifact_name).as_posix()
                        if len(artifact_name.parts) != 1 or hashes.get(artifact_relative) != artifact["sha256"]:
                            raise ValueError("handoff rebound artifact 路径或绑定无效")
                        original_artifact = root / "package" / artifact_relative
                        expected = artifact["sha256"]
                        content = original_artifact.read_bytes()
                        if hashlib.sha256(content).hexdigest() != expected:
                            raise ValueError("handoff rebound artifact SHA256 不符")
                        with (snapshot_path.parent / artifact["file"]).open("xb") as stream:
                            stream.write(content)
            current = make_snapshot_source(snapshot_path)
            previous_hash = source["snapshot_sha256"]
            source.update(reference=current["reference"], snapshot_sha256=current["snapshot_sha256"],
                          artifact_hashes=current["artifact_hashes"], locator=current["locator"],
                          imported_from={"reference": previous_reference, "snapshot_sha256": previous_hash})
        if digest(path) != original_hash:
            raise ValueError("handoff manifest 在导入期间变化")
        task["handoff_import"] = {"created_at": now(), "original_manifest_sha256": original_hash,
                                  "original_task_sha256": hashes["task.json"], "package_path": str(root / "package")}
        validate_task(task)
        return write_new(root / "task.json", task)
    except Exception as exc:
        write_new(root / "incomplete.json", {"failure": f"{type(exc).__name__}: {exc}", "created_at": now()})
        raise
