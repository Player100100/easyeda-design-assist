"""Build compact, hash-bound context packs from explicit task and evidence inputs."""
from __future__ import annotations

import json
import hashlib
from pathlib import Path

from .collaboration import _identifier, _nonempty, _require, _sha, canonical_sha256
from .contracts import validate_task
from .storage import external, now, read_json, write_new, initialize, new_id

CONTEXT_POLICY_VERSION = "explicit-segments-deduplicate-exact-v1"
MAX_SEGMENT_BYTES = 5 * 1024 * 1024
MAX_PACK_BYTES = 20 * 1024 * 1024


def task_summary(task: dict) -> str:
    """Keep only task-level instructions and state; CAD and datasheet bodies stay referenced."""
    record = {
        "task_id": task["id"],
        "mode": task["mode"],
        "pcb_phase": task.get("pcb_phase"),
        "goal": task["goal"],
        "constraints": task.get("constraints", []),
        "missing_inputs": task.get("missing_inputs", []),
        "sources": [{"id": item.get("id"), "kind": item.get("kind"),
                     "description": item.get("description"),
                     "sha256": item.get("snapshot_sha256") or item.get("sha256")}
                    for item in task.get("sources", [])],
        "workflow": task.get("workflow"),
        "checkpoint_records": task.get("checkpoint_records"),
    }
    return json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)


def _fingerprint_payload(pack: dict) -> dict:
    return {
        "schema_version": pack["schema_version"],
        "kind": pack["kind"],
        "project_id": pack["project_id"],
        "project_sha256": pack["project_sha256"],
        "task_id": pack["task_id"],
        "task_sha256": pack["task_sha256"],
        "role_id": pack["role_id"],
        "registry_snapshot": pack["registry_snapshot"],
        "policy_version": pack["policy_version"],
        "omitted_refs": pack["omitted_refs"],
        "segments": [{key: segment[key] for key in (
            "id", "purpose", "source_ref", "source_sha256", "content_sha256", "char_count", "utf8_bytes",
            "unique_char_count", "unique_utf8_bytes", "duplicate_of")}
                      for segment in pack["segments"]],
        "unique_content_characters": pack["unique_content_characters"],
        "unique_content_utf8_bytes": pack["unique_content_utf8_bytes"],
    }


def validate_context_pack(record: dict) -> None:
    fields = {"schema_version", "kind", "pack_id", "project_id", "project_sha256", "task_id", "task_sha256",
              "role_id", "registry_snapshot", "policy_version", "omitted_refs", "segments",
              "unique_content_characters", "unique_content_utf8_bytes",
              "created_at", "content_sha256", "record_sha256"}
    from .collaboration import _validate_record_header, record_sha256

    _validate_record_header(record, "context-pack", fields, "record_sha256")
    _identifier(record["pack_id"], "pack_id")
    _identifier(record["task_id"], "task_id")
    _require(record["project_id"] is None or isinstance(record["project_id"], str) and bool(record["project_id"]),
             "project_id 必须是非空字符串或 null")
    _sha(record["project_sha256"], "project_sha256", nullable=True)
    _sha(record["task_sha256"], "task_sha256")
    _require(record["role_id"] is None or isinstance(record["role_id"], str) and bool(record["role_id"]),
             "role_id 必须是非空字符串或 null")
    snapshot = record["registry_snapshot"]
    if snapshot is not None:
        snapshot_fields = {"registry_path", "registry_sha256", "registry_revision", "work_type", "role_id",
                           "route_status", "candidate_agent_ids", "dispatch_enabled"}
        _require(isinstance(snapshot, dict) and set(snapshot) == snapshot_fields,
                 "registry_snapshot 字段无效")
        _nonempty(snapshot["registry_path"], "registry_snapshot.registry_path")
        _sha(snapshot["registry_sha256"], "registry_snapshot.registry_sha256")
        _require(type(snapshot["registry_revision"]) is int and snapshot["registry_revision"] >= 0,
                 "registry_snapshot.registry_revision 无效")
        _nonempty(snapshot["work_type"], "registry_snapshot.work_type")
        _require(snapshot["role_id"] is None or isinstance(snapshot["role_id"], str),
                 "registry_snapshot.role_id 无效")
        _require(snapshot["route_status"] in {"resolved", "unresolved"}, "registry_snapshot.route_status 无效")
        _require(isinstance(snapshot["candidate_agent_ids"], list) and
                 all(isinstance(item, str) and item for item in snapshot["candidate_agent_ids"]),
                 "registry_snapshot.candidate_agent_ids 无效")
        _require(snapshot["dispatch_enabled"] is False, "当前不允许通过 ContextPack 自动分派 Agent")
    _nonempty(record["policy_version"], "policy_version")
    _require(isinstance(record["omitted_refs"], list), "omitted_refs 必须是数组")
    for item in record["omitted_refs"]:
        _require(isinstance(item, dict) and set(item) == {"id", "source_ref", "source_sha256", "reason"},
                 "omitted_ref 字段无效")
        _identifier(item["id"], "omitted_ref.id")
        _nonempty(item["source_ref"], "omitted_ref.source_ref")
        _sha(item["source_sha256"], "omitted_ref.source_sha256")
        _nonempty(item["reason"], "omitted_ref.reason")
    _sha(record["content_sha256"], "content_sha256")
    _require(record["content_sha256"] == canonical_sha256(_fingerprint_payload(record)),
             "ContextPack content_sha256 不匹配")
    _require(type(record["unique_content_characters"]) is int and record["unique_content_characters"] >= 0,
             "unique_content_characters 必须为非负整数")
    _require(type(record["unique_content_utf8_bytes"]) is int and record["unique_content_utf8_bytes"] >= 0,
             "unique_content_utf8_bytes 必须为非负整数")
    _require(isinstance(record["segments"], list) and bool(record["segments"]), "ContextPack 必须至少有一个 segment")
    ids = set()
    seen_content = {}
    unique_chars = 0
    unique_bytes = 0
    for segment in record["segments"]:
        segment_fields = {"id", "purpose", "source_ref", "source_sha256", "content_sha256", "text",
                          "char_count", "utf8_bytes", "unique_char_count", "unique_utf8_bytes", "duplicate_of"}
        _require(isinstance(segment, dict) and set(segment) == segment_fields, "ContextPack segment 字段无效")
        _identifier(segment["id"], "segment.id")
        _require(segment["id"] not in ids, "ContextPack segment id 重复")
        ids.add(segment["id"])
        _nonempty(segment["purpose"], "segment.purpose")
        _nonempty(segment["source_ref"], "segment.source_ref")
        _sha(segment["source_sha256"], "segment.source_sha256")
        _sha(segment["content_sha256"], "segment.content_sha256")
        _require(type(segment["char_count"]) is int and segment["char_count"] >= 0, "segment.char_count 无效")
        _require(type(segment["utf8_bytes"]) is int and segment["utf8_bytes"] >= 0, "segment.utf8_bytes 无效")
        if segment["duplicate_of"] is None:
            _require(isinstance(segment["text"], str), "原始 segment 必须携带实际文本")
            encoded = segment["text"].encode("utf-8")
            content_sha = canonical_sha256(segment["text"])
            _require(content_sha == segment["content_sha256"], "segment 正文哈希不匹配")
            _require(len(segment["text"]) == segment["char_count"] and len(encoded) == segment["utf8_bytes"],
                     "segment 正文字符数或 UTF-8 字节数不匹配")
            _require(segment["content_sha256"] not in seen_content,
                     "完全重复内容必须引用首个 segment，不能重复计入 ContextPack 正文")
            seen_content[segment["content_sha256"]] = segment["id"]
            _require(segment["unique_char_count"] == segment["char_count"] and
                     segment["unique_utf8_bytes"] == segment["utf8_bytes"],
                     "非重复 segment 的唯一正文计数不匹配")
            unique_chars += segment["char_count"]
            unique_bytes += segment["utf8_bytes"]
        else:
            _require(segment["text"] is None and segment["duplicate_of"] in ids and
                     segment["duplicate_of"] != segment["id"], "重复 segment 必须引用前序正文且不携带重复文本")
            original = next(item for item in record["segments"] if item["id"] == segment["duplicate_of"])
            _require(original["content_sha256"] == segment["content_sha256"], "重复 segment 正文哈希与源引用不一致")
            _require(segment["char_count"] == original["char_count"] and
                     segment["utf8_bytes"] == original["utf8_bytes"], "重复 segment 计数与原文不一致")
            _require(segment["unique_char_count"] == 0 and segment["unique_utf8_bytes"] == 0,
                     "重复 segment 不得再次计入正文规模")
    _require(unique_chars == record["unique_content_characters"] and
             unique_bytes == record["unique_content_utf8_bytes"], "ContextPack 聚合正文计数不匹配")


def build_context_pack(task_path: Path, *, project_path: Path | None = None, project_objects=(),
                       checkout_root: Path | None = None, role_id: str | None = None,
                       text_segments=(), evidence_files=(), include_task_context: bool = False) -> dict:
    from .collaboration import load_project_agent_registry

    task_path = Path(task_path).expanduser().resolve(strict=True)
    task = read_json(task_path)
    validate_task(task)
    raw_task = task_path.read_bytes()
    task_sha = hashlib.sha256(raw_task).hexdigest()
    task_binding = task.get("project_binding")
    if task_binding is not None:
        _require(isinstance(task_binding, dict) and set(task_binding) == {"project_id", "project_sha256"},
                 "task.project_binding 字段无效")
        _nonempty(task_binding["project_id"], "task.project_binding.project_id")
        _sha(task_binding["project_sha256"], "task.project_binding.project_sha256")
    project = None
    project_sha = None
    project_id = task_binding["project_id"] if task_binding else None
    if task_binding and project_path is None:
        raise ValueError("此任务绑定了项目；构建 ContextPack 时必须显式提供 --project")
    if project_path is not None:
        project_file = Path(project_path).expanduser().resolve(strict=True)
        project_bytes = project_file.read_bytes()
        project = json.loads(project_bytes.decode("utf-8-sig"))
        from .project import validate_project
        validate_project(project)
        project_sha = hashlib.sha256(project_bytes).hexdigest()
        if task_binding:
            _require(task_binding["project_id"] == project["id"], "task.project_binding 与当前 project id 不一致")
            _require(task_binding["project_sha256"] == project_sha,
                     "project.json 已变更；请基于当前 project revision 新建任务，避免静默混用")
        else:
            _nonempty(project.get("id"), "project.id")
        project_id = project["id"]
    elif project_id is not None:
        raise ValueError("项目绑定输入缺失")

    items = [{"id": "task", "purpose": "task-instructions", "source_ref": f"task:{task['id']}",
              "text": task_summary(task), "source_sha256": task_sha}]
    omitted_refs = []
    task_context = task.get("context")
    if task_context is not None:
        context_sha = canonical_sha256(task_context)
        context_text = json.dumps(task_context, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        if include_task_context:
            items.append({"id": "task-context", "purpose": "captured-context",
                          "source_ref": f"task:{task['id']}#context", "text": context_text,
                          "source_sha256": context_sha})
        else:
            omitted_refs.append({"id": "task-context", "source_ref": f"task:{task['id']}#context",
                                 "source_sha256": context_sha,
                                 "reason": "captured CAD context omitted by default; retrieve only required fields or explicitly include it"})
    for source in task.get("sources", []):
        source_sha = source.get("snapshot_sha256") or source.get("sha256")
        if source_sha:
            omitted_refs.append({"id": source["id"], "source_ref": f"task:{task['id']}#source:{source['id']}",
                                 "source_sha256": source_sha,
                                 "reason": "source artifact remains hash-bound and is not copied into the context body"})
    registry_snapshot = None
    role_templates = None
    if project is not None:
        from .project import SECTIONS
        project_summary = {
            "project_id": project["id"], "name": project["name"], "goal": project["goal"],
            "status": project["status"], "scope": project.get("scope", []),
            "assumptions": project.get("assumptions", []),
            "open_questions": project.get("open_questions", []),
            "pending_reviews": project.get("pending_reviews", []),
            "selected_decisions": [{key: decision.get(key) for key in ("id", "status", "statement", "rationale")
                                    if key in decision}
                                   for decision in project.get("decisions", [])
                                   if decision.get("status") == "selected"],
        }
        project_text = json.dumps(project_summary, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        items.append({"id": "project-summary", "purpose": "project-constraints",
                      "source_ref": f"project:{project['id']}", "text": project_text,
                      "source_sha256": project_sha})
        objects_seen = set()
        for reference in project_objects:
            _nonempty(reference, "project object reference")
            parts = reference.split("/", 1)
            _require(len(parts) == 2 and parts[0] in SECTIONS and parts[1],
                     "project object reference 必须是 section/id")
            _require(reference not in objects_seen, "project object reference 重复")
            objects_seen.add(reference)
            record = next((item for item in project.get(parts[0], []) if item.get("id") == parts[1]), None)
            _require(record is not None, f"project object 不存在：{reference}")
            items.append({"id": "project-object-" + canonical_sha256(reference)[:16],
                          "purpose": f"project-object:{reference}",
                          "source_ref": f"project:{project['id']}#{reference}",
                          "text": json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False),
                          "source_sha256": canonical_sha256(record)})

    work_type = {"datasheet": "datasheet_research", "selection": "component_selection",
                 "topology": "architecture", "schematic": "schematic_design",
                 "local-check": "verification"}.get(task["mode"],
                    "pcb_routing" if task.get("pcb_phase") == "routing" else "pcb_layout")
    if checkout_root is not None:
        _require(project is not None, "使用项目 registry 前必须通过 --project 绑定项目任务")
        _, _, binding, registry, registry_path = load_project_agent_registry(project_path, checkout_root)
        from .agent_registry import resolve_route
        resolved = resolve_route(registry, work_type)
        if role_id is not None:
            _require(role_id == resolved["role_id"], "role_id 与项目 registry 的工作类型路由不一致")
        role_id = resolved["role_id"]
        role_templates = registry["role_templates"]
        registry_snapshot = {"registry_path": binding["registry_path"],
                             "registry_sha256": hashlib.sha256(registry_path.read_bytes()).hexdigest(),
                             "registry_revision": registry["revision"], "work_type": work_type,
                             "role_id": resolved["role_id"], "route_status": resolved["status"],
                             "candidate_agent_ids": [item["id"] for item in resolved["candidate_agents"]],
                             "dispatch_enabled": False}
    elif role_id is None:
        role_id = {"datasheet": "evidence_analyst", "selection": "component_selection_analyst",
                   "topology": "architecture_designer", "schematic": "schematic_designer",
                   "pcb": "pcb_routing_designer" if task.get("pcb_phase") == "routing" else "pcb_layout_designer",
                   "local-check": "verification_analyst"}[task["mode"]]

    if role_id is not None:
        from .agent_registry import ROLE_TEMPLATES
        from .guidance import _role_knowledge
        role_templates = role_templates or ROLE_TEMPLATES
        template = role_templates.get(role_id)
        _require(template is not None, "ContextPack role_id 必须在本项目已知专家模板中定义")
        if task["mode"] != "pcb":
            guide_path = Path(__file__).resolve().parents[2] / "docs" / "playbooks" / (task["mode"] + ".md")
            guide_raw = guide_path.read_bytes()
            items.append({"id": "mode-playbook", "purpose": "engineering-method",
                          "source_ref": f"docs:{guide_path.relative_to(Path(__file__).resolve().parents[2]).as_posix()}",
                          "text": guide_raw.decode("utf-8"), "source_sha256": hashlib.sha256(guide_raw).hexdigest()})
        knowledge = _role_knowledge(role_id, role_templates)
        if knowledge:
            items.append({"id": "expert-knowledge", "purpose": "role-knowledge",
                          "source_ref": f"role:{role_id}", "text": knowledge,
                          "source_sha256": canonical_sha256(knowledge)})
    for item in text_segments:
        _require(isinstance(item, dict) and set(item) == {"id", "purpose", "source_ref", "source_sha256", "text"},
                 "text_segment 必须含 id/purpose/source_ref/source_sha256/text")
        segment_id, purpose = item["id"], item["purpose"]
        _identifier(segment_id, "segment id")
        _nonempty(purpose, "segment purpose")
        _nonempty(item["source_ref"], "segment source_ref")
        _sha(item["source_sha256"], "segment source_sha256")
        _require(isinstance(item["text"], str), "text_segment.text 必须是字符串")
        items.append(dict(item))
    for segment_id, purpose, source_path in evidence_files:
        _identifier(segment_id, "segment id")
        _nonempty(purpose, "segment purpose")
        source = Path(source_path).expanduser().resolve(strict=True)
        _require(source.is_file(), f"context segment 必须是文件：{source}")
        raw = source.read_bytes()
        _require(len(raw) <= MAX_SEGMENT_BYTES, f"context segment 超过 {MAX_SEGMENT_BYTES} bytes；请拆分并只选需要的内容")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError(f"context segment 必须为 UTF-8 文本；二进制证据请仅记录引用：{source}") from exc
        source_sha = hashlib.sha256(raw).hexdigest()
        items.append({"id": segment_id, "purpose": purpose,
                      "source_ref": f"file:{source.name}#sha256={source_sha}",
                      "text": text, "source_sha256": source_sha})

    ids = [item["id"] for item in items]
    _require(len(ids) == len(set(ids)), "segment id 重复，task 是保留 ID")
    segments_out = []
    seen_content = {}
    unique_chars = 0
    unique_bytes = 0
    total_bytes = 0
    for item in items:
        text = item["text"]
        encoded = text.encode("utf-8")
        total_bytes += len(encoded)
        _require(total_bytes <= MAX_PACK_BYTES, f"ContextPack 超过 {MAX_PACK_BYTES} bytes；请精简显式选入的材料")
        content_sha = canonical_sha256(text)
        duplicate_of = seen_content.get(content_sha)
        if duplicate_of is None:
            seen_content[content_sha] = item["id"]
            unique_chars += len(text)
            unique_bytes += len(encoded)
            unique_chars_for_segment, unique_bytes_for_segment = len(text), len(encoded)
            stored_text = text
        else:
            unique_chars_for_segment, unique_bytes_for_segment = 0, 0
            stored_text = None
        segments_out.append({
            "id": item["id"], "purpose": item["purpose"],
            "source_ref": item["source_ref"], "source_sha256": item["source_sha256"],
            "content_sha256": content_sha, "text": stored_text,
            "char_count": len(text), "utf8_bytes": len(encoded),
            "unique_char_count": unique_chars_for_segment,
            "unique_utf8_bytes": unique_bytes_for_segment,
            "duplicate_of": duplicate_of,
        })

    pack = {
        "schema_version": 1,
        "kind": "context-pack",
        "pack_id": new_id("context-pack"),
        "project_id": project_id,
        "project_sha256": project_sha,
        "task_id": task["id"],
        "task_sha256": task_sha,
        "role_id": role_id,
        "registry_snapshot": registry_snapshot,
        "policy_version": CONTEXT_POLICY_VERSION,
        "omitted_refs": omitted_refs,
        "segments": segments_out,
        "unique_content_characters": unique_chars,
        "unique_content_utf8_bytes": unique_bytes,
        "created_at": now(),
        "content_sha256": canonical_sha256({
            "schema_version": 1, "kind": "context-pack", "project_id": project_id,
            "project_sha256": project_sha,
            "task_id": task["id"], "task_sha256": task_sha,
            "role_id": role_id, "registry_snapshot": registry_snapshot,
            "policy_version": CONTEXT_POLICY_VERSION,
            "omitted_refs": omitted_refs,
            "segments": [{key: segment[key] for key in (
                "id", "purpose", "source_ref", "source_sha256", "content_sha256", "char_count", "utf8_bytes",
                "unique_char_count", "unique_utf8_bytes", "duplicate_of")}
                          for segment in segments_out],
            "unique_content_characters": unique_chars,
            "unique_content_utf8_bytes": unique_bytes,
        }),
    }
    from .collaboration import seal_record
    pack = seal_record(pack)
    validate_context_pack(pack)
    return pack


def save_context_pack(pack: dict) -> Path:
    validate_context_pack(pack)
    path = external(initialize() / "context-packs" / pack["task_id"] / f"{pack['pack_id']}.json")
    return write_new(path, pack)
