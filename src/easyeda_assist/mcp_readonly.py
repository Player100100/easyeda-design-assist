"""Minimal MCP stdio server for fixed local read-only project tools."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from .collaboration import _identifier, archived_primary_lease_status, usage_report
from .context_pack import validate_context_pack
from .contracts import MODES, validate_task
from .guidance import guide
from .project import validate_project
from .storage import data_root, read_json

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "easyeda-design-assist", "version": "0.1.0"}
MAX_CONTEXT_SEGMENT_RESPONSE_BYTES = 512 * 1024

TOOLS = [
    {"name": "list_modes", "description": "列出项目工作模式和基本输入要求。",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "get_guide", "description": "读取指定模式及 PCB 阶段的工程工作指引。",
     "inputSchema": {"type": "object", "properties": {
         "mode": {"type": "string", "enum": sorted(MODES)},
         "pcb_phase": {"type": "string", "enum": ["layout", "routing"]}},
         "required": ["mode"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "read_task", "description": "按 task_id 读取外部 data/tasks 下的任务摘要。",
     "inputSchema": {"type": "object", "properties": {
         "task_id": {"type": "string", "pattern": "^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$"}},
         "required": ["task_id"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "read_project", "description": "按 project_id 读取外部 data/projects 下的项目摘要。",
     "inputSchema": {"type": "object", "properties": {
         "project_id": {"type": "string", "pattern": "^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$"}},
         "required": ["project_id"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "validate_context_pack", "description": "重核 ContextPack 的 schema 与哈希，不输出完整正文。",
     "inputSchema": {"type": "object", "properties": {
         "task_id": {"type": "string"}, "pack_id": {"type": "string"}},
         "required": ["task_id", "pack_id"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "inspect_context_pack", "description": "读取 ContextPack 的段落清单和哈希，不返回证据正文。",
     "inputSchema": {"type": "object", "properties": {
         "task_id": {"type": "string"}, "pack_id": {"type": "string"}},
         "required": ["task_id", "pack_id"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "read_context_segment", "description": "按 segment ID 渐进读取一段已裁剪上下文，单段最多 512 KiB。",
     "inputSchema": {"type": "object", "properties": {
         "task_id": {"type": "string"}, "pack_id": {"type": "string"},
         "segment_id": {"type": "string"}},
         "required": ["task_id", "pack_id", "segment_id"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "usage_report", "description": "只读汇总已归档的客户端/provider usage。",
     "inputSchema": {"type": "object", "properties": {
         "task_id": {"type": "string"}, "project_id": {"type": "string"}},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "primary_lease_status", "description": "读取主控 lease 的状态、TTL 与 revision drift；不领取或续租。",
     "inputSchema": {"type": "object", "properties": {
         "project_id": {"type": "string", "pattern": "^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$"}},
         "required": ["project_id"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
]
_TOOL_NAMES = {item["name"] for item in TOOLS}


def _object(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} 必须是对象")
    return value


def _no_extra(args: dict, allowed: set[str], required: set[str] = frozenset()) -> None:
    if set(args) - allowed:
        raise ValueError("参数包含未支持字段")
    if not required <= set(args):
        raise ValueError("缺少必需参数")


def _tool_result(value) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False, indent=2)}],
            "isError": False}


def _task_summary(task: dict) -> dict:
    return {"task_id": task["id"], "mode": task["mode"], "pcb_phase": task.get("pcb_phase"),
            "goal": task["goal"], "status": task["status"], "constraints": task.get("constraints", []),
            "missing_inputs": task.get("missing_inputs", []),
            "checkpoint_records": task.get("checkpoint_records", []),
            "project_binding": task.get("project_binding"),
            "sources": [{"id": item.get("id"), "kind": item.get("kind"),
                         "description": item.get("description"),
                         "sha256": item.get("snapshot_sha256") or item.get("sha256")}
                        for item in task.get("sources", [])],
            "recommendation_count": len(task.get("recommendations", []))}


def _project_summary(project: dict) -> dict:
    return {"project_id": project["id"], "name": project["name"], "goal": project["goal"],
            "status": project["status"], "workflow": project.get("workflow"),
            "scope": project.get("scope", []), "open_questions": project.get("open_questions", []),
            "pending_reviews": project.get("pending_reviews", []),
            "selected_decisions": [{key: item.get(key) for key in ("id", "statement", "status", "rationale")
                                    if key in item}
                                   for item in project.get("decisions", [])
                                   if item.get("status") == "selected"],
            "task_count": len(project.get("tasks", [])), "risk_count": len(project.get("risks", []))}


def call_tool(name: str, arguments=None) -> dict:
    args = {} if arguments is None else _object(arguments, "arguments")
    root = data_root()
    if name == "list_modes":
        _no_extra(args, set())
        return {key: {"name": value[0], "required_inputs": list(value[1])} for key, value in MODES.items()}
    if name == "get_guide":
        _no_extra(args, {"mode", "pcb_phase"}, {"mode"})
        phase = args.get("pcb_phase")
        if phase is not None and args["mode"] != "pcb":
            raise ValueError("pcb_phase 仅适用于 pcb")
        return {"mode": args["mode"], "pcb_phase": phase,
                "guide": guide(args["mode"], pcb_phase=phase, compact_pcb=(args["mode"] == "pcb"))}
    if name == "read_task":
        _no_extra(args, {"task_id"}, {"task_id"})
        _identifier(args["task_id"], "task_id")
        path = root / "tasks" / args["task_id"] / "task.json"
        task = read_json(path)
        validate_task(task)
        if task["id"] != args["task_id"]:
            raise ValueError("task_id 与归档内容不匹配")
        return _task_summary(task)
    if name == "read_project":
        _no_extra(args, {"project_id"}, {"project_id"})
        _identifier(args["project_id"], "project_id")
        path = root / "projects" / args["project_id"] / "project.json"
        project = read_json(path)
        validate_project(project)
        if project["id"] != args["project_id"]:
            raise ValueError("project_id 与归档内容不匹配")
        return _project_summary(project)
    if name == "validate_context_pack":
        _no_extra(args, {"task_id", "pack_id"}, {"task_id", "pack_id"})
        _identifier(args["task_id"], "task_id")
        _identifier(args["pack_id"], "pack_id")
        path = root / "context-packs" / args["task_id"] / f"{args['pack_id']}.json"
        pack = read_json(path)
        validate_context_pack(pack)
        if pack["task_id"] != args["task_id"] or pack["pack_id"] != args["pack_id"]:
            raise ValueError("ContextPack ID 与归档位置不匹配")
        return {"valid": True, "task_id": pack["task_id"], "pack_id": pack["pack_id"],
                "content_sha256": pack["content_sha256"], "role_id": pack["role_id"],
                "segment_count": len(pack["segments"]),
                "unique_content_utf8_bytes": pack["unique_content_utf8_bytes"]}
    if name == "inspect_context_pack":
        _no_extra(args, {"task_id", "pack_id"}, {"task_id", "pack_id"})
        _identifier(args["task_id"], "task_id")
        _identifier(args["pack_id"], "pack_id")
        pack = read_json(root / "context-packs" / args["task_id"] / f"{args['pack_id']}.json")
        validate_context_pack(pack)
        if pack["task_id"] != args["task_id"] or pack["pack_id"] != args["pack_id"]:
            raise ValueError("ContextPack ID 与归档位置不匹配")
        return {"task_id": pack["task_id"], "pack_id": pack["pack_id"],
                "content_sha256": pack["content_sha256"], "policy_version": pack["policy_version"],
                "role_id": pack["role_id"], "segment_count": len(pack["segments"]),
                "segments": [{key: segment[key] for key in ("id", "purpose", "source_ref", "source_sha256",
                                                              "content_sha256", "char_count", "utf8_bytes",
                                                              "duplicate_of")}
                             for segment in pack["segments"]],
                "omitted_refs": pack["omitted_refs"]}
    if name == "read_context_segment":
        _no_extra(args, {"task_id", "pack_id", "segment_id"}, {"task_id", "pack_id", "segment_id"})
        for key in ("task_id", "pack_id", "segment_id"):
            _identifier(args[key], key)
        pack = read_json(root / "context-packs" / args["task_id"] / f"{args['pack_id']}.json")
        validate_context_pack(pack)
        if pack["task_id"] != args["task_id"] or pack["pack_id"] != args["pack_id"]:
            raise ValueError("ContextPack ID 与归档位置不匹配")
        segment = next((item for item in pack["segments"] if item["id"] == args["segment_id"]), None)
        if segment is None:
            raise ValueError("segment_id 不属于该 ContextPack")
        if segment["text"] is None:
            return {"segment_id": segment["id"], "duplicate_of": segment["duplicate_of"],
                    "content_sha256": segment["content_sha256"],
                    "hint": "这是完全重复正文；使用 duplicate_of 指向的 segment 读取一次即可。"}
        if segment["utf8_bytes"] > MAX_CONTEXT_SEGMENT_RESPONSE_BYTES:
            raise ValueError(f"segment 超过 MCP 单段上限 {MAX_CONTEXT_SEGMENT_RESPONSE_BYTES} bytes；请重建为更小的证据片段")
        return {"task_id": pack["task_id"], "pack_id": pack["pack_id"],
                "content_sha256": pack["content_sha256"], "segment_id": segment["id"],
                "purpose": segment["purpose"], "source_ref": segment["source_ref"],
                "source_sha256": segment["source_sha256"], "segment_content_sha256": segment["content_sha256"],
                "text": segment["text"]}
    if name == "usage_report":
        _no_extra(args, {"task_id", "project_id"})
        return usage_report(task_id=args.get("task_id"), project_id=args.get("project_id"))
    if name == "primary_lease_status":
        _no_extra(args, {"project_id"}, {"project_id"})
        _identifier(args["project_id"], "project_id")
        return archived_primary_lease_status(args["project_id"])
    raise ValueError("未知或未开放的工具")


def _response(request: dict) -> dict | None:
    request = _object(request, "JSON-RPC request")
    if request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
        return {"jsonrpc": "2.0", "id": request.get("id"),
                "error": {"code": -32600, "message": "无效的 JSON-RPC request"}}
    method, params, identity = request["method"], request.get("params", {}), request.get("id")
    is_notification = "id" not in request
    if not isinstance(params, dict):
        return None if is_notification else {"jsonrpc": "2.0", "id": identity,
                                             "error": {"code": -32602, "message": "params 必须是对象"}}
    try:
        if method == "initialize":
            supported = params.get("protocolVersion")
            version = supported if supported in {PROTOCOL_VERSION, "2025-03-26", "2025-06-18"} else PROTOCOL_VERSION
            result = {"protocolVersion": version,
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": SERVER_INFO,
                      "instructions": "仅本机项目、任务、指引、ContextPack 校验和 usage 的只读工具。不会运行 Agent、调用模型或写入 CAD。"
                                      "多子 Agent 自动调度当前暂停。"}
        elif method == "notifications/initialized" or method == "notifications/cancelled":
            return None
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            _no_extra(params, {"cursor"})
            if params.get("cursor") is not None:
                raise ValueError("当前 tools/list 不支持分页 cursor")
            result = {"tools": TOOLS}
        elif method == "tools/call":
            _no_extra(params, {"name", "arguments"}, {"name"})
            if params["name"] not in _TOOL_NAMES:
                raise ValueError("未知或未开放的工具")
            result = _tool_result(call_tool(params["name"], params.get("arguments", {})))
        else:
            if is_notification:
                return None
            return {"jsonrpc": "2.0", "id": identity,
                    "error": {"code": -32601, "message": "method not found"}}
        return None if is_notification else {"jsonrpc": "2.0", "id": identity, "result": result}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if is_notification:
            print(f"拒绝 MCP 通知 {method}: {exc}", file=sys.stderr, flush=True)
            return None
        if method == "tools/call":
            return {"jsonrpc": "2.0", "id": identity,
                    "result": {"content": [{"type": "text", "text": f"失败：{exc}"}],
                               "isError": True}}
        return {"jsonrpc": "2.0", "id": identity,
                "error": {"code": -32602, "message": str(exc)}}


def serve(input_stream=None, output_stream=None) -> int:
    input_stream = input_stream or sys.stdin
    output_stream = output_stream or sys.stdout
    for line in input_stream:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
            if isinstance(message, list):
                response = {"jsonrpc": "2.0", "id": None,
                            "error": {"code": -32600, "message": "不支持 JSON-RPC batch"}}
            else:
                response = _response(message)
        except (json.JSONDecodeError, ValueError) as exc:
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": f"JSON parse error: {exc}"}}
        if response is not None:
            output_stream.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
            output_stream.flush()
    return 0
