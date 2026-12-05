"""Versioned collaboration records and explicit project-to-registry binding.

These contracts describe work and evidence. They do not invoke clients,
dispatch subagents, grant tools, or authorize CAD writes.
"""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import subprocess
import uuid

from .storage import digest, new_id, now, read_json
from .contracts import validate_task

SCHEMA_VERSION = 1
RECORD_KINDS = {
    "project-agent-binding", "task-packet", "task-result", "context-pack",
    "model-run", "layer-state", "primary-agent-lease", "primary-agent-event",
}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$")
_LAYERS = {"L0", "L1", "L2", "L3", "L4", "L5",
           "datasheet", "selection", "topology", "schematic", "pcb_layout", "pcb_routing", "local-check"}
_TASK_RESULT_STATUSES = {"completed", "needs_input", "blocked", "rejected", "failed"}
_LAYER_STATUSES = {"planned", "in_progress", "needs_review", "blocked", "complete", "deferred"}
_MODEL_RUN_STATUSES = {"completed", "partial", "failed", "cancelled"}
_EXECUTOR_KINDS = {"client_agent", "model_api", "agent_service", "manual"}
_USAGE_SOURCES = {"provider_reported", "client_reported", "manual_entry", "unknown"}
_LEASE_STATUSES = {"active", "released", "handed_off"}
_LEASE_EVENTS = {"claimed", "heartbeat", "released", "handed_off", "expired_takeover"}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _nonempty(value, label: str) -> None:
    _require(isinstance(value, str) and bool(value.strip()), f"{label} 必须是非空字符串")


def _identifier(value, label: str) -> None:
    _require(isinstance(value, str) and bool(_ID.fullmatch(value)), f"{label} 格式无效")


def _sha(value, label: str, *, nullable: bool = False) -> None:
    _require((nullable and value is None) or (isinstance(value, str) and bool(_SHA256.fullmatch(value))),
             f"{label} 必须是小写 SHA256" + (" 或 null" if nullable else ""))


def _strings(value, label: str) -> None:
    _require(isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value),
             f"{label} 必须是字符串数组")
    _require(len(value) == len(set(value)), f"{label} 不允许重复")


def canonical_sha256(value) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                         allow_nan=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def record_sha256(record: dict, field: str = "record_sha256") -> str:
    unsigned = {key: value for key, value in record.items() if key != field}
    return canonical_sha256(unsigned)


def seal_record(record: dict, field: str = "record_sha256") -> dict:
    sealed = deepcopy(record)
    sealed[field] = record_sha256(sealed, field)
    return sealed


def _validate_record_header(record: dict, kind: str, fields: set[str], hash_field: str) -> None:
    _require(isinstance(record, dict), f"{kind} 必须是 JSON 对象")
    _require(set(record) == fields, f"{kind} 字段不符合 schema_version={SCHEMA_VERSION}")
    _require(type(record.get("schema_version")) is int and record["schema_version"] == SCHEMA_VERSION,
             f"{kind} schema_version 无效")
    _require(record.get("kind") == kind, f"{kind} kind 无效")
    _nonempty(record.get("created_at"), f"{kind}.created_at")
    _sha(record.get(hash_field), f"{kind}.{hash_field}")
    _require(record[hash_field] == record_sha256(record, hash_field), f"{kind} 内容哈希不匹配")


def validate_project_agent_binding(record: dict) -> None:
    fields = {"schema_version", "kind", "project_id", "registry_path", "created_at", "record_sha256"}
    _validate_record_header(record, "project-agent-binding", fields, "record_sha256")
    _identifier(record["project_id"], "project_id")
    _nonempty(record["registry_path"], "registry_path")
    relative = PurePosixPath(record["registry_path"])
    windows = PureWindowsPath(record["registry_path"])
    _require(not relative.is_absolute() and not windows.is_absolute() and
             all(part not in {"", ".", ".."} for part in relative.parts) and
             "\\" not in record["registry_path"],
             "registry_path 必须是 checkout 内的安全 POSIX 相对路径")


def validate_task_packet(record: dict) -> None:
    fields = {"schema_version", "kind", "packet_id", "project_id", "task_id", "task_sha256",
              "work_type", "layer", "role_id", "context_pack_sha256", "input_refs", "constraints",
              "excluded_content", "output_schema", "execution_policy", "created_at", "record_sha256"}
    _validate_record_header(record, "task-packet", fields, "record_sha256")
    _identifier(record["packet_id"], "packet_id")
    _identifier(record["task_id"], "task_id")
    _identifier(record["project_id"], "project_id") if record["project_id"] is not None else None
    _sha(record["task_sha256"], "task_sha256")
    _sha(record["context_pack_sha256"], "context_pack_sha256")
    _nonempty(record["work_type"], "work_type")
    _require(record["layer"] in _LAYERS, "layer 无效")
    _require(record["role_id"] is None or isinstance(record["role_id"], str) and bool(record["role_id"].strip()),
             "role_id 必须是非空字符串或 null")
    _strings(record["constraints"], "constraints")
    _strings(record["excluded_content"], "excluded_content")
    _require(isinstance(record["input_refs"], list), "input_refs 必须是数组")
    seen = set()
    for item in record["input_refs"]:
        _require(isinstance(item, dict) and set(item) == {"id", "kind", "sha256"}, "input_ref 字段无效")
        _identifier(item["id"], "input_ref.id")
        _nonempty(item["kind"], "input_ref.kind")
        _sha(item["sha256"], "input_ref.sha256")
        _require(item["id"] not in seen, "input_refs id 重复")
        seen.add(item["id"])
    output = record["output_schema"]
    expected_output = {"required": ["summary", "evidence_refs", "assumptions", "risks", "validation_steps", "unknowns"],
                       "format": "structured-json-v1"}
    _require(output == expected_output, "output_schema 不符合 structured-json-v1")
    policy = record["execution_policy"]
    _require(policy == {"dispatch": "manual", "subagents_enabled": False, "cad_write": False},
             "当前 TaskPacket 必须保持人工执行、禁止子 Agent 调度和 CAD 写入")


def validate_task_result(record: dict) -> None:
    fields = {"schema_version", "kind", "result_id", "packet_id", "packet_sha256", "status", "summary",
              "evidence_refs", "assumptions", "risks", "validation_steps", "unknowns", "author", "created_at",
              "record_sha256"}
    _validate_record_header(record, "task-result", fields, "record_sha256")
    for key in ("result_id", "packet_id"):
        _identifier(record[key], key)
    _sha(record["packet_sha256"], "packet_sha256")
    _require(record["status"] in _TASK_RESULT_STATUSES, "task-result status 无效")
    _nonempty(record["summary"], "summary")
    for key in ("assumptions", "risks", "validation_steps", "unknowns"):
        _strings(record[key], key)
    _require(isinstance(record["evidence_refs"], list), "evidence_refs 必须是数组")
    for item in record["evidence_refs"]:
        _require(isinstance(item, dict) and set(item) == {"id", "sha256"}, "evidence_ref 字段无效")
        _identifier(item["id"], "evidence_ref.id")
        _sha(item["sha256"], "evidence_ref.sha256")
    author = record["author"]
    _require(isinstance(author, dict) and set(author) == {"kind", "id"}, "author 字段无效")
    _require(author["kind"] in _EXECUTOR_KINDS, "author.kind 无效")
    _identifier(author["id"], "author.id")


def validate_layer_state(record: dict) -> None:
    fields = {"schema_version", "kind", "state_id", "project_id", "task_id", "layer", "work_type", "status",
              "depends_on", "input_refs", "output_refs", "checkpoint_id", "checkpoint_status", "created_at",
              "record_sha256"}
    _validate_record_header(record, "layer-state", fields, "record_sha256")
    for key in ("state_id", "project_id", "task_id"):
        _identifier(record[key], key)
    _require(record["layer"] in _LAYERS, "layer 无效")
    _nonempty(record["work_type"], "work_type")
    _require(record["status"] in _LAYER_STATUSES, "layer-state status 无效")
    _strings(record["depends_on"], "depends_on")
    _strings(record["input_refs"], "input_refs")
    _strings(record["output_refs"], "output_refs")
    _require(record["checkpoint_id"] is None or isinstance(record["checkpoint_id"], str), "checkpoint_id 无效")
    _require(record["checkpoint_status"] in {None, "pending", "passed", "rejected", "deferred"},
             "checkpoint_status 无效")
    _require((record["checkpoint_id"] is None) == (record["checkpoint_status"] is None),
             "checkpoint_id 与 checkpoint_status 必须同时提供")
    if record["status"] == "complete" and record["checkpoint_status"] not in {None, "passed"}:
        raise ValueError("有人工检查点的 layer 只有 passed 后才能标记 complete")


def _timestamp(value, label: str) -> datetime:
    _nonempty(value, label)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} 必须是 ISO 8601 时间") from exc
    _require(parsed.tzinfo is not None, f"{label} 必须包含时区")
    return parsed.astimezone(timezone.utc)


def validate_primary_lease(record: dict) -> None:
    fields = {"schema_version", "kind", "project_id", "lease_id", "owner_agent_id", "project_sha256",
              "client_session_id", "registry_path", "registry_sha256", "registry_revision", "epoch", "ttl_seconds", "acquired_at",
              "heartbeat_at", "expires_at", "task_ref", "context_pack_sha256", "status", "created_at",
              "record_sha256"}
    fields.add("handoff_to_agent_id")
    _validate_record_header(record, "primary-agent-lease", fields, "record_sha256")
    for key in ("project_id", "lease_id", "owner_agent_id"):
        _identifier(record[key], key)
    _sha(record["project_sha256"], "project_sha256")
    _nonempty(record["registry_path"], "registry_path")
    _safe_relative_path(record["registry_path"])
    _require(record["client_session_id"] is None or isinstance(record["client_session_id"], str),
             "client_session_id 必须为字符串或 null")
    _sha(record["registry_sha256"], "registry_sha256")
    _require(type(record["registry_revision"]) is int and record["registry_revision"] >= 0,
             "registry_revision 无效")
    _require(type(record["epoch"]) is int and record["epoch"] >= 1, "epoch 无效")
    _require(type(record["ttl_seconds"]) is int and 1 <= record["ttl_seconds"] <= 3600,
             "ttl_seconds 必须为 1–3600 的整数")
    acquired = _timestamp(record["acquired_at"], "acquired_at")
    heartbeat = _timestamp(record["heartbeat_at"], "heartbeat_at")
    expires = _timestamp(record["expires_at"], "expires_at")
    _require(acquired <= heartbeat < expires, "primary lease 时间顺序无效")
    _require(expires - heartbeat <= timedelta(seconds=record["ttl_seconds"]),
             "primary lease expires_at 超过声明 TTL")
    _require(record["status"] in _LEASE_STATUSES, "primary lease status 无效")
    task_ref = record["task_ref"]
    if task_ref is not None:
        _require(isinstance(task_ref, dict) and set(task_ref) == {"task_id", "task_sha256"}, "task_ref 字段无效")
        _identifier(task_ref["task_id"], "task_ref.task_id")
        _sha(task_ref["task_sha256"], "task_ref.task_sha256")
    _sha(record["context_pack_sha256"], "context_pack_sha256", nullable=True)
    _require(record["handoff_to_agent_id"] is None or isinstance(record["handoff_to_agent_id"], str),
             "handoff_to_agent_id 必须是字符串或 null")
    _require((record["status"] == "handed_off") == (record["handoff_to_agent_id"] is not None),
             "只有 handed_off lease 可以绑定 handoff_to_agent_id")


def validate_primary_event(record: dict) -> None:
    fields = {"schema_version", "kind", "event_id", "project_id", "lease_id", "actor_agent_id", "target_agent_id",
              "event", "created_at", "previous_record_sha256", "record_sha256"}
    _validate_record_header(record, "primary-agent-event", fields, "record_sha256")
    for key in ("event_id", "project_id", "lease_id", "actor_agent_id"):
        _identifier(record[key], key)
    _require(record["event"] in _LEASE_EVENTS, "primary event 无效")
    _require(record["target_agent_id"] is None or isinstance(record["target_agent_id"], str),
             "target_agent_id 必须是字符串或 null")
    if record["target_agent_id"] is not None:
        _identifier(record["target_agent_id"], "target_agent_id")
    _sha(record["previous_record_sha256"], "previous_record_sha256", nullable=True)


def validate_model_run(record: dict) -> None:
    fields = {"schema_version", "kind", "model_run_id", "project_id", "task_id", "context_pack_sha256",
              "executor_kind", "executor_id", "provider", "model_id", "status", "usage_source", "usage",
              "tool_calls", "latency_ms", "cost_usd", "benchmark_case_id", "fallback_from_run_id",
              "fallback_reason", "failure_class", "response_validation", "created_at", "record_sha256"}
    _validate_record_header(record, "model-run", fields, "record_sha256")
    _identifier(record["model_run_id"], "model_run_id")
    _identifier(record["task_id"], "task_id")
    _identifier(record["project_id"], "project_id") if record["project_id"] is not None else None
    _sha(record["context_pack_sha256"], "context_pack_sha256")
    _require(record["executor_kind"] in _EXECUTOR_KINDS, "executor_kind 无效")
    _identifier(record["executor_id"], "executor_id")
    _nonempty(record["provider"], "provider")
    _nonempty(record["model_id"], "model_id")
    _require(record["status"] in _MODEL_RUN_STATUSES, "model-run status 无效")
    _require(record["usage_source"] in _USAGE_SOURCES, "usage_source 无效")
    usage = record["usage"]
    _require(isinstance(usage, dict) and set(usage) == {"input_tokens", "output_tokens", "cached_input_tokens"},
             "usage 字段无效")
    for key, value in usage.items():
        _require(value is None or type(value) is int and value >= 0, f"usage.{key} 必须是非负整数或 null")
    _require(record["usage_source"] != "unknown" or all(value is None for value in usage.values()),
             "unknown usage_source 不得声明 token 数")
    _require(usage["cached_input_tokens"] is None or usage["input_tokens"] is None or
             usage["cached_input_tokens"] <= usage["input_tokens"],
             "cached_input_tokens 不得大于已报告 input_tokens")
    for key in ("tool_calls", "latency_ms"):
        value = record[key]
        _require(value is None or type(value) is int and value >= 0, f"{key} 必须是非负整数或 null")
    cost = record["cost_usd"]
    _require(cost is None or isinstance(cost, str) and bool(re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]{1,12})?", cost)),
             "cost_usd 必须是非负十进制字符串或 null")
    _require(record["benchmark_case_id"] is None or isinstance(record["benchmark_case_id"], str),
             "benchmark_case_id 必须是字符串或 null")
    _require(record["fallback_from_run_id"] is None or isinstance(record["fallback_from_run_id"], str),
             "fallback_from_run_id 必须是字符串或 null")
    _require(record["fallback_reason"] is None or isinstance(record["fallback_reason"], str),
             "fallback_reason 必须是字符串或 null")
    _require((record["fallback_from_run_id"] is None) == (record["fallback_reason"] is None),
             "fallback run 必须同时记录来源和原因")
    _require(record["failure_class"] is None or isinstance(record["failure_class"], str),
             "failure_class 必须是字符串或 null")
    _require(record["response_validation"] in {"not_applicable", "accepted", "rejected"},
             "response_validation 无效")


def validate_record(record: dict) -> None:
    _require(isinstance(record, dict), "协作记录必须是 JSON 对象")
    kind = record.get("kind")
    validators = {
        "project-agent-binding": validate_project_agent_binding,
        "task-packet": validate_task_packet,
        "task-result": validate_task_result,
        "model-run": validate_model_run,
        "layer-state": validate_layer_state,
        "primary-agent-lease": validate_primary_lease,
        "primary-agent-event": validate_primary_event,
    }
    validator = validators.get(kind)
    if validator is None:
        if kind == "context-pack":
            from .context_pack import validate_context_pack
            return validate_context_pack(record)
        raise ValueError("未知协作记录 kind")
    validator(record)


def _safe_relative_path(value: str) -> PurePosixPath:
    _nonempty(value, "registry_path")
    relative = PurePosixPath(value)
    windows = PureWindowsPath(value)
    _require(not relative.is_absolute() and not windows.is_absolute() and "\\" not in value and
             all(part not in {"", ".", ".."} for part in relative.parts),
             "registry_path 必须是 checkout 内的安全 POSIX 相对路径")
    _require(len(relative.parts) >= 2 and relative.parts[0] == ".design-assist" and
             relative.suffix.lower() == ".json" and
             relative.as_posix() != ".design-assist/project-binding.json",
             "registry_path 必须是 .design-assist/ 下非保留的 .json 文件")
    return relative


def _git_checkout_root(checkout_root: Path) -> Path:
    checkout = Path(checkout_root).expanduser().resolve(strict=True)
    _require(checkout.is_dir(), "checkout_root 必须是 Git checkout 根目录")
    try:
        result = subprocess.run(["git", "-C", str(checkout), "rev-parse", "--show-toplevel"],
                                check=False, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"无法校验 Git checkout：{exc}") from exc
    _require(result.returncode == 0, "checkout_root 不是 Git 工作树")
    git_root = Path(result.stdout.strip()).resolve(strict=True)
    _require(checkout == git_root, "checkout_root 必须精确指定 Git 仓库根目录")
    return checkout


def init_project_agent_binding(project_path: Path, checkout_root: Path, *,
                               registry_path: str = ".design-assist/expert-agents.json") -> Path:
    """Create a tracked project binding and project-id-bound registry in an explicit Git checkout."""
    from .agent_registry import init_registry, load_registry
    from .project import validate_project
    from .storage import external

    project_path = external(Path(project_path).expanduser().resolve(strict=True))
    project = read_json(project_path)
    validate_project(project)
    checkout = _git_checkout_root(checkout_root)
    relative = _safe_relative_path(registry_path)
    target = checkout.joinpath(*relative.parts)
    resolved_target = target.resolve()
    _require(resolved_target == checkout or checkout in resolved_target.parents,
             "registry_path 不能通过符号链接越出 checkout")
    binding_path = checkout / ".design-assist" / "project-binding.json"
    binding_dir = binding_path.parent.resolve()
    _require(binding_dir == checkout or checkout in binding_dir.parents,
             "项目绑定目录不能通过符号链接越出 checkout")
    _require(not binding_path.exists(), "项目绑定文件已存在；拒绝覆盖")

    if target.exists():
        registry = load_registry(target)
        _require(registry["project_id"] == project["id"],
                 "既有 registry project_id 与项目档案不匹配；拒绝自动重绑")
    else:
        init_registry(target, project_id=project["id"])
        registry = load_registry(target)

    binding = seal_record({
        "schema_version": SCHEMA_VERSION,
        "kind": "project-agent-binding",
        "project_id": project["id"],
        "registry_path": relative.as_posix(),
        "created_at": now(),
    })
    validate_project_agent_binding(binding)
    binding_path.parent.mkdir(parents=True, exist_ok=True)
    with binding_path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(binding, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    return binding_path


def inspect_project_agent_binding(project_path: Path, checkout_root: Path) -> dict:
    """Resolve only an explicit checkout binding and return current registry evidence."""
    from .agent_registry import resolve_route
    from .project import validate_project

    project, checkout, binding, registry, registry_path = load_project_agent_registry(project_path, checkout_root)
    resolutions = []
    for route in registry["routes"]:
        resolved = resolve_route(registry, route["work_type"])
        resolutions.append({"work_type": route["work_type"], "role_id": resolved["role_id"],
                            "status": resolved["status"],
                            "candidate_agent_ids": [item["id"] for item in resolved["candidate_agents"]]})
    binding_path = checkout / ".design-assist" / "project-binding.json"
    return {
        "project_id": project["id"],
        "project_sha256": digest(project_path),
        "checkout_root": str(checkout),
        "binding_path": str(binding_path),
        "binding_sha256": digest(binding_path),
        "registry_path": str(registry_path),
        "registry_sha256": digest(registry_path),
        "registry_revision": registry["revision"],
        "primary_agent_id": registry["primary_agent_id"],
        "enabled_agent_count": sum(bool(agent["enabled"]) for agent in registry["agents"]),
        "route_resolutions": resolutions,
        "dispatch_enabled": False,
        "subagents_enabled": False,
        "limitations": ["绑定和路由解析只提供可追溯配置；不会检查客户端在线、调用模型或自动分派任务。"],
    }


def load_project_agent_registry(project_path: Path, checkout_root: Path):
    from .agent_registry import load_registry
    from .project import validate_project

    project_path = Path(project_path).expanduser().resolve(strict=True)
    project = read_json(project_path)
    validate_project(project)
    checkout = _git_checkout_root(checkout_root)
    binding_path = checkout / ".design-assist" / "project-binding.json"
    _require(binding_path.is_file(), "checkout 中没有项目 Agent 绑定；先运行 init-project-agents")
    binding = read_json(binding_path)
    validate_project_agent_binding(binding)
    _require(binding["project_id"] == project["id"], "project.json 与 checkout 绑定的 project_id 不一致")
    relative = _safe_relative_path(binding["registry_path"])
    registry_path = checkout.joinpath(*relative.parts).resolve(strict=True)
    _require(checkout == registry_path or checkout in registry_path.parents,
             "registry 路径已越出 checkout")
    registry = load_registry(registry_path)
    _require(registry["project_id"] == project["id"], "registry project_id 与项目档案不一致")
    return project, checkout, binding, registry, registry_path


def _lease_directory(project_id: str) -> Path:
    _identifier(project_id, "project_id")
    from .storage import external, initialize

    return external(initialize() / "primary-leases" / project_id)


@contextmanager
def _lease_lock(project_id: str):
    lock_path = _lease_directory(project_id) / "lease.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as stream:
        if stream.seek(0, os.SEEK_END) == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _atomic_json(path: Path, record: dict) -> None:
    from .storage import external

    path = external(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(record, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _primary_event(project_id: str, lease_id: str, actor_agent_id: str, event: str,
                   previous_sha256: str | None, target_agent_id: str | None = None) -> Path:
    from .storage import write_new

    record = seal_record({
        "schema_version": SCHEMA_VERSION,
        "kind": "primary-agent-event",
        "event_id": new_id("primary-event"),
        "project_id": project_id,
        "lease_id": lease_id,
        "actor_agent_id": actor_agent_id,
        "target_agent_id": target_agent_id,
        "event": event,
        "created_at": now(),
        "previous_record_sha256": previous_sha256,
    })
    validate_primary_event(record)
    path = _lease_directory(project_id) / "events" / f"{record['event_id']}.json"
    return write_new(path, record)


def _registered_coordinator(registry: dict, agent_id: str) -> dict:
    agents = {agent["id"]: agent for agent in registry["agents"] if agent["enabled"]}
    candidate = agents.get(agent_id)
    _require(candidate is not None, "Agent 未注册或已禁用")
    _require(candidate["role_id"] == "project_orchestrator", "只有 project_orchestrator 角色可领取主控 lease")
    return candidate


def _preferred_coordinator(registry: dict, agent_id: str) -> dict:
    if registry["primary_agent_id"] is not None:
        _require(registry["primary_agent_id"] == agent_id,
                 "领取主控 lease 的 Agent 必须是 registry.primary_agent_id")
    else:
        coordinators = [agent["id"] for agent in registry["agents"] if agent["enabled"]
                        if agent["role_id"] == "project_orchestrator"]
        _require(len(coordinators) == 1 and coordinators[0] == agent_id,
                 "必须先显式设置 primary_agent_id；未指定时仅允许唯一启用的主控角色候选")
    return _registered_coordinator(registry, agent_id)


def _optional_task_binding(task_path: Path | None, context_pack_path: Path | None,
                           project_id: str) -> tuple[dict | None, str | None]:
    _require((task_path is None) == (context_pack_path is None),
             "task 与 ContextPack 必须同时提供")
    if task_path is None:
        return None, None
    task_path = Path(task_path).expanduser().resolve(strict=True)
    task = read_json(task_path)
    validate_task(task)
    pack = read_json(Path(context_pack_path).expanduser().resolve(strict=True))
    from .context_pack import validate_context_pack
    validate_context_pack(pack)
    _require(pack["project_id"] == project_id, "ContextPack.project_id 与主控 lease 项目不匹配")
    _require(pack["task_id"] == task["id"] and pack["task_sha256"] == hashlib.sha256(task_path.read_bytes()).hexdigest(),
             "TaskPacket task identity/hash 与 ContextPack 不匹配")
    return {"task_id": task["id"], "task_sha256": digest(task_path)}, pack["content_sha256"]


def _load_lease(project_id: str) -> tuple[Path, dict]:
    path = _lease_directory(project_id) / "primary.json"
    record = read_json(path)
    validate_primary_lease(record)
    _require(record["project_id"] == project_id, "lease project_id 与存储位置不一致")
    return path, record


def claim_primary_lease(project_path: Path, checkout_root: Path, agent_id: str, *, ttl_seconds: int = 120,
                        task_path: Path | None = None, context_pack_path: Path | None = None,
                        client_session_id: str | None = None) -> dict:
    _identifier(agent_id, "agent_id")
    _require(client_session_id is None or isinstance(client_session_id, str),
             "client_session_id 必须是字符串或 null")
    _require(type(ttl_seconds) is int and 1 <= ttl_seconds <= 3600, "ttl_seconds 必须为 1–3600 的整数")
    project, checkout, binding, registry, registry_path = load_project_agent_registry(project_path, checkout_root)
    _preferred_coordinator(registry, agent_id)
    task_ref, context_hash = _optional_task_binding(task_path, context_pack_path, project["id"])
    lease_path = _lease_directory(project["id"]) / "primary.json"
    with _lease_lock(project["id"]):
        previous = None
        event_name = "claimed"
        epoch = 1
        if lease_path.is_file():
            previous = read_json(lease_path)
            validate_primary_lease(previous)
            _require(previous["project_id"] == project["id"], "已有 lease project_id 不匹配")
            epoch = previous["epoch"] + 1
            if previous["status"] == "active":
                if _timestamp(previous["expires_at"], "expires_at") > _timestamp(now(), "now"):
                    raise ValueError(f"project 主控 lease 仍有效，owner={previous['owner_agent_id']}，expires_at={previous['expires_at']}")
                event_name = "expired_takeover"
        started = now()
        lease = seal_record({
            "schema_version": SCHEMA_VERSION,
            "kind": "primary-agent-lease",
            "project_id": project["id"],
            "lease_id": new_id("primary-lease"),
            "owner_agent_id": agent_id,
            "project_sha256": digest(Path(project_path)),
            "client_session_id": client_session_id,
            "registry_path": binding["registry_path"],
            "registry_sha256": digest(registry_path),
            "registry_revision": registry["revision"],
            "epoch": epoch,
            "ttl_seconds": ttl_seconds,
            "acquired_at": started,
            "heartbeat_at": started,
            "expires_at": (datetime.fromisoformat(started).astimezone(timezone.utc) +
                           timedelta(seconds=ttl_seconds)).isoformat(),
            "task_ref": task_ref,
            "context_pack_sha256": context_hash,
            "status": "active",
            "created_at": started,
            "handoff_to_agent_id": None,
        })
        validate_primary_lease(lease)
        _atomic_json(lease_path, lease)
        _primary_event(project["id"], lease["lease_id"], agent_id, event_name,
                       previous["record_sha256"] if previous else None)
    return lease


def _mutate_primary_lease(project_path: Path, checkout_root: Path, agent_id: str, lease_id: str, action: str,
                          target_agent_id: str | None = None) -> dict:
    project, checkout, binding, registry, registry_path = load_project_agent_registry(project_path, checkout_root)
    _identifier(agent_id, "agent_id")
    _identifier(lease_id, "lease_id")
    if action == "handed_off":
        _identifier(target_agent_id, "target_agent_id")
        _preferred_coordinator(registry, target_agent_id)
    directory = _lease_directory(project["id"])
    path = directory / "primary.json"
    with _lease_lock(project["id"]):
        current = read_json(path)
        validate_primary_lease(current)
        _require(current["status"] == "active" and current["lease_id"] == lease_id and
                 current["owner_agent_id"] == agent_id,
                 "lease 已失效、已过期或当前 Agent 不拥有它")
        if action == "heartbeat":
            _require(_timestamp(current["expires_at"], "expires_at") > _timestamp(now(), "now"),
                     "lease 已过期；必须重新领取，不能复活旧 lease")
            _require(current["project_sha256"] == digest(Path(project_path)) and
                     current["registry_sha256"] == digest(registry_path) and
                     current["registry_revision"] == registry["revision"],
                     "project 或 registry revision/hash 已变化；停止续租并重新评估任务上下文")
        if action == "handed_off":
            _require(_timestamp(current["expires_at"], "expires_at") > _timestamp(now(), "now"),
                     "lease 已过期；过期主控不能执行 handoff")
        if action == "released":
            _require(_timestamp(current["expires_at"], "expires_at") > _timestamp(now(), "now"),
                     "lease 已过期；过期主控无需再释放")
        updated = deepcopy(current)
        previous_sha = current["record_sha256"]
        updated["status"] = action if action in {"released", "handed_off"} else "active"
        updated["heartbeat_at"] = now()
        if action == "heartbeat":
            updated["expires_at"] = (datetime.fromisoformat(updated["heartbeat_at"]).astimezone(timezone.utc) +
                                      timedelta(seconds=updated["ttl_seconds"])).isoformat()
        if action == "handed_off":
            updated["handoff_to_agent_id"] = target_agent_id
        updated = seal_record(updated)
        validate_primary_lease(updated)
        _atomic_json(path, updated)
        _primary_event(project["id"], lease_id, agent_id, action, previous_sha,
                       target_agent_id=target_agent_id)
    return updated


def heartbeat_primary_lease(project_path: Path, checkout_root: Path, agent_id: str, lease_id: str) -> dict:
    return _mutate_primary_lease(project_path, checkout_root, agent_id, lease_id, "heartbeat")


def release_primary_lease(project_path: Path, checkout_root: Path, agent_id: str, lease_id: str) -> dict:
    return _mutate_primary_lease(project_path, checkout_root, agent_id, lease_id, "released")


def handoff_primary_lease(project_path: Path, checkout_root: Path, agent_id: str, lease_id: str,
                          target_agent_id: str) -> dict:
    return _mutate_primary_lease(project_path, checkout_root, agent_id, lease_id, "handed_off", target_agent_id)


def primary_lease_status(project_path: Path, checkout_root: Path) -> dict:
    project, checkout, binding, registry, registry_path = load_project_agent_registry(project_path, checkout_root)
    path = _lease_directory(project["id"]) / "primary.json"
    if not path.is_file():
        return {"project_id": project["id"], "status": "unclaimed", "primary_agent_id": registry["primary_agent_id"],
                "dispatch_enabled": False, "subagents_enabled": False}
    lease = read_json(path)
    validate_primary_lease(lease)
    _require(lease["project_id"] == project["id"], "lease project_id 与存储位置不一致")
    expired = lease["status"] == "active" and _timestamp(lease["expires_at"], "expires_at") <= _timestamp(now(), "now")
    stale = (lease["project_sha256"] != digest(Path(project_path)) or
             lease["registry_sha256"] != digest(registry_path) or
             lease["registry_revision"] != registry["revision"])
    effective_status = "expired" if expired else "stale" if stale and lease["status"] == "active" else lease["status"]
    return {"project_id": project["id"], "status": effective_status,
            "owner_agent_id": lease["owner_agent_id"], "lease_id": lease["lease_id"],
            "epoch": lease["epoch"], "expires_at": lease["expires_at"], "is_stale": stale,
            "task_ref": lease["task_ref"], "context_pack_sha256": lease["context_pack_sha256"],
            "handoff_to_agent_id": lease["handoff_to_agent_id"],
            "dispatch_enabled": False, "subagents_enabled": False,
            "limitations": ["lease 只排斥多个主控同时领取，不会启动客户端、续租后台任务或调度子 Agent。",
                            "CAD 执行 lock/uncertain 状态仍由现有执行器管理；lease 过期不会重放任何操作。"]}


def archived_primary_lease_status(project_id: str) -> dict:
    """Read the external lease record without guessing a project checkout path."""
    directory = _lease_directory(project_id)
    path = directory / "primary.json"
    if not path.is_file():
        return {"project_id": project_id, "status": "unclaimed",
                "dispatch_enabled": False, "subagents_enabled": False}
    lease = read_json(path)
    validate_primary_lease(lease)
    _require(lease["project_id"] == project_id, "lease project_id 与存储位置不一致")
    expired = lease["status"] == "active" and _timestamp(lease["expires_at"], "expires_at") <= _timestamp(now(), "now")
    return {"project_id": project_id, "status": "expired" if expired else lease["status"],
            "owner_agent_id": lease["owner_agent_id"], "lease_id": lease["lease_id"],
            "epoch": lease["epoch"], "expires_at": lease["expires_at"],
            "registry_revision_at_claim": lease["registry_revision"],
            "registry_sha256_at_claim": lease["registry_sha256"],
            "dispatch_enabled": False, "subagents_enabled": False,
            "limitations": ["MCP 状态工具只读取外部 lease 记录；需使用显式 checkout CLI 核验当前 registry drift。"]}


def create_task_packet(task: dict, *, task_sha256: str, context_pack: dict,
                       role_id: str | None = None) -> dict:
    from .context_pack import validate_context_pack

    validate_context_pack(context_pack)
    _sha(task_sha256, "task_sha256")
    _require(task["id"] == context_pack["task_id"], "task 与 ContextPack 不属于同一任务")
    _require(task_sha256 == context_pack["task_sha256"], "task 内容哈希与 ContextPack 不匹配")
    if context_pack["role_id"] is not None:
        _require(role_id is None or role_id == context_pack["role_id"],
                 "role_id 必须与 ContextPack 中冻结的角色一致")
        role_id = context_pack["role_id"]
    else:
        _require(role_id is None, "ContextPack 未冻结角色知识；请先为目标角色重新构建 ContextPack")
    if role_id is not None:
        from .agent_registry import ROLE_TEMPLATES
        _require(role_id in ROLE_TEMPLATES or context_pack["registry_snapshot"] is not None,
                 "未知专家角色；需引用其项目 registry snapshot")
    phase = task.get("pcb_phase")
    layer = {"pcb": f"pcb_{phase or 'layout'}"}.get(task["mode"], task["mode"])
    refs = [{"id": segment["id"], "kind": segment["purpose"], "sha256": segment["content_sha256"]}
            for segment in context_pack["segments"]]
    packet = seal_record({
        "schema_version": SCHEMA_VERSION,
        "kind": "task-packet",
        "packet_id": new_id("packet"),
        "project_id": context_pack["project_id"],
        "task_id": task["id"],
        "task_sha256": task_sha256,
        "work_type": task["mode"],
        "layer": layer,
        "role_id": role_id,
        "context_pack_sha256": context_pack["content_sha256"],
        "input_refs": refs,
        "constraints": list(task.get("constraints", [])),
        "excluded_content": ["unrequested project modules", "full CAD snapshots", "unrelated conversation history",
                             "credentials", "automatic subagent dispatch", "CAD write authorization"],
        "output_schema": {"required": ["summary", "evidence_refs", "assumptions", "risks", "validation_steps", "unknowns"],
                          "format": "structured-json-v1"},
        "execution_policy": {"dispatch": "manual", "subagents_enabled": False, "cad_write": False},
        "created_at": now(),
    })
    validate_task_packet(packet)
    return packet


def create_task_result(packet: dict, *, summary: str, status: str, evidence_refs=(), assumptions=(), risks=(),
                       validation_steps=(), unknowns=(), author_kind="manual", author_id="primary") -> dict:
    validate_task_packet(packet)
    allowed_evidence = {item["id"]: item["sha256"] for item in packet["input_refs"]}
    for item in evidence_refs:
        _require(isinstance(item, dict) and set(item) == {"id", "sha256"}, "evidence_ref 字段无效")
        _require(allowed_evidence.get(item["id"]) == item["sha256"],
                 "evidence_ref 必须逐字匹配 TaskPacket 的输入哈希")
    result = seal_record({
        "schema_version": SCHEMA_VERSION,
        "kind": "task-result",
        "result_id": new_id("result"),
        "packet_id": packet["packet_id"],
        "packet_sha256": packet["record_sha256"],
        "status": status,
        "summary": summary,
        "evidence_refs": list(evidence_refs),
        "assumptions": list(assumptions),
        "risks": list(risks),
        "validation_steps": list(validation_steps),
        "unknowns": list(unknowns),
        "author": {"kind": author_kind, "id": author_id},
        "created_at": now(),
    })
    validate_task_result(result)
    return result


def create_layer_state(*, project_id: str, task_id: str, layer: str, work_type: str, status: str,
                       depends_on=(), input_refs=(), output_refs=(), checkpoint_id=None,
                       checkpoint_status=None) -> dict:
    state = seal_record({
        "schema_version": SCHEMA_VERSION,
        "kind": "layer-state",
        "state_id": new_id("layer-state"),
        "project_id": project_id,
        "task_id": task_id,
        "layer": layer,
        "work_type": work_type,
        "status": status,
        "depends_on": list(depends_on),
        "input_refs": list(input_refs),
        "output_refs": list(output_refs),
        "checkpoint_id": checkpoint_id,
        "checkpoint_status": checkpoint_status,
        "created_at": now(),
    })
    validate_layer_state(state)
    return state


def create_model_run(*, project_id: str | None, task_id: str, context_pack_sha256: str,
                     executor_kind: str, executor_id: str, provider: str, model_id: str,
                     status: str = "completed", usage_source: str = "unknown", input_tokens=None,
                     output_tokens=None, cached_input_tokens=None, tool_calls=None, latency_ms=None,
                     cost_usd=None, benchmark_case_id=None, fallback_from_run_id=None,
                     fallback_reason=None, failure_class=None, response_validation="not_applicable") -> dict:
    record = seal_record({
        "schema_version": SCHEMA_VERSION,
        "kind": "model-run",
        "model_run_id": new_id("model-run"),
        "project_id": project_id,
        "task_id": task_id,
        "context_pack_sha256": context_pack_sha256,
        "executor_kind": executor_kind,
        "executor_id": executor_id,
        "provider": provider,
        "model_id": model_id,
        "status": status,
        "usage_source": usage_source,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens,
                  "cached_input_tokens": cached_input_tokens},
        "tool_calls": tool_calls,
        "latency_ms": latency_ms,
        "cost_usd": cost_usd,
        "benchmark_case_id": benchmark_case_id,
        "fallback_from_run_id": fallback_from_run_id,
        "fallback_reason": fallback_reason,
        "failure_class": failure_class,
        "response_validation": response_validation,
        "created_at": now(),
    })
    validate_model_run(record)
    return record


def save_record(record: dict) -> Path:
    validate_record(record)
    from .storage import external, initialize, write_new

    directories = {
        "task-packet": "task-packets",
        "task-result": "task-results",
        "model-run": "model-runs",
        "layer-state": "layer-states",
    }
    kind = record["kind"]
    directory = directories.get(kind)
    if directory is None:
        raise ValueError("此记录类型有专用保存入口")
    identity = next(record[key] for key in ("packet_id", "result_id", "model_run_id", "state_id") if key in record)
    owner = record.get("task_id", "unbound")
    path = external(initialize() / directory / owner / f"{identity}.json")
    return write_new(path, record)


def usage_report(*, task_id: str | None = None, project_id: str | None = None) -> dict:
    """Aggregate immutable run metadata without treating unknown usage as zero."""
    from decimal import Decimal

    from .storage import data_root
    from .context_pack import validate_context_pack

    root = data_root() / "model-runs"
    records = []
    invalid_runs = []
    if root.is_dir():
        for path in sorted(root.rglob("*.json")):
            try:
                record = read_json(path)
                validate_model_run(record)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                invalid_runs.append({"file": path.name, "reason": str(exc)})
                continue
            if (task_id is None or record["task_id"] == task_id) and (
                    project_id is None or record["project_id"] == project_id):
                records.append(record)

    token_totals = {key: 0 for key in ("input_tokens", "output_tokens", "cached_input_tokens")}
    token_observations = {key: 0 for key in token_totals}
    complete_token_runs = 0
    cost_by_currency = Decimal("0")
    cost_count = 0
    latency_ms_total = 0
    latency_observations = 0
    tool_calls_total = 0
    tool_call_observations = 0
    status_counts = {}
    context_pack_hashes = set()
    for run in records:
        status_counts[run["status"]] = status_counts.get(run["status"], 0) + 1
        usage = run["usage"]
        if usage["input_tokens"] is not None and usage["output_tokens"] is not None:
            complete_token_runs += 1
        for key, value in usage.items():
            if value is not None:
                token_totals[key] += value
                token_observations[key] += 1
        if run["cost_usd"] is not None:
            cost_by_currency += Decimal(run["cost_usd"])
            cost_count += 1
        if run["latency_ms"] is not None:
            latency_ms_total += run["latency_ms"]
            latency_observations += 1
        if run["tool_calls"] is not None:
            tool_calls_total += run["tool_calls"]
            tool_call_observations += 1
        context_pack_hashes.add(run["context_pack_sha256"])

    pack_index = {}
    invalid_packs = []
    pack_root = data_root() / "context-packs"
    if pack_root.is_dir():
        for path in sorted(pack_root.rglob("*.json")):
            try:
                pack = read_json(path)
                validate_context_pack(pack)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                invalid_packs.append({"file": path.name, "reason": str(exc)})
                continue
            if (task_id is None or pack["task_id"] == task_id) and (
                    project_id is None or pack["project_id"] == project_id):
                pack_index.setdefault(pack["content_sha256"], pack)
    unresolved_context_packs = []
    packed_bytes_per_run = 0
    repeated_segment_uses = 0
    repeated_segment_utf8_bytes = 0
    seen_segments = set()
    benchmark_cases = {}
    for run in records:
        pack = pack_index.get(run["context_pack_sha256"])
        if pack is None or pack["task_id"] != run["task_id"] or pack["project_id"] != run["project_id"]:
            unresolved_context_packs.append({"model_run_id": run["model_run_id"],
                                             "context_pack_sha256": run["context_pack_sha256"]})
            continue
        packed_bytes_per_run += pack["unique_content_utf8_bytes"]
        for segment in pack["segments"]:
            if segment["text"] is None:
                continue
            segment_hash = segment["content_sha256"]
            if segment_hash in seen_segments:
                repeated_segment_uses += 1
                repeated_segment_utf8_bytes += segment["utf8_bytes"]
            else:
                seen_segments.add(segment_hash)
        case_id = run["benchmark_case_id"]
        if case_id is not None:
            group = benchmark_cases.setdefault(case_id, {
                "run_count": 0, "observed_input_tokens": 0, "input_token_observation_count": 0,
                "observed_output_tokens": 0, "output_token_observation_count": 0,
                "unknown_usage_runs": 0, "models": []})
            group["run_count"] += 1
            if run["usage"]["input_tokens"] is not None:
                group["observed_input_tokens"] += run["usage"]["input_tokens"]
                group["input_token_observation_count"] += 1
            if run["usage"]["output_tokens"] is not None:
                group["observed_output_tokens"] += run["usage"]["output_tokens"]
                group["output_token_observation_count"] += 1
            group["unknown_usage_runs"] += run["usage_source"] == "unknown"
            model = {"executor_kind": run["executor_kind"], "executor_id": run["executor_id"],
                     "provider": run["provider"], "model_id": run["model_id"]}
            if model not in group["models"]:
                group["models"].append(model)
    for group in benchmark_cases.values():
        if not group["input_token_observation_count"]:
            group["observed_input_tokens"] = None
        if not group["output_token_observation_count"]:
            group["observed_output_tokens"] = None
    return {
        "task_id": task_id,
        "project_id": project_id,
        "model_run_count": len(records),
        "status_counts": status_counts,
        "usage_complete_run_count": complete_token_runs,
        "token_totals_observed": {key: value if token_observations[key] else None
                                  for key, value in token_totals.items()},
        "token_observation_counts": token_observations,
        "cost_usd_total": format(cost_by_currency, "f") if cost_count else None,
        "cost_observation_count": cost_count,
        "latency_ms_total": latency_ms_total if latency_observations else None,
        "latency_observation_count": latency_observations,
        "tool_calls_total": tool_calls_total if tool_call_observations else None,
        "tool_call_observation_count": tool_call_observations,
        "fallback_run_count": sum(run["fallback_from_run_id"] is not None for run in records),
        "context_pack_count": len(context_pack_hashes),
        "context_pack_content_utf8_bytes_total_per_run": packed_bytes_per_run
        if records and not unresolved_context_packs else None,
        "repeated_context_segment_uses": repeated_segment_uses,
        "repeated_context_utf8_bytes": repeated_segment_utf8_bytes,
        "unresolved_context_packs": unresolved_context_packs,
        "invalid_model_run_records": invalid_runs,
        "invalid_context_pack_records": invalid_packs,
        "model_runs_without_usage": sum(run["usage"]["input_tokens"] is None and
                                         run["usage"]["output_tokens"] is None for run in records),
        "benchmark_cases": benchmark_cases,
        "parallel_subagent_dispatch_enabled": False,
        "limitations": [
            "token_totals_observed 只汇总有明确非空 usage 字段的报告值；缺失用量不会记作零。",
            "context 字符/字节计数描述已封装内容规模，不是模型 tokenizer 的 token 数。",
            "usage_report 不推断质量、等待时间或省 token 效果，需用匹配任务基线比较。",
        ],
    }
