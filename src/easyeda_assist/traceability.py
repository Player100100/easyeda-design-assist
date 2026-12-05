"""Immutable links between engineering advice, a plan and its execution evidence."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .contracts import validate_task
from .storage import data_root, digest, external, read_json


def canonical_digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def task_reference(path, recommendation_ids):
    path = external(Path(path))
    raw = path.read_bytes()
    task = json.loads(raw.decode("utf-8-sig"))
    validate_task(task)
    if not recommendation_ids or len(recommendation_ids) != len(set(recommendation_ids)):
        raise ValueError("必须明确选择不重复的 recommendation ID")
    suggestions = {r["id"]: r for r in task["recommendations"]}
    if any(rid not in suggestions for rid in recommendation_ids):
        raise ValueError("任务中不存在指定建议")
    if task["missing_inputs"] or any(suggestions[rid]["status"] == "needs_input" for rid in recommendation_ids):
        raise ValueError("当前建议仍有关键缺项，先补依据再生成操作方案")
    return {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(), "task_id": task["id"],
            "recommendations": [{"id": rid, "sha256": canonical_digest(suggestions[rid])} for rid in recommendation_ids]}


def validate_origin(project, origin, check_files=True):
    if not isinstance(origin, dict) or set(origin) != {"task", "decisions"}:
        raise ValueError("origin 必须包含 task 和 decisions")
    decisions = origin["decisions"]
    if not isinstance(decisions, list) or any(not isinstance(item, dict) or set(item) != {"id", "sha256"} for item in decisions):
        raise ValueError("origin.decisions 格式无效")
    if any(not isinstance(item["id"], str) for item in decisions) or len({x["id"] for x in decisions}) != len(decisions):
        raise ValueError("决策引用 ID 无效或重复")
    available = {item["id"]: item for item in project["decisions"]}
    for item in decisions:
        sha = item["sha256"]
        if not isinstance(sha, str) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise ValueError("决策引用摘要无效")
        if check_files and (item["id"] not in available or canonical_digest(available[item["id"]]) != sha):
            raise ValueError("原工程决策已变化或不存在，须复核方案")
    ref = origin["task"]
    if ref is None:
        return
    if not isinstance(ref, dict) or set(ref) != {"path", "sha256", "task_id", "recommendations"}:
        raise ValueError("origin.task 格式无效")
    if not isinstance(ref["path"], str) or not Path(ref["path"]).is_absolute():
        raise ValueError("任务引用必须是外部绝对路径")
    if not isinstance(ref["task_id"], str) or not ref["task_id"].strip():
        raise ValueError("任务引用缺少 task_id")
    refs = ref["recommendations"]
    if not isinstance(refs, list) or not refs or any(
        not isinstance(x, dict) or set(x) != {"id", "sha256"} or not isinstance(x["id"], str) for x in refs
    ):
        raise ValueError("建议引用格式无效")
    for sha in [ref["sha256"], *(x["sha256"] for x in refs), *(x["sha256"] for x in decisions)]:
        if not isinstance(sha, str) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise ValueError("origin 引用摘要无效")
    if check_files and task_reference(ref["path"], [x["id"] for x in refs]) != ref:
        raise ValueError("原任务或建议依据已变化，须复核方案")


def make_origin(project, task_path=None, recommendation_ids=(), decision_ids=()):
    if task_path is None and recommendation_ids:
        raise ValueError("指定建议 ID 需要 task_path")
    if len(decision_ids) != len(set(decision_ids)):
        raise ValueError("决策引用不得重复")
    available = {item["id"]: item for item in project["decisions"]}
    if any(did not in available for did in decision_ids):
        raise ValueError("项目中不存在指定决策")
    return {"task": task_reference(task_path, recommendation_ids) if task_path is not None else None,
            "decisions": [{"id": did, "sha256": canonical_digest(available[did])} for did in decision_ids]}


def execution_project_digest(project):
    """Version 2 excludes progress metadata; all unknown/design fields stay bound."""
    ignored = {"created_at", "updated_at", "status", "change_log", "review_records", "pending_reviews"}
    value = {k: v for k, v in project.items() if k not in ignored}
    value["tasks"] = [{k: v for k, v in task.items() if k != "status"} for task in project["tasks"]]
    return canonical_digest(value)


def make_decision_context(project_path, *, task_path=None, recommendation_ids=(), decision_ids=()):
    """Bind an execution provider to the existing decision model, not a copy of it."""
    from .project import validate_project

    path = external(Path(project_path).expanduser().resolve(strict=True))
    project = read_json(path)
    validate_project(project)
    return {"project_path": str(path), "project_id": project["id"],
            "project_sha256": execution_project_digest(project),
            "origin": make_origin(project, task_path, recommendation_ids, decision_ids)}


def validate_decision_context(context, *, check_files=True):
    from .project import validate_project

    if context is None:
        return None
    if not isinstance(context, dict) or set(context) != {"project_path", "project_id", "project_sha256", "origin"}:
        raise ValueError("共享决策上下文格式无效")
    value = context["project_path"]
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError("共享项目路径必须是绝对路径")
    if not isinstance(context["project_id"], str) or not context["project_id"].strip() or \
            not isinstance(context["project_sha256"], str) or len(context["project_sha256"]) != 64 or \
            any(char not in "0123456789abcdef" for char in context["project_sha256"]):
        raise ValueError("共享项目 ID/摘要无效")
    validate_origin({"decisions": []}, context["origin"], check_files=False)
    if not check_files:
        return None
    path = external(Path(value).expanduser().resolve(strict=True))
    project = read_json(path)
    validate_project(project)
    if project["id"] != context["project_id"] or execution_project_digest(project) != context["project_sha256"]:
        raise ValueError("共享项目决策上下文已变化；须重新复核 CAD 方案")
    validate_origin(project, context["origin"])
    return project


def load_decision_evidence(context, root, records):
    """Read frozen decision inputs without requiring their original files to exist."""
    from .project import validate_project

    validate_decision_context(context, check_files=False)
    if context is None or not isinstance(records, dict) or set(records) != {"project", "task"}:
        raise ValueError("共享决策归档格式无效")
    values = {}
    for role in ("project", "task"):
        record = records[role]
        required = role == "project" or context["origin"]["task"] is not None
        if not required and record is None:
            values[role] = None
            continue
        expected_path = "decision-evidence/" + role + ".json"
        if not isinstance(record, dict) or set(record) != {"path", "sha256"} or record["path"] != expected_path:
            raise ValueError("共享决策归档路径或格式无效")
        path = Path(root) / expected_path
        if path.is_symlink() or path.parent.is_symlink() or digest(path) != record["sha256"]:
            raise ValueError("共享决策归档 SHA256 不符")
        values[role] = read_json(path)
    project, task = values["project"], values["task"]
    validate_project(project)
    if project["id"] != context["project_id"] or execution_project_digest(project) != context["project_sha256"]:
        raise ValueError("共享项目归档与决策上下文不一致")
    validate_origin(project, context["origin"], check_files=False)
    available = {item["id"]: item for item in project["decisions"]}
    if any(canonical_digest(available.get(item["id"])) != item["sha256"]
           for item in context["origin"]["decisions"]):
        raise ValueError("共享项目归档的决策摘要不符")
    ref = context["origin"]["task"]
    if ref is not None:
        if (records["task"]["sha256"] != ref["sha256"] or not isinstance(task, dict) or
                task.get("id") != ref["task_id"]):
            raise ValueError("共享任务归档与来源不一致")
        suggestions = {item["id"]: item for item in task["recommendations"]}
        if any(canonical_digest(suggestions.get(item["id"])) != item["sha256"]
               for item in ref["recommendations"]):
            raise ValueError("共享建议归档与来源不一致")
    elif task is not None:
        raise ValueError("没有任务来源时不得附带任务归档")
    return values


def archive_decision_evidence(context, root):
    """Freeze the existing model's raw inputs, without creating a second decision model."""
    validate_decision_context(context)
    if context is None:
        return None
    root = external(Path(root))
    records = {"project": None, "task": None}
    paths = {"project": context["project_path"], "task": None}
    if context["origin"]["task"] is not None:
        paths["task"] = context["origin"]["task"]["path"]
    for role, value in paths.items():
        if value is None:
            continue
        path = root / "decision-evidence" / (role + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(external(Path(value)).read_bytes())
        records[role] = {"path": path.relative_to(root).as_posix(), "sha256": digest(path)}
    load_decision_evidence(context, root, records)
    validate_decision_context(context)
    return records


def plan_trace(project, plan):
    from .drawing import review_drawing_plan
    review = review_drawing_plan(project, plan)
    problems = []
    try:
        validate_origin(project, plan.get("origin", {"task": None, "decisions": []}))
    except (OSError, ValueError) as exc:
        problems.append(str(exc))
    run_dir = external(data_root() / "drawing-executions" / review["plan_sha256"])
    result_path = run_dir / "result.json"
    result = read_json(result_path) if result_path.is_file() else None
    if result is not None and (result.get("plan_sha256", review["plan_sha256"]) != review["plan_sha256"] or
                               result.get("project_id", project["id"]) != project["id"]):
        raise ValueError("执行结果与当前计划身份不一致")
    return {"project_id": project["id"], "plan_sha256": review["plan_sha256"], "origin": plan.get("origin"),
            "needs_review": bool(problems), "findings": problems,
            "claimed": (run_dir / "claim.json").is_file(),
            "result_path": str(result_path) if result is not None else None, "result": result,
            "feedback_paths": [str(path) for path in sorted(
                external(data_root() / "drawing-feedback" / review["plan_sha256"]).glob("feedback-*.json"))],
            "engineering_validation": "not-established-by-cad-execution"}
