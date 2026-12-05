"""Editable, versioned registry for future expert-agent orchestration.

Registry entries are declarations, not executable instructions. This module
never starts a client, launches a process, calls a model, or grants CAD access.
"""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from .storage import PROJECT_ROOT, data_root, external, now, read_json


REGISTRY_KIND = "expert-agent-registry"
SCHEMA_VERSION = 1
DEFAULT_REGISTRY_PATH = PROJECT_ROOT / "expert-agents.json"
_ID = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SECRET_KEYS = {"api_key", "apikey", "access_token", "refresh_token", "secret", "password"}

ROLE_TEMPLATES = {
    "project_orchestrator": {
        "name": "项目主控", "responsibility": "拆分任务、选择路由、集成结果并向用户汇报。",
        "allowed_tools": ["project.read", "task.read", "task.update", "query.read", "agent.dispatch"],
    },
    "requirements_analyst": {
        "name": "需求分析", "responsibility": "澄清用途、工况、约束和验收标准。",
        "allowed_tools": ["project.read", "task.read", "requirement.propose"],
    },
    "evidence_analyst": {
        "name": "证据查证", "responsibility": "查阅手册、CAD 事实及已有证据，并标注来源和适用条件。",
        "allowed_tools": ["query.read", "datasheet.read", "evidence.propose"],
    },
    "component_selection_analyst": {
        "name": "器件选型", "responsibility": "按工况、额定值、封装、供货和替代风险比较器件候选。",
        "allowed_tools": ["query.read", "datasheet.read", "recommendation.propose"],
    },
    "architecture_designer": {
        "name": "架构与拓扑", "responsibility": "分析模块边界、接口、预算、拓扑和风险。",
        "allowed_tools": ["project.read", "task.read", "query.read", "datasheet.read", "recommendation.propose"],
    },
    "schematic_designer": {
        "name": "原理图设计", "responsibility": "基于已核实连接与器件依据，形成局部原理图修改方案。",
        "allowed_tools": ["query.read", "datasheet.read", "drawing_plan.propose", "candidate.prepare"],
    },
    "pcb_layout_designer": {
        "name": "PCB 布局设计", "responsibility": "分析板框与机械边界、层叠/参考平面、功能分区、器件特殊要求和布线可达性，提出可布线的布局方案。",
        "allowed_tools": ["project.read", "query.read", "datasheet.read", "pcb_plan.propose", "candidate.prepare", "audit.read"],
        "knowledge_files": ["docs/playbooks/pcb-layout.md"],
    },
    "pcb_routing_designer": {
        "name": "PCB 布线设计", "responsibility": "在已评审布局与制造约束下规划关键网络、回流、阻抗、线宽/层切换及普通网络布线。",
        "allowed_tools": ["project.read", "query.read", "datasheet.read", "pcb_plan.propose", "candidate.prepare", "audit.read"],
        "knowledge_files": ["docs/playbooks/pcb-routing.md"],
    },
    "verification_analyst": {
        "name": "验证与审核", "responsibility": "检查网表、DRC、差异、证据和未验证风险。",
        "allowed_tools": ["query.read", "audit.run", "report.read"],
    },
    "integration_reviewer": {
        "name": "集成复核", "responsibility": "复核跨模块接口、共享电源/时序、依赖影响和集成缺陷。",
        "allowed_tools": ["project.read", "task.read", "query.read", "audit.run", "report.read"],
    },
    "release_reviewer": {
        "name": "发布与制造复核", "responsibility": "核对制造包、版本清单、发布证据和遗留风险。",
        "allowed_tools": ["project.read", "audit.run", "report.read", "release.propose"],
    },
    "cad_operator": {
        "name": "CAD 操作", "responsibility": "通过已有固定 CAD 计划接口执行并回读获认可的操作。",
        "allowed_tools": ["drawing_plan.read", "cad.execute_gated", "audit.run"],
    },
}

DEFAULT_ROUTES = [
    {"work_type": "project_coordination", "role_id": "project_orchestrator"},
    {"work_type": "requirements", "role_id": "requirements_analyst"},
    {"work_type": "datasheet_research", "role_id": "evidence_analyst"},
    {"work_type": "component_selection", "role_id": "component_selection_analyst"},
    {"work_type": "architecture", "role_id": "architecture_designer"},
    {"work_type": "schematic_design", "role_id": "schematic_designer"},
    # pcb_design is a compatibility alias for the first PCB planning stage.
    {"work_type": "pcb_design", "role_id": "pcb_layout_designer"},
    {"work_type": "pcb_layout", "role_id": "pcb_layout_designer"},
    {"work_type": "pcb_routing", "role_id": "pcb_routing_designer"},
    {"work_type": "integration_review", "role_id": "integration_reviewer"},
    {"work_type": "verification", "role_id": "verification_analyst"},
    {"work_type": "manufacturing_release", "role_id": "release_reviewer"},
    {"work_type": "cad_execution", "role_id": "cad_operator"},
]


def _canonical_digest(value) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def default_registry(project_id: str | None = None) -> dict:
    """Return an empty, editable registry with role and routing templates."""
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": REGISTRY_KIND,
        "project_id": project_id,
        "revision": 0,
        "updated_at": now(),
        # This selects a preferred coordinator; a future runtime must separately
        # claim a per-project lease before becoming the active session owner.
        "primary_agent_id": None,
        "primary_role_id": "project_orchestrator",
        "role_templates": deepcopy(ROLE_TEMPLATES),
        "routes": deepcopy(DEFAULT_ROUTES),
        "agents": [],
        "history": [],
        "limitations": [
            "Registry entries describe experts and routes; they do not launch clients or invoke models.",
            "Tool allowlists are declarations until an orchestration runtime enforces them.",
            "CAD writes remain subject to the existing plan, user-approval, preflight and readback gates.",
            "Store credentials outside this file in an environment variable or OS credential store.",
        ],
    }


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _string(value, label: str) -> None:
    _require(isinstance(value, str) and bool(value.strip()), f"{label} 必须是非空字符串")


def _identifier(value, label: str) -> None:
    _require(isinstance(value, str) and _ID.fullmatch(value) is not None,
             f"{label} 仅允许小写字母、数字、下划线和连字符，且以字母开头")


def _string_list(value, label: str) -> None:
    _require(isinstance(value, list) and all(isinstance(x, str) and x.strip() for x in value),
             f"{label} 必须是非空字符串数组")
    _require(len(value) == len(set(value)), f"{label} 不允许重复")


def _knowledge_files(value, label: str) -> None:
    _require(isinstance(value, list) and all(isinstance(x, str) and x.strip() for x in value),
             f"{label} 必须是相对 docs/ 的文件路径数组")
    _require(len(value) == len(set(value)), f"{label} 不允许重复")
    from pathlib import PurePosixPath, PureWindowsPath

    root = PROJECT_ROOT.resolve()
    for item in value:
        relative = PurePosixPath(item)
        windows = PureWindowsPath(item)
        _require(not relative.is_absolute() and not windows.is_absolute() and
                 relative.parts and relative.parts[0] == "docs" and
                 all(part not in {"", ".", ".."} for part in relative.parts),
                 f"{label} 仅允许仓库内 docs/ 下的相对路径")
        target = (root / Path(*relative.parts)).resolve()
        _require((target == root or root in target.parents) and target.is_file(),
                 f"{label} 引用的知识文件不存在或越界：{item}")


def _no_secret_values(value, path="registry") -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            _require(str(key).lower() not in _SECRET_KEYS,
                     f"{path}.{key} 不应保存凭据；请使用环境变量或系统凭据库")
            _no_secret_values(nested, f"{path}.{key}")
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            _no_secret_values(nested, f"{path}[{index}]")


def validate_agent(agent: dict, roles: dict | None = None) -> None:
    _require(isinstance(agent, dict), "Agent 定义必须为对象")
    allowed = {"id", "name", "role_id", "kind", "connection", "model",
               "capabilities", "tool_allowlist", "enabled", "priority", "context_budget_tokens"}
    _require(set(agent) <= allowed, "Agent 定义包含不支持字段；命令、参数和凭据不能写入注册表")
    _require(set(agent) >= {"id", "name", "role_id", "kind", "connection", "capabilities",
                            "tool_allowlist", "enabled", "priority", "context_budget_tokens"},
             "Agent 定义缺少必需字段")
    _identifier(agent["id"], "agent.id")
    _string(agent["name"], "agent.name")
    _identifier(agent["role_id"], "agent.role_id")
    if roles is not None:
        _require(agent["role_id"] in roles, "Agent role_id 未在 role_templates 中定义")
    _require(agent["kind"] in {"client_agent", "model_api", "agent_service"}, "未知 Agent kind")
    connection = agent["connection"]
    _require(isinstance(connection, dict) and set(connection) <= {"transport", "adapter_id", "target"}
             and {"transport", "adapter_id"} <= set(connection), "Agent connection 字段无效")
    _require(connection["transport"] in {"manual", "mcp_stdio", "mcp_http", "api"},
             "connection.transport 必须为 manual/mcp_stdio/mcp_http/api")
    _identifier(connection["adapter_id"], "connection.adapter_id")
    if "target" in connection:
        _string(connection["target"], "connection.target")
        target = connection["target"].strip()
        # A target may identify a client/server or hold a base URL, never an
        # executable command or a URL that embeds userinfo/query credentials.
        _require("\n" not in target and "\r" not in target and "`" not in target,
                 "connection.target 不能包含命令或多行内容")
        if connection["transport"] in {"api", "mcp_http"}:
            parsed = urlsplit(target)
            _require(parsed.scheme == "https" or
                     (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}),
                     "远程 API/MCP endpoint 必须使用 HTTPS")
            _require(bool(parsed.netloc) and parsed.username is None and parsed.password is None
                     and not parsed.query and not parsed.fragment,
                     "endpoint 不能携带 userinfo、query 或 fragment；凭据应独立管理")
    _require((connection["transport"] not in {"api", "mcp_http"}) or "target" in connection,
             "api/mcp_http transport 需要 HTTPS endpoint")
    if "model" in agent:
        model = agent["model"]
        _require(isinstance(model, dict) and set(model) == {"provider", "model_id"},
                 "model 必须包含 provider 和 model_id")
        _identifier(model["provider"], "model.provider")
        _string(model["model_id"], "model.model_id")
    _string_list(agent["capabilities"], "capabilities")
    _string_list(agent["tool_allowlist"], "tool_allowlist")
    if roles is not None:
        _require(set(agent["tool_allowlist"]) <= set(roles[agent["role_id"]]["allowed_tools"]),
                 "Agent tool_allowlist 超出其 role_template 的声明范围")
    _require(type(agent["enabled"]) is bool, "enabled 必须为布尔值")
    _require(type(agent["priority"]) is int and 0 <= agent["priority"] <= 1000,
             "priority 必须为 0–1000 的整数")
    budget = agent["context_budget_tokens"]
    _require(budget is None or (type(budget) is int and 1 <= budget <= 2_000_000),
             "context_budget_tokens 必须为 null 或 1–2000000 的整数")
    _no_secret_values(agent, "agent")


def validate_registry(registry: dict) -> None:
    _require(isinstance(registry, dict), "registry 必须为 JSON 对象")
    expected = {"schema_version", "kind", "project_id", "revision", "updated_at", "primary_agent_id",
                "primary_role_id", "role_templates", "routes", "agents", "history", "limitations"}
    _require(set(registry) == expected, "registry 顶层字段不符合 schema_version=1")
    _require(type(registry["schema_version"]) is int and registry["schema_version"] == SCHEMA_VERSION,
             "不支持的 registry schema_version")
    _require(registry["kind"] == REGISTRY_KIND, "registry kind 无效")
    _require(registry["project_id"] is None or
             (isinstance(registry["project_id"], str) and bool(registry["project_id"].strip())),
             "project_id 必须为 null 或非空字符串")
    _require(type(registry["revision"]) is int and registry["revision"] >= 0, "revision 必须为非负整数")
    _string(registry["updated_at"], "updated_at")
    roles = registry["role_templates"]
    _require(isinstance(roles, dict) and bool(roles), "role_templates 必须为非空对象")
    for role_id, role in roles.items():
        _identifier(role_id, "role_id")
        required_fields = {"name", "responsibility", "allowed_tools"}
        _require(isinstance(role, dict) and required_fields <= set(role) <= required_fields | {"knowledge_files"},
                 f"role_templates.{role_id} 字段无效")
        _string(role["name"], f"role_templates.{role_id}.name")
        _string(role["responsibility"], f"role_templates.{role_id}.responsibility")
        _string_list(role["allowed_tools"], f"role_templates.{role_id}.allowed_tools")
        if "knowledge_files" in role:
            _knowledge_files(role["knowledge_files"], f"role_templates.{role_id}.knowledge_files")
    _identifier(registry["primary_role_id"], "primary_role_id")
    _require(registry["primary_role_id"] in roles, "primary_role_id 未定义")
    agents = registry["agents"]
    _require(isinstance(agents, list), "agents 必须为数组")
    ids = set()
    for agent in agents:
        validate_agent(agent, roles)
        _require(agent["id"] not in ids, "agent id 重复")
        ids.add(agent["id"])
    primary = registry["primary_agent_id"]
    _require(primary is None or (primary in ids and next(x for x in agents if x["id"] == primary)["enabled"]
                                 and next(x for x in agents if x["id"] == primary)["role_id"] == registry["primary_role_id"]),
             "primary_agent_id 必须指向启用的项目主控角色 Agent")
    routes = registry["routes"]
    _require(isinstance(routes, list), "routes 必须为数组")
    route_ids = set()
    for route in routes:
        _require(isinstance(route, dict) and set(route) == {"work_type", "role_id"}, "route 字段无效")
        _identifier(route["work_type"], "route.work_type")
        _identifier(route["role_id"], "route.role_id")
        _require(route["role_id"] in roles, "route.role_id 未定义")
        _require(route["work_type"] not in route_ids, "work_type 重复")
        route_ids.add(route["work_type"])
    history = registry["history"]
    _require(isinstance(history, list), "history 必须为数组")
    _require(len(history) == registry["revision"], "history 数量必须与 revision 一致")
    for index, event in enumerate(history, 1):
        _require(isinstance(event, dict) and set(event) == {"revision", "action", "subject",
                                                           "before_sha256", "after_sha256", "updated_at"},
                 "history 事件字段无效")
        _require(event["revision"] == index, "history revision 必须连续")
        for field in ("action", "subject", "updated_at"):
            _string(event[field], f"history.{field}")
        for field in ("before_sha256", "after_sha256"):
            _require(event[field] is None or (isinstance(event[field], str) and _SHA256.fullmatch(event[field])),
                     f"history.{field} 必须为 SHA256 或 null")
    _string_list(registry["limitations"], "limitations")
    _no_secret_values(registry)


def _registry_path(path: Path | None) -> Path:
    if path is None:
        path = DEFAULT_REGISTRY_PATH
    resolved = Path(path).expanduser().resolve()
    _require(resolved.suffix.lower() == ".json", "注册表路径必须使用 .json 扩展名")
    return resolved


def init_registry(path: Path | None = None, *, project_id: str | None = None) -> Path:
    """Create a versionable editable template without overwriting existing data."""
    target = _registry_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(default_registry(project_id), stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    return target


def init_project_registry(project_path: Path, registry_path: Path | None = None) -> Path:
    """Create a project-bound registry next to a validated external project record."""
    project_path = external(Path(project_path).expanduser().resolve(strict=True))
    project = read_json(project_path)
    from .project import validate_project
    validate_project(project)
    target = registry_path if registry_path is not None else project_path.parent / "expert-agents.json"
    return init_registry(target, project_id=project["id"])


def load_registry(path: Path) -> dict:
    registry = read_json(_registry_path(path))
    validate_registry(registry)
    return registry


def _save_revision(path: Path, registry: dict, *, action: str, subject: str,
                   before, after, expected_revision: int) -> dict:
    path = _registry_path(path)
    with _registry_lock(path):
        latest = load_registry(path)
        _require(latest["revision"] == expected_revision == registry["revision"],
                 "registry revision 已变化；重新读取后再修改，避免覆盖并发更新")
        return _commit_revision(path, registry, action=action, subject=subject,
                                before=before, after=after)


def _commit_revision(path: Path, registry: dict, *, action: str, subject: str,
                     before, after) -> dict:
    before_hash = None if before is None else _canonical_digest(before)
    after_hash = None if after is None else _canonical_digest(after)
    revision = registry["revision"] + 1
    updated = deepcopy(registry)
    updated["revision"] = revision
    updated["updated_at"] = now()
    updated["history"].append({"revision": revision, "action": action, "subject": subject,
                                "before_sha256": before_hash, "after_sha256": after_hash,
                                "updated_at": updated["updated_at"]})
    validate_registry(updated)
    _atomic_replace(path, updated)
    return updated


@contextmanager
def _registry_lock(path: Path):
    """Serialize edits across CLI processes; the OS releases the lock on exit."""
    lock_key = hashlib.sha256(str(path).encode("utf-8")).hexdigest()
    lock_path = external(data_root() / "registry-locks" / (lock_key + ".lock"))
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


def _atomic_replace(path: Path, registry: dict) -> None:
    path = _registry_path(path)
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    payload = json.dumps(registry, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def upsert_agent(path: Path, agent: dict, *, expected_revision: int) -> dict:
    registry_path = _registry_path(path)
    registry = load_registry(registry_path)
    _require(type(expected_revision) is int and expected_revision == registry["revision"],
             "registry revision 已变化；重新读取后再修改，避免覆盖并发更新")
    validate_agent(agent, registry["role_templates"])
    agents = deepcopy(registry["agents"])
    index = next((i for i, item in enumerate(agents) if item["id"] == agent["id"]), None)
    before = None if index is None else agents[index]
    if index is None:
        agents.append(deepcopy(agent))
        agents.sort(key=lambda item: (item["role_id"], item["priority"], item["id"]))
        action = "register_agent"
    else:
        agents[index] = deepcopy(agent)
        agents.sort(key=lambda item: (item["role_id"], item["priority"], item["id"]))
        action = "update_agent"
    updated = deepcopy(registry)
    updated["agents"] = agents
    validate_registry(updated)
    return _save_revision(registry_path, updated, action=action, subject=agent["id"],
                          before=before, after=agent, expected_revision=expected_revision)


def remove_agent(path: Path, agent_id: str, *, expected_revision: int) -> dict:
    registry_path = _registry_path(path)
    registry = load_registry(registry_path)
    _require(type(expected_revision) is int and expected_revision == registry["revision"],
             "registry revision 已变化；重新读取后再修改，避免覆盖并发更新")
    _identifier(agent_id, "agent_id")
    before = next((x for x in registry["agents"] if x["id"] == agent_id), None)
    _require(before is not None, f"未注册 Agent：{agent_id}")
    _require(registry["primary_agent_id"] != agent_id, "请先指定新的 primary Agent，再删除当前主控")
    updated = deepcopy(registry)
    updated["agents"] = [x for x in updated["agents"] if x["id"] != agent_id]
    return _save_revision(registry_path, updated, action="remove_agent", subject=agent_id,
                          before=before, after=None, expected_revision=expected_revision)


def set_primary_agent(path: Path, agent_id: str, *, expected_revision: int) -> dict:
    registry_path = _registry_path(path)
    registry = load_registry(registry_path)
    _require(type(expected_revision) is int and expected_revision == registry["revision"],
             "registry revision 已变化；重新读取后再修改，避免覆盖并发更新")
    _identifier(agent_id, "agent_id")
    agent = next((x for x in registry["agents"] if x["id"] == agent_id), None)
    _require(agent is not None and agent["enabled"], "primary Agent 必须已注册且启用")
    _require(agent["role_id"] == registry["primary_role_id"], "primary Agent 必须承担项目主控角色")
    before = registry["primary_agent_id"]
    updated = deepcopy(registry)
    updated["primary_agent_id"] = agent_id
    return _save_revision(registry_path, updated, action="set_primary_agent", subject=agent_id,
                          before=before, after=agent_id, expected_revision=expected_revision)


def upsert_route(path: Path, route: dict, *, expected_revision: int) -> dict:
    registry_path = _registry_path(path)
    registry = load_registry(registry_path)
    _require(type(expected_revision) is int and expected_revision == registry["revision"],
             "registry revision 已变化；重新读取后再修改，避免覆盖并发更新")
    _require(isinstance(route, dict) and set(route) == {"work_type", "role_id"}, "route 必须包含 work_type 和 role_id")
    _identifier(route["work_type"], "route.work_type")
    _identifier(route["role_id"], "route.role_id")
    _require(route["role_id"] in registry["role_templates"], "route.role_id 未定义")
    routes = deepcopy(registry["routes"])
    index = next((i for i, item in enumerate(routes) if item["work_type"] == route["work_type"]), None)
    before = None if index is None else routes[index]
    if index is None:
        routes.append(deepcopy(route))
        routes.sort(key=lambda item: item["work_type"])
        action = "register_route"
    else:
        routes[index] = deepcopy(route)
        action = "update_route"
    updated = deepcopy(registry)
    updated["routes"] = routes
    validate_registry(updated)
    return _save_revision(registry_path, updated, action=action, subject=route["work_type"],
                          before=before, after=route, expected_revision=expected_revision)


def resolve_route(registry: dict, work_type: str) -> dict:
    """Resolve work type -> role -> enabled registered Agent candidates.

    Resolution is descriptive only. It does not claim a session lease, start a
    client, call a provider, or authorize a CAD operation.
    """
    validate_registry(registry)
    _identifier(work_type, "work_type")
    route = next((item for item in registry["routes"] if item["work_type"] == work_type), None)
    if route is None:
        raise ValueError(f"未注册工作类型：{work_type}")
    role = registry["role_templates"][route["role_id"]]
    agents = [agent for agent in registry["agents"]
              if agent["enabled"] and agent["role_id"] == route["role_id"]]
    agents.sort(key=lambda item: (-item["priority"], item["id"]))
    candidates = [{"id": agent["id"], "name": agent["name"], "kind": agent["kind"],
                   "role_id": agent["role_id"],
                   "connection": {"transport": agent["connection"]["transport"],
                                  "adapter_id": agent["connection"]["adapter_id"]},
                   "model": deepcopy(agent.get("model")), "capabilities": list(agent["capabilities"]),
                   "tool_allowlist": list(agent["tool_allowlist"]),
                   "priority": agent["priority"],
                   "context_budget_tokens": agent["context_budget_tokens"]}
                  for agent in agents]
    return {"work_type": work_type, "role_id": route["role_id"],
            "role": deepcopy(role), "status": "resolved" if candidates else "unresolved",
            "knowledge_files": deepcopy(role.get("knowledge_files", [])),
            "candidate_agents": candidates,
            "limitations": ["仅根据 registry 配置筛选启用 Agent；未检查客户端在线、认证、lease 或模型可用性。",
                            "CAD 写入仍需既有 plan/approval/preflight/readback 门禁。"]}


def report(registry: dict) -> dict:
    validate_registry(registry)
    active_roles = {agent["role_id"] for agent in registry["agents"] if agent["enabled"]}
    unresolved_routes = [route for route in registry["routes"] if route["role_id"] not in active_roles]
    resolutions = [resolve_route(registry, route["work_type"]) for route in registry["routes"]]
    return {
        "kind": REGISTRY_KIND,
        "schema_version": registry["schema_version"],
        "revision": registry["revision"],
        "project_id": registry["project_id"],
        "primary_agent_id": registry["primary_agent_id"],
        "registered_agents": len(registry["agents"]),
        "enabled_agents": sum(agent["enabled"] for agent in registry["agents"]),
        "routes": deepcopy(registry["routes"]),
        "route_resolutions": resolutions,
        "unresolved_routes": unresolved_routes,
        "role_templates": deepcopy(registry["role_templates"]),
        "agents": deepcopy(registry["agents"]),
        "limitations": deepcopy(registry["limitations"]),
    }


def _read_record(path: Path) -> dict:
    value = read_json(path)
    _require(isinstance(value, dict), "定义文件必须为 JSON 对象")
    return value


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="初始化和维护可编辑的专家 Agent 注册表")
    sub = parser.add_subparsers(dest="command", required=True)
    initialize = sub.add_parser("init", help="创建可编辑模板，不覆盖已有注册表")
    initialize.add_argument("--path", type=Path, help="注册表路径；默认项目仓库根目录 expert-agents.json")
    initialize.add_argument("--project", type=Path, help="校验 project.json 并在其目录创建绑定注册表")
    show = sub.add_parser("show", help="检查注册表并显示 Agent、主控候选和未绑定路由")
    show.add_argument("path", type=Path)
    check = sub.add_parser("validate", help="校验注册表 schema、引用和安全字段")
    check.add_argument("path", type=Path)
    resolve = sub.add_parser("resolve", help="显示工作类型解析到的角色和启用 Agent 候选")
    resolve.add_argument("path", type=Path)
    resolve.add_argument("work_type")
    register = sub.add_parser("register", help="新增或更新专家；相同 id 会更新现有定义")
    register.add_argument("path", type=Path)
    register.add_argument("definition", type=Path, help="Agent JSON 定义文件")
    register.add_argument("--expected-revision", type=int, required=True)
    route = sub.add_parser("route", help="新增或更新工作类型到角色的映射")
    route.add_argument("path", type=Path)
    route.add_argument("definition", type=Path, help="包含 work_type 和 role_id 的 JSON 文件")
    route.add_argument("--expected-revision", type=int, required=True)
    primary = sub.add_parser("set-primary", help="选择首选项目主控 Agent；会话租约仍由未来运行时负责")
    primary.add_argument("path", type=Path)
    primary.add_argument("agent_id")
    primary.add_argument("--expected-revision", type=int, required=True)
    remove = sub.add_parser("remove", help="删除注册项并留下变更哈希记录")
    remove.add_argument("path", type=Path)
    remove.add_argument("agent_id")
    remove.add_argument("--expected-revision", type=int, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            path = init_project_registry(args.project, args.path) if args.project else init_registry(args.path)
            registry = load_registry(path)
            result = {"registry_path": str(path), "project_id": registry["project_id"],
                      "revision": registry["revision"], "role_count": len(registry["role_templates"]),
                      "route_count": len(registry["routes"]), "registered_agents": len(registry["agents"])}
        elif args.command == "show":
            result = report(load_registry(args.path))
        elif args.command == "validate":
            registry = load_registry(args.path)
            result = {"valid": True, **report(registry)}
        elif args.command == "resolve":
            result = resolve_route(load_registry(args.path), args.work_type)
        elif args.command == "register":
            updated = upsert_agent(args.path, _read_record(args.definition),
                                   expected_revision=args.expected_revision)
            result = report(updated)
        elif args.command == "route":
            updated = upsert_route(args.path, _read_record(args.definition),
                                   expected_revision=args.expected_revision)
            result = report(updated)
        elif args.command == "set-primary":
            updated = set_primary_agent(args.path, args.agent_id,
                                        expected_revision=args.expected_revision)
            result = report(updated)
        else:
            updated = remove_agent(args.path, args.agent_id,
                                   expected_revision=args.expected_revision)
            result = report(updated)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"失败：{exc}")
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
