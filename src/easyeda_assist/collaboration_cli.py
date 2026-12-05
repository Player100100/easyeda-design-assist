"""Offline CLI for collaboration contracts, explicit project binding and usage records."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .collaboration import (
    create_layer_state, create_model_run, create_task_packet, create_task_result,
    claim_primary_lease, handoff_primary_lease, heartbeat_primary_lease, init_project_agent_binding,
    inspect_project_agent_binding, primary_lease_status, release_primary_lease, save_record,
    usage_report, validate_record,
)
from .context_pack import build_context_pack, save_context_pack, validate_context_pack
from .contracts import validate_task
from .model_invocation import api_route_preview, invoke_registered_api_once
from .storage import digest, read_json


def _print(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _parse_evidence_refs(values):
    parsed = []
    for value in values:
        if "=" not in value:
            raise ValueError("evidence-ref 格式为 ID=SHA256")
        identity, sha = value.split("=", 1)
        parsed.append({"id": identity, "sha256": sha})
    return parsed


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="协作记录与上下文计量；不调用客户端、模型、子 Agent 或 CAD")
    commands = parser.add_subparsers(dest="command", required=True)

    bind = commands.add_parser("init-project-agents", help="显式绑定项目档案与 Git checkout，并初始化项目 registry")
    bind.add_argument("project", type=Path)
    bind.add_argument("checkout", type=Path)
    bind.add_argument("--registry-path", default=".design-assist/expert-agents.json",
                      help="checkout 内的 POSIX 相对 JSON 路径")

    inspect_binding = commands.add_parser("inspect-project-agents", help="校验项目绑定并报告注册路由状态")
    inspect_binding.add_argument("project", type=Path)
    inspect_binding.add_argument("checkout", type=Path)

    lease = commands.add_parser("primary-lease", help="领取或管理项目唯一主控 lease；不会启动客户端或子 Agent")
    lease_sub = lease.add_subparsers(dest="lease_command", required=True)
    lease_claim = lease_sub.add_parser("claim", help="由注册表允许的主控 Agent 显式领取")
    lease_claim.add_argument("project", type=Path)
    lease_claim.add_argument("checkout", type=Path)
    lease_claim.add_argument("--agent-id", required=True)
    lease_claim.add_argument("--ttl-seconds", type=int, default=120)
    lease_claim.add_argument("--task", type=Path)
    lease_claim.add_argument("--context-pack", type=Path)
    lease_claim.add_argument("--client-session-id")
    lease_status = lease_sub.add_parser("status", help="读取当前 lease、过期及 hash 漂移状态")
    lease_status.add_argument("project", type=Path)
    lease_status.add_argument("checkout", type=Path)
    for name in ("heartbeat", "release", "handoff"):
        action = lease_sub.add_parser(name)
        action.add_argument("project", type=Path)
        action.add_argument("checkout", type=Path)
        action.add_argument("--agent-id", required=True)
        action.add_argument("--lease-id", required=True)
        if name == "handoff":
            action.add_argument("--target-agent-id", required=True,
                                help="须先由用户/注册层设为新的 primary_agent_id")

    pack_commands = commands.add_parser("context-pack", help="构建、校验和查看 hash-bound ContextPack")
    pack_sub = pack_commands.add_subparsers(dest="context_command", required=True)
    pack_build = pack_sub.add_parser("build", help="用任务摘要和显式 UTF-8 文件构建去重上下文包")
    pack_build.add_argument("task", type=Path)
    pack_build.add_argument("--project", type=Path, help="与 new-task --project 完全一致的 project.json")
    pack_build.add_argument("--checkout", type=Path, help="显式项目 Git checkout；只读取其 registry binding")
    pack_build.add_argument("--role-id", help="手动指定已注册角色；未指定时按当前 work_type 选择方法知识")
    pack_build.add_argument("--project-object", action="append", default=[], metavar="SECTION/ID",
                            help="只纳入点名的项目对象；可重复指定")
    pack_build.add_argument("--include-task-context", action="store_true",
                            help="将任务中采集的完整 context 放入包；可能较大，默认仅哈希引用")
    pack_build.add_argument("--segment", nargs=3, action="append", default=[],
                            metavar=("ID", "PURPOSE", "FILE"), help="仅加载所列文件；可重复指定")
    pack_validate = pack_sub.add_parser("validate", help="重算 ContextPack 内容哈希与重复正文去重情况")
    pack_validate.add_argument("pack", type=Path)

    packet = commands.add_parser("task-packet", help="生成供当前主控人工处理的专家任务包，不进行分派")
    packet_sub = packet.add_subparsers(dest="packet_command", required=True)
    packet_create = packet_sub.add_parser("create")
    packet_create.add_argument("task", type=Path)
    packet_create.add_argument("context_pack", type=Path)
    packet_create.add_argument("--role-id")

    result = commands.add_parser("task-result", help="校验并归档当前主控或人工提供的任务结果")
    result_sub = result.add_subparsers(dest="result_command", required=True)
    result_create = result_sub.add_parser("create")
    result_create.add_argument("packet", type=Path)
    result_create.add_argument("--summary", required=True)
    result_create.add_argument("--status", choices=("completed", "needs_input", "blocked", "rejected", "failed"),
                               default="completed")
    result_create.add_argument("--evidence-ref", action="append", default=[], metavar="ID=SHA256")
    result_create.add_argument("--assumption", action="append", default=[])
    result_create.add_argument("--risk", action="append", default=[])
    result_create.add_argument("--validation-step", action="append", default=[])
    result_create.add_argument("--unknown", action="append", default=[])
    result_create.add_argument("--author-kind", choices=("client_agent", "model_api", "agent_service", "manual"),
                               default="manual")
    result_create.add_argument("--author-id", default="primary")

    layer = commands.add_parser("layer-state", help="记录分层任务的状态和人工检查点引用")
    layer_sub = layer.add_subparsers(dest="layer_command", required=True)
    layer_create = layer_sub.add_parser("create")
    layer_create.add_argument("--project-id", required=True)
    layer_create.add_argument("--task-id", required=True)
    layer_create.add_argument("--layer", required=True)
    layer_create.add_argument("--work-type", required=True)
    layer_create.add_argument("--status", choices=("planned", "in_progress", "needs_review", "blocked", "complete", "deferred"),
                              required=True)
    layer_create.add_argument("--depends-on", action="append", default=[])
    layer_create.add_argument("--input-ref", action="append", default=[])
    layer_create.add_argument("--output-ref", action="append", default=[])
    layer_create.add_argument("--checkpoint-id")
    layer_create.add_argument("--checkpoint-status", choices=("pending", "passed", "rejected", "deferred"))

    model = commands.add_parser("model-run", help="归档客户端/API 自报 usage；不发起模型调用")
    model_sub = model.add_subparsers(dest="model_command", required=True)
    model_record = model_sub.add_parser("record")
    model_record.add_argument("context_pack", type=Path)
    model_record.add_argument("--executor-kind", choices=("client_agent", "model_api", "agent_service", "manual"),
                              required=True)
    model_record.add_argument("--executor-id", required=True)
    model_record.add_argument("--provider", required=True)
    model_record.add_argument("--model-id", required=True)
    model_record.add_argument("--status", choices=("completed", "partial", "failed", "cancelled"), default="completed")
    model_record.add_argument("--usage-source", choices=("provider_reported", "client_reported", "manual_entry", "unknown"),
                              default="unknown")
    model_record.add_argument("--input-tokens", type=int)
    model_record.add_argument("--output-tokens", type=int)
    model_record.add_argument("--cached-input-tokens", type=int)
    model_record.add_argument("--tool-calls", type=int)
    model_record.add_argument("--latency-ms", type=int)
    model_record.add_argument("--cost-usd")
    model_record.add_argument("--benchmark-case-id")
    model_record.add_argument("--fallback-from-run-id")
    model_record.add_argument("--fallback-reason")
    usage = model_sub.add_parser("report", help="汇总已归档 usage 和 ContextPack 的字符/字节规模")
    usage.add_argument("--task-id")
    usage.add_argument("--project-id")

    check = commands.add_parser("validate", help="校验任一协作记录的 schema 和哈希")
    check.add_argument("record", type=Path)

    route_preview = commands.add_parser("api-route-preview", help="查看当前任务可手动选择的已注册 API Agent，不调用模型")
    route_preview.add_argument("project", type=Path)
    route_preview.add_argument("checkout", type=Path)
    route_preview.add_argument("task", type=Path)
    route_preview.add_argument("context_pack", type=Path)

    invoke_api = commands.add_parser("invoke-api", help="一次性调用一个显式选择的 API Agent；发送 ContextPack 前需确认")
    invoke_api.add_argument("project", type=Path)
    invoke_api.add_argument("checkout", type=Path)
    invoke_api.add_argument("task", type=Path)
    invoke_api.add_argument("context_pack", type=Path)
    invoke_api.add_argument("--agent-id", required=True)
    invoke_api.add_argument("--primary-agent-id", required=True)
    invoke_api.add_argument("--lease-id", required=True)
    invoke_api.add_argument("--allow-remote-content", action="store_true", required=True,
                            help="明确确认所选 ContextPack 将发送到 registry 配置的 API endpoint")
    invoke_api.add_argument("--max-context-bytes", type=int, default=512 * 1024)
    invoke_api.add_argument("--benchmark-case-id")
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "init-project-agents":
            binding = init_project_agent_binding(args.project, args.checkout, registry_path=args.registry_path)
            _print({"binding_path": str(binding), "checkout_root": str(args.checkout.resolve()),
                    "registry_path": args.registry_path, "dispatch_enabled": False,
                    "subagents_enabled": False, "cad_write": False})
        elif args.command == "inspect-project-agents":
            _print(inspect_project_agent_binding(args.project, args.checkout))
        elif args.command == "api-route-preview":
            _print(api_route_preview(args.project, args.checkout, args.task, args.context_pack))
        elif args.command == "invoke-api":
            _print(invoke_registered_api_once(
                args.project, args.checkout, args.task, args.context_pack,
                agent_id=args.agent_id, primary_agent_id=args.primary_agent_id,
                lease_id=args.lease_id, benchmark_case_id=args.benchmark_case_id,
                max_context_bytes=args.max_context_bytes, allow_remote_content=args.allow_remote_content))
        elif args.command == "primary-lease" and args.lease_command == "claim":
            lease_record = claim_primary_lease(
                args.project, args.checkout, args.agent_id, ttl_seconds=args.ttl_seconds,
                task_path=args.task, context_pack_path=args.context_pack,
                client_session_id=args.client_session_id)
            _print({"lease": lease_record, "dispatch_enabled": False, "subagents_enabled": False,
                    "cad_write": False})
        elif args.command == "primary-lease" and args.lease_command == "status":
            _print(primary_lease_status(args.project, args.checkout))
        elif args.command == "primary-lease" and args.lease_command == "heartbeat":
            _print({"lease": heartbeat_primary_lease(args.project, args.checkout,
                                                       args.agent_id, args.lease_id),
                    "dispatch_enabled": False, "subagents_enabled": False})
        elif args.command == "primary-lease" and args.lease_command == "release":
            _print({"lease": release_primary_lease(args.project, args.checkout,
                                                     args.agent_id, args.lease_id),
                    "dispatch_enabled": False, "subagents_enabled": False})
        elif args.command == "primary-lease" and args.lease_command == "handoff":
            _print({"lease": handoff_primary_lease(args.project, args.checkout, args.agent_id,
                                                    args.lease_id, args.target_agent_id),
                    "dispatch_enabled": False, "subagents_enabled": False,
                    "next_owner_must_claim": True})
        elif args.command == "context-pack" and args.context_command == "build":
            pack = build_context_pack(args.task, project_path=args.project, project_objects=args.project_object,
                                      checkout_root=args.checkout, role_id=args.role_id,
                                      evidence_files=args.segment,
                                      include_task_context=args.include_task_context)
            path = save_context_pack(pack)
            _print({"context_pack_path": str(path), "task_id": pack["task_id"],
                    "project_id": pack["project_id"], "content_sha256": pack["content_sha256"],
                    "project_sha256": pack["project_sha256"], "role_id": pack["role_id"],
                    "segment_count": len(pack["segments"]),
                    "unique_content_characters": pack["unique_content_characters"],
                    "unique_content_utf8_bytes": pack["unique_content_utf8_bytes"],
                    "deduplicated_segments": [item["id"] for item in pack["segments"] if item["duplicate_of"]],
                    "omitted_reference_count": len(pack["omitted_refs"]),
                    "registry_snapshot": pack["registry_snapshot"],
                    "token_estimate": None,
                    "limitations": ["ContextPack 保存的是将要提供给执行者的精确 UTF-8 内容；不含完整 CAD 或无关对话。",
                                    "字符/字节数不是 tokenizer token 数；实际 token 需由 client/provider usage 回报。"]})
        elif args.command == "context-pack" and args.context_command == "validate":
            pack = read_json(args.pack)
            validate_context_pack(pack)
            _print({"valid": True, "task_id": pack["task_id"], "content_sha256": pack["content_sha256"],
                    "segment_count": len(pack["segments"]),
                    "unique_content_characters": pack["unique_content_characters"],
                    "deduplicated_segments": [item["id"] for item in pack["segments"] if item["duplicate_of"]]})
        elif args.command == "task-packet":
            task = read_json(args.task)
            validate_task(task)
            pack = read_json(args.context_pack)
            validate_context_pack(pack)
            packet = create_task_packet(task, task_sha256=digest(args.task), context_pack=pack, role_id=args.role_id)
            path = save_record(packet)
            _print({"task_packet_path": str(path), "packet_id": packet["packet_id"],
                    "packet_sha256": packet["record_sha256"], "dispatch": "manual",
                    "subagents_enabled": False, "cad_write": False})
        elif args.command == "task-result":
            packet = read_json(args.packet)
            result_record = create_task_result(
                packet, summary=args.summary, status=args.status, evidence_refs=_parse_evidence_refs(args.evidence_ref),
                assumptions=args.assumption, risks=args.risk, validation_steps=args.validation_step,
                unknowns=args.unknown, author_kind=args.author_kind, author_id=args.author_id)
            path = save_record(result_record)
            _print({"task_result_path": str(path), "result_id": result_record["result_id"],
                    "packet_sha256": result_record["packet_sha256"], "status": result_record["status"]})
        elif args.command == "layer-state":
            state = create_layer_state(project_id=args.project_id, task_id=args.task_id, layer=args.layer,
                                       work_type=args.work_type, status=args.status, depends_on=args.depends_on,
                                       input_refs=args.input_ref, output_refs=args.output_ref,
                                       checkpoint_id=args.checkpoint_id,
                                       checkpoint_status=args.checkpoint_status)
            path = save_record(state)
            _print({"layer_state_path": str(path), "state_id": state["state_id"],
                    "status": state["status"], "checkpoint_status": state["checkpoint_status"]})
        elif args.command == "model-run" and args.model_command == "record":
            pack = read_json(args.context_pack)
            validate_context_pack(pack)
            record = create_model_run(
                project_id=pack["project_id"], task_id=pack["task_id"],
                context_pack_sha256=pack["content_sha256"], executor_kind=args.executor_kind,
                executor_id=args.executor_id, provider=args.provider, model_id=args.model_id,
                status=args.status, usage_source=args.usage_source,
                input_tokens=args.input_tokens, output_tokens=args.output_tokens,
                cached_input_tokens=args.cached_input_tokens, tool_calls=args.tool_calls,
                latency_ms=args.latency_ms, cost_usd=args.cost_usd,
                benchmark_case_id=args.benchmark_case_id,
                fallback_from_run_id=args.fallback_from_run_id, fallback_reason=args.fallback_reason)
            path = save_record(record)
            _print({"model_run_path": str(path), "model_run_id": record["model_run_id"],
                    "context_pack_sha256": record["context_pack_sha256"],
                    "usage_source": record["usage_source"], "usage": record["usage"],
                    "provider_invoked_by_this_command": False})
        elif args.command == "model-run" and args.model_command == "report":
            _print(usage_report(task_id=args.task_id, project_id=args.project_id))
        elif args.command == "validate":
            record = read_json(args.record)
            validate_record(record)
            _print({"valid": True, "kind": record["kind"], "record_sha256": record["record_sha256"]})
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"失败：{exc}", file=sys.stderr)
        return 2
