"""Apply one checked CAD document to a closed, hash-bound KiCad disk project.

Plans carry a portable candidate release and archived source plans. They never
turn candidate checks into user approval or a manufacturing approval.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess

from .kicad_release import (_bound_file, _candidate, _need, _records,
                            _released_project_files, export_candidate, review_release)
from .traceability import (archive_decision_evidence, load_decision_evidence,
                           make_decision_context, validate_decision_context)
from .storage import data_root, digest, external, initialize, new_id, now, read_json, write_new


SOURCE_KINDS = {
    "kicad-schematic-candidate": {"kicad-schematic-candidate-plan"},
    "kicad-footprint-candidate": {"kicad-footprint-candidate-plan"},
    "kicad-footprint-batch-candidate": {"kicad-footprint-batch-candidate-plan", "kicad-footprint-autoplace-plan"},
    "kicad-autoroute-candidate": {"kicad-autoroute-candidate-plan"},
    "kicad-existing-footprint-layout-candidate": {"kicad-existing-footprint-layout-plan"},
    "kicad-board-edit-candidate": {"kicad-board-edit-plan"},
}
LIMITATIONS = [
    "仅替换一个已存在的 .kicad_sch 或 .kicad_pcb；其它工程/库字节必须与候选来源一致。",
    "必须关闭目标 KiCad manager/PCB/原理图窗口；无法确认活动文档身份或发现锁文件时阻断写入。",
    "备份、单次 claim、intent 和写后 SHA256 留档；失败不自动重试或回滚。",
    "同目录临时文件经单次 os.replace 替换；不提供跨文件事务或与外部程序的绝对互斥。",
    "通过候选检查和文件应用不表示 ERC/DRC 全通过、视觉通过或获准制造；重新打开后须继续复核。",
]


def _canonical_hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                    allow_nan=False).encode("utf-8")).hexdigest()


def _plain_path(value, *, strict=True):
    path = Path(value).expanduser().absolute()
    for part in (path, *path.parents):
        _need(not part.is_symlink() and not getattr(part, "is_junction", lambda: False)(),
              "KiCad apply 路径不得通过 symlink/junction 访问")
    return path.resolve(strict=strict)


def _inventory(root):
    # os.walk does not descend into links. Reject links even if the shared read
    # inventory would skip them: omitted dependencies cannot be protected here.
    count = 0
    for folder, directories, files in os.walk(root, followlinks=False):
        for name in directories + files:
            count += 1
            _need(count <= 50_000, "KiCad apply 工程目录过大")
            _plain_path(Path(folder) / name)
    records = [{"path": item.relative_to(root).as_posix(), "sha256": digest(item)}
               for item in _released_project_files(root)]
    _records(root, records)
    return records


def _plan_target(path, expected, *, raw=False, collected=None, depth=0):
    """Follow only the two fixed placement-plan references, never arbitrary files."""
    _need(depth <= 2, "KiCad candidate 来源计划嵌套超出范围")
    collected = [] if collected is None else collected
    payload = path.read_bytes()
    value = json.loads(payload.decode("utf-8-sig"))
    _need((hashlib.sha256(payload).hexdigest() if raw else _canonical_hash(value)) == expected,
          "KiCad candidate 来源计划 SHA256 不符")
    _need(isinstance(value, dict) and value.get("schema_version") == 1 and value.get("kind") in
          set().union(*SOURCE_KINDS.values()), "KiCad candidate 来源计划无效")
    collected.append((payload, value))
    if value.get("kind") == "kicad-footprint-autoplace-plan":
        target = _plan_target(external(_plain_path(value["batch_plan_path"])), value["batch_plan_sha256"],
                              collected=collected, depth=depth + 1)
    elif value.get("kind") == "kicad-footprint-batch-candidate-plan":
        entries = value.get("entries")
        _need(isinstance(entries, list) and 2 <= len(entries) <= 200, "KiCad batch 来源计划条目无效")
        targets = [_plan_target(external(_plain_path(entry["plan_path"])), entry["plan_sha256"], raw=True,
                               collected=collected, depth=depth + 1) for entry in entries]
        _need(all(item == targets[0] for item in targets), "KiCad batch 来源工程不一致")
        _need(all(value["target"].get(role) == targets[0].get(role) for role in ("project", "schematic", "board")),
              "KiCad batch 来源工程身份不一致")
        target = targets[0]
    else:
        target = value.get("target")
    _need(isinstance(target, dict) and (target.get("project_inventory") or target.get("inventory")),
          "KiCad candidate 来源缺少完整工程 inventory")
    return target


def _source(manifest, report, artifacts):
    archived = manifest.parent / "plan.json"
    if any(relative == "plan.json" for relative, _, _ in artifacts):
        source = archived
    else:
        _need(isinstance(report.get("plan_path"), str), "KiCad candidate 缺少可核验来源计划")
        source = external(_plain_path(report["plan_path"]))
    collected = []
    target = _plan_target(source, report.get("plan_sha256"), collected=collected)
    _need(collected[0][1].get("kind") in SOURCE_KINDS[report["kind"]], "KiCad candidate 来源计划类型不符")
    context = collected[0][1].get("decision_context")
    _need(all(item.get("decision_context") is None or item["decision_context"] == context
              for _, item in collected), "KiCad candidate 来源计划链的共享决策上下文不一致")
    _need(report.get("decision_context") is None or report["decision_context"] == context,
          "KiCad candidate manifest 的共享决策上下文与来源计划不一致")
    _need(not report.get("source_target") or report["source_target"] == target,
          "KiCad candidate 来源 target 与归档计划不一致")
    return target, collected


def _changes(target, inventory, candidate_root, primary, project_name):
    _need(target.name == project_name and Path(primary).parent == Path("."),
          "KiCad apply 仅支持同主名的根目录主文档")
    before = {item["path"]: item["sha256"] for item in inventory}
    after = {item.relative_to(candidate_root).as_posix(): digest(item)
             for item in _released_project_files(candidate_root)}
    _need(before.keys() == after.keys(), "KiCad apply 候选新增/删除了工程或库文件，需独立扩展方案")
    _need(primary in before and Path(primary).suffix in {".kicad_sch", ".kicad_pcb"} and
          Path(primary).stem == target.stem, "KiCad apply 目标不是绑定的主文档")
    changed = [relative for relative in before if before[relative] != after[relative]]
    _need(changed == [primary], "KiCad apply 只允许主文档变化；其它工程/库变化或无变化均拒绝")
    return [{"path": primary, "before_sha256": before[primary], "after_sha256": after[primary]}]


def new_plan(manifest_path, project, *, decision_project=None, task_path=None,
             recommendation_ids=(), decision_ids=()):
    manifest, manifest_hash, report, artifacts, folder, primary, project_name = _candidate(manifest_path)
    source, source_plans = _source(manifest, report, artifacts)
    target = external(_plain_path(project))
    _need(target.is_file() and target.suffix == ".kicad_pro", "KiCad apply 目标必须是已有 .kicad_pro")
    _need(not (manifest.parent == target.parent or manifest.parent in target.parents or target.parent in manifest.parents),
          "KiCad apply 目标工程不得包含 candidate 或位于 candidate 内")
    inventory = _inventory(target.parent)
    expected = source.get("project_inventory", source.get("inventory"))
    _need(inventory == expected, "KiCad apply 目标工程/库与候选来源 inventory 不一致")
    _need(Path(source["project"]).name == project_name, "KiCad apply 来源工程主名不符")
    changes = _changes(target, inventory, manifest.parent / folder, primary, project_name)
    source_context = source_plans[0][1].get("decision_context")
    if source_context is not None:
        validate_decision_context(source_context)
    decision = source_context
    _need(not (task_path is not None or recommendation_ids or decision_ids) or decision_project is not None,
          "绑定任务/建议/决策时必须指定共享 project 记录")
    if decision_project is not None:
        decision = make_decision_context(decision_project, task_path=task_path,
                                         recommendation_ids=recommendation_ids, decision_ids=decision_ids)
        _need(source_context is None or decision == source_context,
              "candidate 已绑定另一份共享决策来源；请使用同一 project/task/decision 或生成新 candidate")
    else:
        _need(not task_path and not recommendation_ids and not decision_ids,
              "没有 decision-project 时不能单独指定 task/recommendation/decision")
    identifier = new_id("kicad-apply-plan")
    root = external(initialize() / "kicad-apply-plans" / identifier)
    root.mkdir(parents=True, exist_ok=False)
    try:
        release = export_candidate(manifest, root / "candidate")
        _need(read_json(root / "candidate/manifest.json")["candidate_manifest_sha256"] == manifest_hash,
              "KiCad apply 候选在归档期间变化")
        sources = []
        for index, (payload, _) in enumerate(source_plans):
            path = root / "source-plans" / f"{index:03d}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(payload)
            sources.append({"path": path.relative_to(root).as_posix(), "sha256": digest(path)})
        decision_evidence = archive_decision_evidence(decision, root)
        plan = {"schema_version": 1, "kind": "kicad-candidate-apply-plan", "backend": "kicad", "id": identifier,
                "created_at": now(), "target_project": str(target), "source_target": source,
                "project_inventory": inventory, "changes": changes, "source_plans": sources,
                "decision_context": decision,
                "decision_evidence": decision_evidence,
                "candidate_release_sha256": release["manifest_sha256"], "candidate_manifest_sha256": manifest_hash,
                "candidate_kind": report["kind"], "candidate_status": report["status"],
                "writes_editor": False, "limitations": LIMITATIONS}
        path = write_new(root / "plan.json", plan)
        review_plan(path)
        return path
    except Exception as exc:
        write_new(root / "incomplete.json", {"created_at": now(), "failure": f"{type(exc).__name__}: {exc}"})
        raise


def _archived_target(root, source_records, report):
    records = _records(root, source_records)
    values = [read_json(path) for _, _, path in records]
    _need(values[0].get("kind") in SOURCE_KINDS[report["candidate_kind"]] and
          _canonical_hash(values[0]) == report["plan_sha256"], "KiCad apply 归档来源计划不符")
    context = values[0].get("decision_context")
    _need(all(item.get("decision_context") is None or item["decision_context"] == context for item in values) and
          (report.get("decision_context") is None or report["decision_context"] == context),
          "KiCad apply 归档来源共享决策上下文不一致")
    cursor = 0

    def visit(expected, *, raw=False, depth=0):
        nonlocal cursor
        _need(depth <= 2 and cursor < len(values), "KiCad apply 来源计划链无效")
        index = cursor
        value = values[index]
        cursor += 1
        _need((records[index][1] if raw else _canonical_hash(value)) == expected and value.get("schema_version") == 1 and
              value.get("kind") in set().union(*SOURCE_KINDS.values()),
              "KiCad apply 归档来源计划链 SHA256 不符")
        if value.get("kind") == "kicad-footprint-autoplace-plan":
            return visit(value["batch_plan_sha256"], depth=depth + 1)
        if value.get("kind") == "kicad-footprint-batch-candidate-plan":
            targets = [visit(item["plan_sha256"], raw=True, depth=depth + 1) for item in value["entries"]]
            _need(targets and all(item == targets[0] for item in targets), "KiCad apply batch 来源不一致")
            _need(all(value["target"].get(role) == targets[0].get(role) for role in ("project", "schematic", "board")),
                  "KiCad apply batch 来源身份不一致")
            return targets[0]
        return value.get("target")

    target = visit(report["plan_sha256"])
    _need(cursor == len(values), "KiCad apply 归档来源计划有多余条目")
    return target


def _review_plan(plan_path, *, current):
    path = external(_plain_path(plan_path))
    _need(not (path.parent / "incomplete.json").exists(), "KiCad apply 计划归档未完成")
    plan_hash = digest(path)
    plan = read_json(path)
    _need(isinstance(plan, dict) and plan.get("schema_version") == 1 and
          plan.get("kind") == "kicad-candidate-apply-plan" and plan.get("backend") == "kicad" and
          plan.get("writes_editor") is False and plan.get("limitations") == LIMITATIONS,
          "KiCad apply plan 格式或边界无效")
    target = external(_plain_path(plan["target_project"], strict=current))
    _need(str(target) == plan["target_project"] and target.suffix == ".kicad_pro" and (not current or target.is_file()),
          "KiCad apply 目标工程无效")
    _need(target.parent not in path.parents and path.parent not in target.parents,
          "KiCad apply 目标与计划/证据目录不得相互嵌套")
    release_path = _bound_file(path.parent, "candidate/manifest.json")
    _need(digest(release_path) == plan["candidate_release_sha256"], "KiCad apply release SHA256 不符")
    release = review_release(release_path)
    candidate = read_json(path.parent / "candidate/evidence/candidate-manifest.json")
    _need(release["candidate_kind"] == plan["candidate_kind"] and
          release["candidate_status"] == plan["candidate_status"] and
          digest(path.parent / "candidate/evidence/candidate-manifest.json") == plan["candidate_manifest_sha256"],
          "KiCad apply candidate 绑定不符")
    candidate["candidate_kind"] = plan["candidate_kind"]
    source = _archived_target(path.parent, plan["source_plans"], candidate)
    _need(source == plan["source_target"] and isinstance(source, dict), "KiCad apply 来源 target 不符")
    decision = plan.get("decision_context")
    native_plan = read_json(_bound_file(path.parent, plan["source_plans"][0]["path"]))
    _need(native_plan.get("decision_context") is None or native_plan["decision_context"] == decision,
          "KiCad apply 不得丢失或替换来源计划的共享决策上下文")
    validate_decision_context(decision, check_files=current)
    if plan.get("decision_evidence") is not None:
        _records(path.parent, [value for value in plan["decision_evidence"].values() if value is not None])
        load_decision_evidence(decision, path.parent, plan["decision_evidence"])
    inventory = _inventory(target.parent) if current else plan["project_inventory"]
    _need(inventory == plan["project_inventory"] == source.get("project_inventory", source.get("inventory")),
          "KiCad apply 目标工程/库 inventory 已变化")
    project_name = Path(release["project_path"]).name
    primary = Path(release["primary_document"]).name
    _need(Path(source["project"]).name == project_name, "KiCad apply 来源主名不符")
    changes = _changes(target, inventory, path.parent / "candidate/project", primary, project_name)
    _need(changes == plan["changes"], "KiCad apply 修改范围或前后 SHA256 不符")
    _need(digest(path) == plan_hash, "KiCad apply 计划在复核期间变化")
    return {"valid": True, "kind": plan["kind"], "plan_path": str(path), "plan_sha256": plan_hash,
            "target_project": str(target), "target_is_source_project": str(target) == source["project"],
            "candidate_kind": plan["candidate_kind"], "candidate_status": plan["candidate_status"], "changes": changes,
            "decision_context": plan.get("decision_context"),
            "inventory_files_verified": len(inventory), "claimed": (path.parent / "claim.json").exists(),
            "approval_required": True, "writes_editor": False, "limitations": LIMITATIONS}


def review_plan(plan_path):
    return _review_plan(plan_path, current=True)


def approve_plan(plan_path, *, shown_plan_sha256, user_message, reference):
    review = review_plan(plan_path)
    _need(review["plan_sha256"] == shown_plan_sha256, "KiCad apply 计划与已展示版本不同")
    _need(not review["claimed"], "KiCad apply 计划已被领取，禁止重新认可或重放")
    _need(all(isinstance(item, str) and item.strip() for item in (user_message, reference)),
          "KiCad apply 必须记录具体认可原话和对话引用，不得自行编造")
    return write_new(Path(review["plan_path"]).parent / "approval.json", {
        "schema_version": 1, "kind": "kicad-candidate-apply-approval", "created_at": now(),
        "plan_path": review["plan_path"], "plan_sha256": shown_plan_sha256,
        "user_message": user_message, "reference": reference})


def _editor_processes(target_project):
    """Fail closed if process enumeration is unavailable; no user process is stopped."""
    names = {"kicad", "pcbnew", "eeschema"}
    if os.name == "nt":
        command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                   "$ErrorActionPreference='Stop'; Get-Process | Where-Object { $_.ProcessName -in "
                   "@('kicad','pcbnew','eeschema') } | ForEach-Object { "
                   "[pscustomobject]@{name=$_.ProcessName; title=$_.MainWindowTitle} } | ConvertTo-Json -Compress"]
    else:
        command = ["ps", "-A", "-o", "comm="]
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="strict",
                                timeout=15, check=True)
        if os.name == "nt":
            found = json.loads(result.stdout.lstrip("\ufeff")) if result.stdout.strip() else []
            found = [found] if isinstance(found, dict) else found
            _need(isinstance(found, list) and all(isinstance(item, dict) and
                  isinstance(item.get("name"), str) and isinstance(item.get("title", ""), str) for item in found),
                  "KiCad apply 进程枚举返回无效")
        else:
            found = [{"name": Path(item.strip()).name, "title": ""} for item in result.stdout.splitlines()]
        target_stem = Path(target_project).stem.casefold()
        blocked = []
        for item in found:
            if Path(item["name"]).stem.casefold() not in names:
                continue
            title = item.get("title", "").casefold().strip()
            if os.name == "nt":
                markers = (" — kicad", " - kicad", " — pcb editor", " - pcb editor",
                           " — schematic editor", " - schematic editor", " — eeschema", " - eeschema")
                named_window = any(marker in title and title.index(marker) > 0 for marker in markers)
                if named_window and target_stem not in title:
                    continue
            blocked.append(item["name"] + (" (" + item.get("title", "目标文档身份不明") + ")"))
        return sorted(set(blocked))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError("KiCad apply 无法确认所有 KiCad 编辑器已关闭") from exc


def _assert_offline(root, project_file, *, own_lock=None):
    processes = _editor_processes(project_file)
    _need(not processes, "KiCad apply 要求关闭目标或身份不明的 KiCad manager/编辑器：" + ", ".join(processes))
    for item in root.rglob("*"):
        _need(not (item.name.casefold().endswith(".lck") or item.name == ".easyeda-assist-apply.lock") or item == own_lock,
              "KiCad apply 发现 CAD/其它应用锁文件：" + item.name)


def _write_bytes(path, payload):
    with path.open("xb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def _observed_digest(path):
    try:
        return digest(path)
    except OSError:
        return None


def execute_plan(plan_path, approval_path):
    path = external(_plain_path(plan_path))
    _need(not (path.parent / "claim.json").exists(), "KiCad apply 计划已被领取，禁止重放")
    review = review_plan(path)
    approval_path = external(_plain_path(approval_path))
    approval = read_json(approval_path)
    _need(isinstance(approval, dict) and approval.get("schema_version") == 1 and
          approval.get("kind") == "kicad-candidate-apply-approval" and
          approval.get("plan_path") == str(path) and approval.get("plan_sha256") == review["plan_sha256"] and
          all(isinstance(approval.get(key), str) and approval[key].strip() for key in ("user_message", "reference")),
          "KiCad apply 缺少有效的具体方案认可")
    approval_hash = digest(approval_path)
    plan = read_json(path)
    root = Path(plan["target_project"]).parent
    _assert_offline(root, plan["target_project"])
    change = review["changes"][0]
    target = _bound_file(root, change["path"])
    candidate = _bound_file(path.parent, "candidate/project/" + change["path"])
    run = external(initialize() / "kicad-apply-executions" / new_id("kicad-apply"))
    run.mkdir(parents=True, exist_ok=False)
    claim = write_new(path.parent / "claim.json", {"kind": "kicad-candidate-apply-claim", "created_at": now(),
                      "plan_sha256": review["plan_sha256"], "execution_directory": str(run)})
    lock = root / ".easyeda-assist-apply.lock"
    locked = False
    replace_attempted = False
    replaced = False
    temporary = None
    result = {"schema_version": 1, "kind": "kicad-candidate-apply-execution", "created_at": now(),
              "plan_path": str(path), "plan_sha256": review["plan_sha256"], "target_project": str(root / Path(plan["target_project"]).name),
              "approval_path": str(approval_path), "approval_sha256": approval_hash, "claim_path": str(claim),
              "changes": [change], "writes_editor": False, "engineering_validation": "candidate-checks-only-review-still-required"}
    try:
        _write_bytes(lock, review["plan_sha256"].encode("ascii"))
        locked = True
        # Archive exactly what was recognized before touching the CAD document.
        for source, name, expected in ((path, "plan.json", review["plan_sha256"]),
                                       (approval_path, "approval.json", approval_hash)):
            _write_bytes(run / name, source.read_bytes())
            _need(digest(run / name) == expected, "KiCad apply 计划/认可在执行前变化")
        _need(_inventory(root) == plan["project_inventory"], "KiCad apply 写前工程/库已变化")
        old, new = target.read_bytes(), candidate.read_bytes()
        _need(hashlib.sha256(old).hexdigest() == change["before_sha256"] and
              hashlib.sha256(new).hexdigest() == change["after_sha256"], "KiCad apply 写前主文档 SHA256 不符")
        backup = run / "backup" / change["path"]
        backup.parent.mkdir(parents=True, exist_ok=False)
        _write_bytes(backup, old)
        _need(digest(backup) == change["before_sha256"], "KiCad apply 备份回读失败")
        result["backup_path"] = str(backup)
        temporary = target.with_name("." + target.name + "." + run.name + ".tmp")
        _write_bytes(temporary, new)
        os.chmod(temporary, stat.S_IMODE(target.stat().st_mode))
        _need(digest(temporary) == change["after_sha256"], "KiCad apply 临时文件回读失败")
        write_new(run / "intent.json", {**result, "temporary_file": str(temporary),
                                       "before_inventory": plan["project_inventory"]})
        _assert_offline(root, plan["target_project"], own_lock=lock)
        _need(review_plan(path)["plan_sha256"] == review["plan_sha256"] and digest(approval_path) == approval_hash,
              "KiCad apply 在写入前的最后复核失效")
        replace_attempted = True
        os.replace(temporary, target)
        replaced = True
        expected = [{"path": item["path"], "sha256": change["after_sha256"] if item["path"] == change["path"]
                     else item["sha256"]} for item in plan["project_inventory"]]
        observed = _inventory(root)
        write_new(run / "readback.json", {"created_at": now(), "expected": expected, "observed": observed})
        _need(observed == expected, "KiCad apply 写后工程/库 inventory 不符，保留现场，禁止自动回滚")
        _assert_offline(root, plan["target_project"], own_lock=lock)
        result.update(status="applied_and_verified", before_sha256=change["before_sha256"],
                      after_sha256=digest(target), inventory_files_verified=len(observed))
    except Exception as exc:
        result.update(status="failed_after_replace" if replaced else "replace_outcome_unknown" if replace_attempted
                      else "failed_before_replace", failure=f"{type(exc).__name__}: {exc}",
                      target_sha256_observed=_observed_digest(target))
        if temporary is not None:
            result["temporary_file"] = str(temporary)
    result.update(replace_attempted=replace_attempted, replacement_returned_success=replaced)
    result_path = write_new(run / "result.json", result)
    write_new(path.parent / "execution-receipt.json", {"schema_version": 1, "kind": "kicad-apply-execution-receipt",
              "created_at": now(), "plan_sha256": review["plan_sha256"], "result_path": str(result_path),
              "result_sha256": digest(result_path)})
    # Failures retain the project lock and one-shot claim, including after a
    # successful replacement whose readback failed. No automatic repair occurs.
    if result["status"] == "applied_and_verified" and locked:
        try:
            _need(lock.read_bytes() == review["plan_sha256"].encode("ascii"), "KiCad apply 锁身份已变化")
            lock.unlink()
        except (OSError, ValueError) as exc:
            warning = write_new(run / "lock-cleanup-failed.json", {"created_at": now(), "failure": str(exc)})
            result["lock_cleanup_warning"] = str(warning)
    return {**result, "result_path": str(result_path)}


def trace_execution(plan_path):
    """Return a read-only trace joining the KiCad run to shared decisions."""
    path = external(_plain_path(plan_path))
    # A completed application changes the target baseline by definition. Review
    # its immutable definition here, then compare the current target separately.
    review = _review_plan(path, current=False)
    plan = read_json(path)
    claim_path = path.parent / "claim.json"
    result = None
    result_path = None
    findings = []
    decision = plan.get("decision_context")
    if decision is not None:
        try:
            validate_decision_context(decision)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            findings.append({"scope": "decision_context", "message": str(exc)})
    if claim_path.is_file():
        claim = read_json(claim_path)
        _need(claim.get("kind") == "kicad-candidate-apply-claim" and
              claim.get("plan_sha256") == review["plan_sha256"],
              "KiCad apply claim 与计划不一致")
        run = external(_plain_path(claim.get("execution_directory", "")))
        if (run / "result.json").is_file():
            result_path = _bound_file(run, "result.json")
            result = read_json(result_path)
            _need(result.get("plan_sha256") == review["plan_sha256"] and
                  result.get("plan_path") == review["plan_path"],
                  "KiCad apply 执行结果与计划不一致")
            if (run / "plan.json").is_file():
                _need(digest(_bound_file(run, "plan.json")) == review["plan_sha256"],
                      "KiCad apply 归档计划 SHA256 不符")
            else:
                findings.append({"scope": "execution", "message": "执行未完成计划归档，请检查失败现场。"})
            receipt_path = path.parent / "execution-receipt.json"
            if receipt_path.is_file():
                receipt = read_json(receipt_path)
                _need(receipt.get("kind") == "kicad-apply-execution-receipt" and
                      receipt.get("plan_sha256") == review["plan_sha256"] and
                      receipt.get("result_path") == str(result_path) and
                      receipt.get("result_sha256") == digest(result_path), "KiCad apply result receipt SHA256 不符")
            else:
                findings.append({"scope": "execution", "message": "历史执行结果缺少 hash receipt，须独立复核。"})
    status = ("claimed_without_result" if claim_path.is_file() else "not_executed") if result is None else result.get("status", "unknown")
    expected = plan["project_inventory"]
    if status == "applied_and_verified":
        changed = {item["path"]: item["after_sha256"] for item in plan["changes"]}
        expected = [{"path": item["path"], "sha256": changed.get(item["path"], item["sha256"])} for item in expected]
    target_state = "unknown"
    try:
        if _inventory(Path(plan["target_project"]).parent) == expected:
            target_state = "matches_execution" if status == "applied_and_verified" else "matches_baseline"
        else:
            target_state = "changed"
        if target_state == "changed":
            findings.append({"scope": "target", "message": "当前工程与该计划预期版本不同；历史执行记录保留。"})
    except (OSError, ValueError) as exc:
        findings.append({"scope": "target", "message": str(exc)})
    if status == "applied_and_verified":
        next_actions = ["重新打开目标工程并复核 KiCad DRC、视觉、机械和制造约束。",
                        "将实际工程审核结论写入共享 project verification；文件应用本身不关闭工程验收。"]
    elif status == "not_executed":
        next_actions = ["先取得该应用计划的真实认可，再在目标 KiCad 工程关闭时执行。"]
    else:
        next_actions = ["检查 execution result、backup 和 lock 现场，人工决定恢复或修订计划；禁止自动重试。"]
    if any(item["scope"] == "decision_context" for item in findings):
        next_actions.insert(0, "共享决策/任务来源已变化，复核原建议、决策及受影响的后续操作。")
    return {"valid": True, "kind": "kicad-candidate-apply-trace", "plan_path": str(path),
            "plan_sha256": review["plan_sha256"], "target_project": review["target_project"],
            "candidate_kind": review["candidate_kind"], "candidate_status": review["candidate_status"],
            "decision_context": review.get("decision_context"), "execution_status": status,
            "origin_archive_available": plan.get("decision_evidence") is not None,
            "feedback_paths": [str(item) for item in sorted(
                external(data_root() / "drawing-feedback" / review["plan_sha256"]).glob("feedback-*.json"))],
            "claimed": claim_path.is_file(), "result_path": str(result_path) if result_path else None,
            "result": result, "engineering_verified": False, "next_actions": next_actions,
            "current_target_state": target_state, "needs_review": bool(findings), "findings": findings,
            "limitations": ["追踪只连接来源、计划和执行现场；不判定工程正确、ERC/DRC 或制造通过。",
                            "共享 project/task/decision 变化会使 review 失败，需重新生成或复核计划。"]}
