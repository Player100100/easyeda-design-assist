from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .bridge import BridgeError, discover
from .connection import connect as connect_api
from .contracts import MODES, validate_context, validate_task
from .datasheets import import_datasheet, read_page, search_document
from .drawing import new_drawing_plan, review_drawing_plan
from .drawing_execution import approve_plan, capture_snapshot, execute_plan, preflight
from .drawing_circuit import CONTRACT, audit_circuit, validate_circuit
from .drawing_api import validate_snapshot
from .source_validation import prepare_validation, check_validation, check_roundtrip
from .source_trial import execute_trial
from .drawing_properties import ALLOWED as PROPERTY_KEYS
from .guidance import guide
from .project import (PROJECT_STATES, new_project, validate_project, stage_guide,
                      project_review, project_impact, revise_project)
from .schematic import neighborhood
from .storage import digest, external, initialize, new_id, now, read_json, write_new
from .tasks import create_task, handoff, import_handoff
from .workflow import INTERACTIONS, SCOPES, SIGNALS, QUERY_HINTS, TASK_MODES, workflow_guide
from .agent_registry import ROLE_TEMPLATES
from .operations import capabilities
from .queries import QUERY_NAMES
from .traceability import plan_trace
from .product import review_product
from .design_audit import compare_files
from .feedback import drawing_feedback
from .pcb import INTENTS as PCB_INTENTS, inspect as inspect_pcb, new_plan as new_pcb_plan
from .pcb_execution import approve as approve_pcb, execute as execute_pcb, review as review_pcb, export_files as export_pcb_files
from .execution import get_provider
from .execution.kicad import provider as kicad_execution

# The CLI keeps its historical local names, but every KiCad operation now
# resolves through the explicit provider allow-list above.  This preserves
# command compatibility while preventing accidental EasyEDA bridge calls.
EXPORT_KINDS = kicad_execution.export_kinds()
capture_kicad_project = kicad_execution.capture_project
make_snapshot_source = kicad_execution.make_snapshot_source
inspect_kicad_snapshot = kicad_execution.inspect_snapshot
audit_kicad_live_board = kicad_execution.audit_live_board
capture_kicad_live_board = kicad_execution.capture_live_board
compare_kicad_live_drc = kicad_execution.compare_live_drc
export_kicad_design = kicad_execution.export_design
approve_kicad_pcb_plan = kicad_execution.approve_pcb_plan
execute_kicad_pcb_plan = kicad_execution.execute_pcb_plan
new_kicad_pcb_plan = kicad_execution.new_pcb_plan
review_kicad_pcb_plan = kicad_execution.review_pcb_plan
kicad_capability_matrix = kicad_execution.capability_matrix
inspect_kicad_schematic = kicad_execution.inspect_schematic
review_kicad_schematic_readability = kicad_execution.review_schematic_readability
new_kicad_schematic_plan = kicad_execution.new_schematic_plan
review_kicad_schematic_plan = kicad_execution.review_schematic_plan
prepare_kicad_schematic_candidate = kicad_execution.prepare_schematic_candidate
new_kicad_footprint_plan = kicad_execution.new_footprint_plan
review_kicad_footprint_plan = kicad_execution.review_footprint_plan
prepare_kicad_footprint_candidate = kicad_execution.prepare_footprint_candidate
new_kicad_footprint_batch_plan = kicad_execution.new_footprint_batch_plan
review_kicad_footprint_batch_plan = kicad_execution.review_footprint_batch_plan
prepare_kicad_footprint_batch_candidate = kicad_execution.prepare_footprint_batch_candidate
new_kicad_footprint_autoplace_plan = kicad_execution.new_footprint_autoplace_plan
review_kicad_footprint_autoplace_plan = kicad_execution.review_footprint_autoplace_plan
prepare_kicad_footprint_autoplace_candidate = kicad_execution.prepare_footprint_autoplace_candidate
new_kicad_route_plan = kicad_execution.new_route_plan
review_kicad_route_plan = kicad_execution.review_route_plan
prepare_kicad_route_candidate = kicad_execution.prepare_route_candidate
bind_kicad_snapshot_to_project = kicad_execution.bind_project_snapshot
export_kicad_candidate = kicad_execution.export_candidate
review_kicad_release = kicad_execution.review_release
new_kicad_apply_plan = kicad_execution.new_apply_plan
review_kicad_apply_plan = kicad_execution.review_apply_plan
approve_kicad_apply_plan = kicad_execution.approve_apply_plan
execute_kicad_apply_plan = kicad_execution.execute_apply_plan
trace_kicad_apply_execution = kicad_execution.trace_apply_execution
bind_kicad_plan_origin = kicad_execution.bind_plan_origin
kicad_apply_feedback = kicad_execution.apply_feedback
kicad_pcb_feedback = kicad_execution.apply_live_pcb_feedback
trace_kicad_pcb_execution = kicad_execution.trace_pcb_execution
inspect_kicad_schematic_branches = kicad_execution.inspect_schematic_branches
new_kicad_layout_plan = kicad_execution.new_layout_plan
review_kicad_layout_plan = kicad_execution.review_layout_plan
prepare_kicad_layout_candidate = kicad_execution.prepare_layout_candidate
inspect_kicad_board = kicad_execution.inspect_board
new_kicad_board_plan = kicad_execution.new_board_plan
review_kicad_board_plan = kicad_execution.review_board_plan
prepare_kicad_board_candidate = kicad_execution.prepare_board_candidate


def _candidate_summary(report: dict) -> dict:
    """Keep terminal output compact; complete DRC/netlist evidence stays in the manifest."""
    fields = ("kind", "status", "plan_sha256", "candidate_board", "candidate_board_sha256",
              "decision_context",
              "candidate_schematic", "candidate_sha256", "manifest_path", "manifest_sha256",
              "writes_original", "writes_editor", "engineering_validation",
              "unselected_track_geometry_preserved", "unconnected_before", "unconnected_after",
              "placement_strategy", "autoplace_plan_path", "readability", "readability_policy_passed")
    summary = {key: report[key] for key in fields if key in report}
    board_readback = report.get("board_edit_readback")
    if isinstance(board_readback, dict):
        summary["board_edit"] = {"footprints_pads_tracks_preserved": board_readback.get("footprints_pads_tracks_preserved"),
                                 "zone_count": len(board_readback.get("zones", [])),
                                 "edge_cuts_count": board_readback.get("edge_cuts_count"),
                                 "zones_refilled": report.get("zones_refilled"),
                                 "non_fill_records_match_plan": report.get("non_fill_records_match_plan")}
    readbacks = report.get("readbacks")
    if isinstance(readbacks, list):
        refs = [item.get("reference") for item in readbacks if isinstance(item, dict)]
        summary["placed_references"] = refs[:50]
        summary["placed_components"] = [{"reference": item.get("reference"),
                                          "position_mm": item.get("position_mm"),
                                          "rotation_deg": item.get("rotation_deg")}
                                         for item in readbacks[:50] if isinstance(item, dict)]
        if len(refs) > 50:
            summary["placed_references_omitted"] = len(refs) - 50
    readback = report.get("readback")
    if isinstance(readback, dict) and isinstance(readback.get("reference"), str):
        summary["placed_references"] = [readback["reference"]]
    autoplace = report.get("autoplace")
    if isinstance(autoplace, dict):
        summary["autoplace"] = {"algorithm": autoplace.get("algorithm"),
                                "placement_count": autoplace.get("placement_count"),
                                "grid_mm": autoplace.get("options", {}).get("grid_mm")}
    routing = report.get("routing")
    if isinstance(routing, dict):
        nets = routing.get("selected_nets", [])
        summary["routing"] = {"scope": routing.get("scope"), "selected_net_count": len(nets),
                               "selected_nets_preview": nets[:10] if isinstance(nets, list) else []}
    for field in ("selected_nets_routed", "selected_nets_remaining"):
        value = report.get(field)
        if isinstance(value, list):
            summary[field] = value[:10]
            if len(value) > 10:
                summary[field + "_omitted"] = len(value) - 10
    checked_nets = report.get("unselected_track_nets_checked")
    if isinstance(checked_nets, list):
        summary["unselected_track_net_count"] = len(checked_nets)
    layout = report.get("layout")
    if isinstance(layout, dict):
        summary["layout"] = {key: layout.get(key) for key in (
            "algorithm", "initial_hpwl_nm", "final_hpwl_nm", "refinement_passes",
            "all_footprint_identities_and_pad_nets_preserved",
            "fixed_footprints_preserved")}
        for name in ("fixed_references", "moved_references"):
            references = layout.get(name, [])
            if isinstance(references, list):
                summary["layout"][name] = references[:50]
                summary["layout"][name + "_count"] = len(references)
    routeability = report.get("routeability")
    if isinstance(routeability, dict):
        metrics = routeability.get("metrics", {})
        summary["routeability"] = {
            key: metrics.get(key) for key in ("route_intents", "route_length_nm", "weighted_route_length_nm",
                                               "crossings", "overlaps", "bundle_inversions", "obstructed_routes")
        }
        summary["routeability"].update(
            proxy_only=routeability.get("proxy_only"),
            requires_detailed_routing=routeability.get("requires_detailed_routing"),
            route_intents_sha256=routeability.get("route_intents_sha256"),
            route_preview=[{key: route.get(key) for key in (
                "net", "layer", "crossings", "overlaps", "obstruction_length_nm", "length_nm",
                "blocked", "bundle", "source_order", "target_order")}
                           for route in metrics.get("routes", [])[:10] if isinstance(route, dict)]
        )
    if "failure" in report:
        summary["failure"] = report["failure"]
    drc = report.get("drc")
    if isinstance(drc, dict):
        def report_counts(value):
            if not isinstance(value, dict):
                return None
            violations = value.get("violations", [])
            unconnected = value.get("unconnected_items", [])
            parity = value.get("schematic_parity", [])
            return {"errors": sum(item.get("severity") == "error" for item in violations if isinstance(item, dict)),
                    "warnings": sum(item.get("severity") == "warning" for item in violations if isinstance(item, dict)),
                    "unconnected": len(unconnected) if isinstance(unconnected, list) else None,
                    "schematic_parity": len(parity) if isinstance(parity, list) else None}

        difference = drc.get("difference", {})
        added = difference.get("added", {}) if isinstance(difference, dict) else {}
        removed = difference.get("removed", {}) if isinstance(difference, dict) else {}
        summary["drc"] = {"before": report_counts(drc.get("before")),
                           "after": report_counts(drc.get("after")),
                           "added_errors": len(report.get("errors_added", [])),
                           "added_warnings": sum(item.get("finding", {}).get("severity") == "warning"
                                                  for item in added.get("violations", []) if isinstance(item, dict)),
                           "added_unconnected": sum(item.get("count", 1)
                                                    for item in added.get("unconnected_items", [])
                                                    if isinstance(item, dict)),
                           "removed_unconnected": sum(item.get("count", 1)
                                                      for item in removed.get("unconnected_items", [])
                                                      if isinstance(item, dict))}
    comparison = report.get("comparison")
    if isinstance(comparison, dict):
        summary["checks"] = {key: comparison.get(key) for key in
                             ("components_match_declared_changes", "pin_nets_match_declared_changes")
                             if key in comparison}
        summary["erc_added_count"] = len(comparison.get("erc_added", []))
    summary["full_report"] = "manifest_path 指向完整报告；全部原始 DRC/ERC 与差分 artifact 的 SHA256 列在 manifest 中。"
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="设计助手；含固定 CAD 查询、KiCad 磁盘快照及受限绘图")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="初始化外部数据目录")
    sub.add_parser("modes", help="列出任务模式和所需输入")
    workflow = sub.add_parser("workflow", help="轻量交互模式、分析尺度与五步研发循环，不建档或写CAD")
    workflow.add_argument("--interaction", choices=tuple(INTERACTIONS), default="advice")
    workflow.add_argument("--mode", choices=TASK_MODES, help="按工程任务模式生成协同决策方法和人工检查点")
    workflow.add_argument("--scope", choices=SCOPES, default="module")
    workflow.add_argument("--signal", choices=tuple(SIGNALS), action="append", default=[])
    workflow.add_argument("--missing", choices=tuple(QUERY_HINTS), action="append", default=[])
    sub.add_parser("execution-backends", help="列出明确选择的 CAD 执行 provider 及其白名单")
    capability = sub.add_parser("capabilities", help="列出源码固定的操作实现、版本及实测边界")
    capability.add_argument("--editor-version")
    sub.add_parser("kicad-capabilities", help="列出 KiCad 后端能力覆盖、入口和版本限制")
    branch_context = sub.add_parser("kicad-schematic-branch-context", help="从绑定网表读取旧引脚相邻导线的精确支路锚点")
    branch_context.add_argument("snapshot", type=Path)
    branch_context.add_argument("--schematic", type=Path, required=True)
    board_context = sub.add_parser("kicad-board-context", help="读取保存板的板框计数和完整 UUID/hash 绑定铜区上下文")
    board_context.add_argument("board", type=Path)
    board_plan = sub.add_parser("new-kicad-board-plan", help="为隔离板框/铜区候选创建待填写固定计划")
    board_plan.add_argument("snapshot", type=Path)
    for name in ("project", "schematic", "board"):
        board_plan.add_argument("--" + name, type=Path, required=True)
    board_plan.add_argument("--request", required=True)
    board_review = sub.add_parser("review-kicad-board-plan", help="复核固定板框/铜区编辑及全板重填范围")
    board_review.add_argument("plan", type=Path)
    board_candidate = sub.add_parser("prepare-kicad-board-candidate", help="生成隔离板框/铜区候选、回读及比较 DRC")
    board_candidate.add_argument("plan", type=Path)
    board_candidate.add_argument("--kicad-cli", type=Path, required=True)
    board_candidate.add_argument("--kicad-python", type=Path, required=True)
    layout_plan = sub.add_parser("new-kicad-layout-plan", help="为整板已有器件布局建隔离候选计划；已布线/铺铜板拒绝")
    layout_plan.add_argument("snapshot", type=Path)
    for name in ("project", "schematic", "board"):
        layout_plan.add_argument("--" + name, type=Path, required=True)
    layout_plan.add_argument("--fixed-reference", action="append", required=True, help="明确固定的连接器/机械件位号，可重复")
    layout_plan.add_argument("--grid-mm", type=float, default=2.54)
    layout_plan.add_argument("--edge-margin-mm", type=float, default=2)
    layout_plan.add_argument("--footprint-clearance-mm", type=float, default=0.5)
    layout_plan.add_argument("--max-passes", type=int, default=2)
    layout_plan.add_argument("--route-intents", type=Path,
                             help="含显式网络、源/目标焊盘及线束顺序的 JSON 数组")
    layout_review = sub.add_parser("review-kicad-layout-plan", help="复核已有器件布局的范围、固定项和完整输入")
    layout_review.add_argument("plan", type=Path)
    layout_candidate = sub.add_parser("prepare-kicad-layout-candidate", help="优化已有器件，核对 UUID/pad-net/固定几何并比较 DRC")
    layout_candidate.add_argument("plan", type=Path)
    layout_candidate.add_argument("--kicad-cli", type=Path, required=True)
    layout_candidate.add_argument("--kicad-python", type=Path, required=True)
    kicad_sch_context = sub.add_parser("kicad-schematic-context", help="读取磁盘原理图 UUID、符号、位置和属性")
    kicad_sch_context.add_argument("schematic", type=Path)
    kicad_sch_readability = sub.add_parser("review-kicad-schematic-readability", help="只读检查图纸、功能区及文字净距，仍需 SVG 目检")
    kicad_sch_readability.add_argument("schematic", type=Path)
    kicad_sch_readability.add_argument("--policy", type=Path, help="可读性策略 JSON；不指定则采用建议模式默认值")
    kicad_sch_plan = sub.add_parser("new-kicad-schematic-plan", help="为独立原理图候选副本建计划，不修改原工程")
    kicad_sch_plan.add_argument("--project", type=Path, required=True)
    kicad_sch_plan.add_argument("--schematic", type=Path, required=True)
    kicad_sch_plan.add_argument("--request", required=True)
    kicad_sch_plan.add_argument("--readability-policy", type=Path, help="绑定功能区、网格、字高及标题栏保留区 JSON")
    kicad_sch_plan.add_argument("--layout-only", action="store_true", help="只调整版式，禁止声明引脚网络/器件属性变化")
    kicad_sch_plan.add_argument("--connectivity-snapshot", type=Path,
                                help="add_branch_wire 所需的同源 KiCad 磁盘 snapshot")
    kicad_sch_plan.add_argument("--symbol-library", nargs=2, action="append", default=[],
                                metavar=("NICKNAME", "FILE"), help="绑定 KiCad .kicad_sym 文件；可重复指定")
    kicad_sch_review = sub.add_parser("review-kicad-schematic-plan", help="检查候选计划、源哈希和固定原理图操作")
    kicad_sch_review.add_argument("plan", type=Path)
    kicad_sch_candidate = sub.add_parser("prepare-kicad-schematic-candidate", help="生成独立候选，比较完整网表/ERC并导出前后SVG")
    kicad_sch_candidate.add_argument("plan", type=Path)
    kicad_sch_candidate.add_argument("--kicad-cli", type=Path, required=True)
    kicad_fp_plan = sub.add_parser("new-kicad-footprint-plan", help="为原理图已定义、PCB 尚未放置的器件建封装候选计划")
    kicad_fp_plan.add_argument("snapshot", type=Path)
    kicad_fp_plan.add_argument("--project", type=Path, required=True)
    kicad_fp_plan.add_argument("--schematic", type=Path, required=True)
    kicad_fp_plan.add_argument("--board", type=Path, required=True)
    kicad_fp_plan.add_argument("--library-path", type=Path, required=True, help="指定 .pretty 库目录")
    kicad_fp_plan.add_argument("--library-nickname", required=True)
    kicad_fp_plan.add_argument("--footprint", required=True)
    kicad_fp_plan.add_argument("--reference", required=True)
    kicad_fp_plan.add_argument("--x-mm", required=True, type=float)
    kicad_fp_plan.add_argument("--y-mm", required=True, type=float)
    kicad_fp_plan.add_argument("--rotation-deg", type=float, default=0)
    kicad_fp_review = sub.add_parser("review-kicad-footprint-plan", help="检查封装候选、源 hash、库身份和 pad→net 图")
    kicad_fp_review.add_argument("plan", type=Path)
    kicad_fp_candidate = sub.add_parser("prepare-kicad-footprint-candidate", help="在隔离副本放置封装并验证 pad/net 回读和 DRC 差分")
    kicad_fp_candidate.add_argument("plan", type=Path)
    kicad_fp_candidate.add_argument("--kicad-cli", type=Path, required=True)
    kicad_fp_candidate.add_argument("--kicad-python", type=Path, required=True)
    kicad_fp_batch_plan = sub.add_parser("new-kicad-footprint-batch-plan", help="把多个已核验单器件放置计划绑定为同一隔离候选批次")
    kicad_fp_batch_plan.add_argument("plans", nargs="+", type=Path, help="至少两个 new-kicad-footprint-plan 计划")
    kicad_fp_batch_review = sub.add_parser("review-kicad-footprint-batch-plan", help="重核批次内单器件计划、源摘要和重复位号")
    kicad_fp_batch_review.add_argument("plan", type=Path)
    kicad_fp_batch_candidate = sub.add_parser("prepare-kicad-footprint-batch-candidate", help="一次性放置多个封装并运行隔离候选 DRC 差分")
    kicad_fp_batch_candidate.add_argument("plan", type=Path)
    kicad_fp_batch_candidate.add_argument("--kicad-cli", type=Path, required=True)
    kicad_fp_batch_candidate.add_argument("--kicad-python", type=Path, required=True)
    kicad_fp_autoplace_plan = sub.add_parser("new-kicad-footprint-autoplace-plan", help="为缺失封装批次创建自动布局候选计划")
    kicad_fp_autoplace_plan.add_argument("batch_plan", type=Path)
    kicad_fp_autoplace_plan.add_argument("--grid-mm", type=float, default=2.54)
    kicad_fp_autoplace_plan.add_argument("--edge-margin-mm", type=float, default=2.0)
    kicad_fp_autoplace_plan.add_argument("--footprint-clearance-mm", type=float, default=1.0)
    kicad_fp_autoplace_plan.add_argument("--rotation", type=int, choices=(0, 90, 180, 270), action="append")
    kicad_fp_autoplace_review = sub.add_parser("review-kicad-footprint-autoplace-plan", help="核对自动布局计划及其批次/来源 hash")
    kicad_fp_autoplace_review.add_argument("plan", type=Path)
    kicad_fp_autoplace_candidate = sub.add_parser("prepare-kicad-footprint-autoplace-candidate", help="生成自动布局隔离候选并运行 KiCad DRC 差分")
    kicad_fp_autoplace_candidate.add_argument("plan", type=Path)
    kicad_fp_autoplace_candidate.add_argument("--kicad-cli", type=Path, required=True)
    kicad_fp_autoplace_candidate.add_argument("--kicad-python", type=Path, required=True)
    kicad_route_plan = sub.add_parser("new-kicad-route-plan", help="将待布线网络及外部 FreeRouting 版本绑定到隔离候选计划")
    kicad_route_plan.add_argument("snapshot", type=Path)
    kicad_route_plan.add_argument("--project", type=Path, required=True)
    kicad_route_plan.add_argument("--schematic", type=Path, required=True)
    kicad_route_plan.add_argument("--board", type=Path, required=True)
    kicad_route_plan.add_argument("--router", type=Path, required=True, help="FreeRouting 2.6.0 CLI executable")
    kicad_route_plan.add_argument("--max-passes", type=int, default=10)
    kicad_route_plan.add_argument("--threads", type=int, default=4)
    kicad_route_plan.add_argument("--net", action="append", default=[],
                                  help="只路由指定的未连接网络；可重复，省略时覆盖全板")
    kicad_route_review = sub.add_parser("review-kicad-route-plan", help="复核 router plan 的工程/路由器摘要和全板范围")
    kicad_route_review.add_argument("plan", type=Path)
    kicad_route_candidate = sub.add_parser("prepare-kicad-route-candidate", help="以 DSN/SES 生成隔离候选并重填铜区、比较 KiCad DRC")
    kicad_route_candidate.add_argument("plan", type=Path)
    kicad_route_candidate.add_argument("--kicad-cli", type=Path, required=True)
    kicad_route_candidate.add_argument("--kicad-python", type=Path, required=True)
    bind_kicad_project = sub.add_parser("bind-kicad-project-source", help="保留项目原版并生成绑定 KiCad 快照的 project revision")
    bind_kicad_project.add_argument("project", type=Path)
    bind_kicad_project.add_argument("snapshot", type=Path)
    kicad_save = sub.add_parser("export-kicad-candidate-project", help="将候选另存为新 KiCad 工程包，保留相对清单、检查证据和许可")
    kicad_save.add_argument("manifest", type=Path)
    kicad_save.add_argument("--destination", type=Path, required=True, help="必须是尚不存在的新目录")
    kicad_save.add_argument("--license-file", type=Path, action="append", default=[], help="随包携带的许可原件，可重复")
    kicad_release_review = sub.add_parser("review-kicad-release", help="按相对路径重新核验工程包及完整证据，可在搬动后使用")
    kicad_release_review.add_argument("manifest", type=Path)
    kicad_apply = sub.add_parser("new-kicad-apply-plan", help="绑定候选来源与目标工程，归档单主文档应用方案；不写 CAD")
    kicad_apply.add_argument("manifest", type=Path)
    kicad_apply.add_argument("--project", type=Path, required=True)
    kicad_apply.add_argument("--decision-project", type=Path,
                             help="可选的共享 project.json，用于绑定既有决策/任务/建议来源")
    kicad_apply.add_argument("--task", type=Path, help="需要绑定建议时的共享 task.json")
    kicad_apply.add_argument("--recommendation-id", action="append", default=[])
    kicad_apply.add_argument("--decision-id", action="append", default=[])
    kicad_apply_review = sub.add_parser("review-kicad-apply-plan", help="重核完整目标工程、归档候选及单文件差异")
    kicad_apply_review.add_argument("plan", type=Path)
    kicad_apply_approve = sub.add_parser("approve-kicad-apply-plan", help="记录已展示具体应用方案的真实认可")
    kicad_apply_approve.add_argument("plan", type=Path)
    kicad_apply_approve.add_argument("--shown-plan-sha256", required=True)
    kicad_apply_approve.add_argument("--user-message", required=True)
    kicad_apply_approve.add_argument("--reference", required=True)
    kicad_apply_execute = sub.add_parser("execute-kicad-apply-plan", help="关闭 KiCad 后备份并单次应用已认可主文档；失败保留现场")
    kicad_apply_execute.add_argument("plan", type=Path)
    kicad_apply_execute.add_argument("--approval", type=Path, required=True)
    kicad_apply_trace = sub.add_parser("kicad-apply-trace", help="只读查看 KiCad 应用计划、共享决策来源和执行现场")
    kicad_apply_trace.add_argument("plan", type=Path)
    kicad_feedback = sub.add_parser("kicad-apply-feedback", help="把 KiCad 应用结果接入共享任务/建议验证和依赖复核记录")
    kicad_feedback.add_argument("plan", type=Path)
    kicad_feedback.add_argument("--snapshot", type=Path, help="应用目标在执行后重新运行 kicad-capture 的磁盘快照")
    kicad_pcb_trace = sub.add_parser("kicad-pcb-trace", help="只读追踪 live PCB plan、IPC 执行、当前源及保存状态")
    kicad_pcb_trace.add_argument("plan", type=Path)
    kicad_pcb_trace.add_argument("--snapshot", type=Path, help="执行后重新采集的 live IPC 快照")
    kicad_pcb_feedback_parser = sub.add_parser("kicad-pcb-feedback", help="把 live PCB IPC 执行与 DRC 差分接回共享决策复核")
    kicad_pcb_feedback_parser.add_argument("plan", type=Path)
    kicad_pcb_feedback_parser.add_argument("--snapshot", type=Path, help="执行后重新采集的 live IPC 快照")
    kicad_pcb_feedback_parser.add_argument("--drc-difference", type=Path,
                                           help="compare-kicad-live-drc 生成、且绑定本计划前后快照的 difference.json")
    kicad_bind_origin = sub.add_parser("bind-kicad-plan-origin", help="为 KiCad native plan 创建绑定共享决策来源的新版本")
    kicad_bind_origin.add_argument("plan", type=Path)
    kicad_bind_origin.add_argument("--decision-project", type=Path, required=True)
    kicad_bind_origin.add_argument("--task", type=Path)
    kicad_bind_origin.add_argument("--recommendation-id", action="append", default=[])
    kicad_bind_origin.add_argument("--decision-id", action="append", default=[])
    kicad_capture = sub.add_parser("kicad-capture", help="对指定 KiCad 磁盘工程运行只读网表、ERC、DRC 和 PCB 摘要采集")
    kicad_capture.add_argument("--project", type=Path, required=True)
    kicad_capture.add_argument("--schematic", type=Path, required=True)
    kicad_capture.add_argument("--board", type=Path, required=True)
    kicad_capture.add_argument("--kicad-cli", type=Path, required=True)
    kicad_capture.add_argument("--kicad-python", type=Path, required=True)
    kicad_live = sub.add_parser("kicad-live-capture", help="通过官方 IPC 读取明确目标的当前 KiCad PCB 编辑器文档")
    kicad_live.add_argument("--socket", help="KiCad API socket；省略时使用 kicad-python 默认 socket")
    kicad_live.add_argument("--project", type=Path, help="指定目标 .kicad_pro 用于窗口身份核对")
    kicad_live.add_argument("--board", type=Path, help="指定目标 .kicad_pcb 用于窗口身份核对")
    kicad_live_drc = sub.add_parser("kicad-live-drc", help="以实时 IPC PCB 源在临时工程副本上运行 KiCad DRC")
    kicad_live_drc.add_argument("snapshot", type=Path)
    kicad_live_drc.add_argument("--kicad-cli", type=Path, required=True)
    kicad_live_drc.add_argument("--socket", help="KiCad API socket；省略时使用 kicad-python 默认 socket")
    compare_kicad_drc = sub.add_parser("compare-kicad-live-drc", help="比较同一 live PCB 与磁盘 schematic baseline 的前后 DRC")
    compare_kicad_drc.add_argument("before", type=Path)
    compare_kicad_drc.add_argument("after", type=Path)
    kicad_export = sub.add_parser("kicad-export", help="在临时工程副本中导出KiCad原理图文档或PCB制造文件")
    kicad_export.add_argument("--kind", choices=tuple(EXPORT_KINDS), required=True)
    kicad_export.add_argument("--project", type=Path, required=True)
    kicad_export.add_argument("--schematic", type=Path)
    kicad_export.add_argument("--board", type=Path)
    kicad_export.add_argument("--kicad-cli", type=Path, required=True)
    kicad_pcb_plan = sub.add_parser("new-kicad-pcb-plan", help="从实时 KiCad PCB 快照创建待填写的受限编辑计划")
    kicad_pcb_plan.add_argument("snapshot", type=Path)
    kicad_pcb_plan.add_argument("--request", required=True)
    review_kicad = sub.add_parser("review-kicad-pcb-plan", help="校验 KiCad PCB 编辑方案、对象和基线")
    review_kicad.add_argument("plan", type=Path)
    approve_kicad = sub.add_parser("approve-kicad-pcb-plan", help="把真实用户认可绑定到具体 KiCad PCB 编辑方案")
    approve_kicad.add_argument("plan", type=Path)
    approve_kicad.add_argument("--shown-plan-sha256", required=True)
    approve_kicad.add_argument("--user-message", required=True)
    approve_kicad.add_argument("--reference", required=True)
    execute_kicad = sub.add_parser("execute-kicad-pcb-plan", help="通过官方 KiCad IPC 执行获认可的固定 PCB 操作")
    execute_kicad.add_argument("plan", type=Path)
    execute_kicad.add_argument("approval", type=Path)
    execute_kicad.add_argument("--socket", help="KiCad API socket；省略时使用 kicad-python 默认 socket")
    kicad_inspect = sub.add_parser("kicad-inspect", help="在哈希校验的 KiCad 磁盘快照内按位号或网络查询连接")
    kicad_inspect.add_argument("snapshot", type=Path)
    kicad_target = kicad_inspect.add_mutually_exclusive_group(required=True)
    kicad_target.add_argument("--designator")
    kicad_target.add_argument("--net")
    kicad_inspect.add_argument("--depth", type=int, default=1)
    kicad_inspect.add_argument("--limit", type=int, default=100)
    kicad_inspect.add_argument("--save", action="store_true", help="归档查询结果到外部数据目录")
    pcb_capture = sub.add_parser("pcb-capture", help="只读归档完整PCB图元、层叠、网络、规则和详细DRC")
    pcb_capture.add_argument("--port", type=int)
    pcb_capture.add_argument("--window-id")
    pcb_capture.add_argument("--without-drc", action="store_true")
    pcb_workflow = sub.add_parser("pcb-workflow", help="查看原理图完成后的四种PCB协作流程")
    pcb_workflow.add_argument("--intent", choices=tuple(PCB_INTENTS), required=True)
    pcb_compare = sub.add_parser("compare-pcb", help="比较同一PCB完整源及实际详细DRC")
    pcb_compare.add_argument("before", type=Path)
    pcb_compare.add_argument("after", type=Path)
    pcb_plan = sub.add_parser("new-pcb-plan", help="根据已完成原理图和PCB基线创建PCB绘制计划")
    pcb_plan.add_argument("snapshot", type=Path, help="pcb-capture生成的快照")
    pcb_plan.add_argument("schematic", type=Path, help="schematic --save生成的原理图网表")
    pcb_plan.add_argument("--intent", choices=tuple(PCB_INTENTS), required=True)
    pcb_plan.add_argument("--request", required=True)
    pcb_plan.add_argument("--component-id", action="append", default=[])
    pcb_plan.add_argument("--net", action="append", default=[])
    pcb_review = sub.add_parser("review-pcb-plan", help="离线检查PCB方案范围、引脚映射和固定操作")
    pcb_review.add_argument("plan", type=Path)
    pcb_approve = sub.add_parser("approve-pcb-plan", help="记录PCB方案的真实用户认可，不调用CAD")
    pcb_approve.add_argument("plan", type=Path)
    pcb_approve.add_argument("--shown-plan-sha256", required=True)
    pcb_approve.add_argument("--user-message", required=True)
    pcb_approve.add_argument("--reference", required=True)
    pcb_execute = sub.add_parser("execute-pcb-plan", help="按认可方案执行一次固定PCB操作并回读")
    pcb_execute.add_argument("plan", type=Path)
    pcb_execute.add_argument("approval", type=Path)
    pcb_execute.add_argument("--port", type=int)
    pcb_execute.add_argument("--window-id", help="必须与计划基线的窗口一致")
    pcb_execute.add_argument("--experimental-pcb", action="store_true", help="允许尚未完成本项目实机验收的PCB适配器执行")
    pcb_inspect = sub.add_parser("inspect-pcb", help="离线查询PCB快照中的器件、网络和已布图元")
    pcb_inspect.add_argument("snapshot", type=Path)
    target_pcb = pcb_inspect.add_mutually_exclusive_group()
    target_pcb.add_argument("--net")
    target_pcb.add_argument("--component-id")
    pcb_export = sub.add_parser("export-pcb", help="从当前PCB导出制造文件原件，绑定工程与完整源")
    pcb_export.add_argument("--port", type=int)
    pcb_export.add_argument("--window-id")
    query_service = sub.add_parser("query", help="通过统一入口执行固定只读查询并保留来源")
    query_service.add_argument("--kind", choices=QUERY_NAMES, required=True)
    query_service.add_argument("--primitive-id")
    query_service.add_argument("--port", type=int)
    query_service.add_argument("--window-id")
    query_service.add_argument("--save", action="store_true")
    product_review = sub.add_parser("product-review", help="离线核对板卡实例与显式端到端引脚连接表")
    product_review.add_argument("product", type=Path)
    trace = sub.add_parser("drawing-trace", help="追踪计划的建议/决策来源、失效项和执行结果")
    trace.add_argument("project", type=Path)
    trace.add_argument("plan", type=Path)
    audit_diff = sub.add_parser("compare-design-audits", help="离线比较同目标审计的引脚网络与详细DRC；不证明读模型新鲜度")
    audit_diff.add_argument("before", type=Path)
    audit_diff.add_argument("after", type=Path)
    audit_diff.add_argument("--save", action="store_true")
    feedback = sub.add_parser("drawing-feedback", help="从执行结果生成独立的后续核验与受影响对象记录")
    feedback.add_argument("project", type=Path)
    feedback.add_argument("plan", type=Path)
    feedback.add_argument("--comparison", type=Path, help="compare-design-audits --save 归档的report.json")
    validation = sub.add_parser("prepare-source-validation", help="离线归档单属性实机验证候选方案，不认可或执行CAD修改")
    validation.add_argument("source", type=Path, help="source-component统一查询")
    validation.add_argument("audit", type=Path, help="同源状态的audit查询")
    validation.add_argument("--property", choices=sorted(PROPERTY_KEYS), required=True)
    validation.add_argument("--value", required=True)
    validation_check = sub.add_parser("check-source-validation", help="只读核对属性在源和网表中的变化；DRC新鲜度仍未知")
    validation_check.add_argument("case", type=Path)
    validation_check.add_argument("source_after", type=Path)
    validation_check.add_argument("audit_after", type=Path)
    validation_check.add_argument("--save", action="store_true")
    roundtrip = sub.add_parser("check-source-roundtrip", help="离线核对已声明的属性/DRC实验响应及完整恢复，不修改原执行结果")
    roundtrip.add_argument("case", type=Path)
    roundtrip.add_argument("trial_source", type=Path)
    roundtrip.add_argument("trial_audit", type=Path)
    roundtrip.add_argument("restored_source", type=Path)
    roundtrip.add_argument("restored_audit", type=Path)
    roundtrip.add_argument("--expected-drc-added", type=Path, help="实验前声明的详细DRC新增条目JSON数组；默认无新增")
    roundtrip.add_argument("--save", action="store_true")
    trial = sub.add_parser("execute-source-trial", help="按明确测试授权运行一次绑定的单属性实验；正式调度保持关闭")
    trial.add_argument("case", type=Path)
    trial.add_argument("--shown-sha256", required=True)
    trial.add_argument("--user-message", required=True)
    trial.add_argument("--reference", required=True)
    trial.add_argument("--reviewed-lock-sha256")
    trial.add_argument("--backend", choices=("source", "canvas-attribute"), default="canvas-attribute")
    trial.add_argument("--port", type=int)
    project = sub.add_parser("new-project", help="创建离线项目设计档案初稿")
    project.add_argument("--name", required=True)
    project.add_argument("--goal", required=True)
    project.add_argument("--interaction", choices=tuple(INTERACTIONS), default="advice")
    project.add_argument("--scope", choices=SCOPES, default="board")
    check_project = sub.add_parser("validate-project", help="检查项目档案结构、引用和任务依赖")
    check_project.add_argument("project", type=Path)
    drawing = sub.add_parser("new-drawing-plan", help="离线创建绘图计划初稿，不执行 CAD 操作")
    drawing.add_argument("project", type=Path)
    drawing.add_argument("--request", required=True)
    drawing.add_argument("--task", type=Path)
    drawing.add_argument("--recommendation-id", action="append", default=[])
    drawing.add_argument("--decision-id", action="append", default=[])
    drawing_review = sub.add_parser("review-drawing-plan", help="检查计划记录缺项与项目策略")
    drawing_review.add_argument("project", type=Path)
    drawing_review.add_argument("plan", type=Path)
    drawing_source = sub.add_parser("drawing-snapshot", help="只读归档当前原理图完整文档源，供绘图方案绑定")
    drawing_source.add_argument("--port", type=int)
    drawing_source.add_argument("--window-id")
    incremental_baseline = sub.add_parser("capture-incremental-baseline", help="只读归档非空白页完整审计、器件清单及全部引脚几何")
    incremental_baseline.add_argument("--port", type=int)
    incremental_baseline.add_argument("--window-id")
    drawing_svg = sub.add_parser("drawing-svg", help="只读导出当前原理图原生SVG供视觉审核")
    drawing_svg.add_argument("--port", type=int)
    drawing_svg.add_argument("--window-id")
    visual = sub.add_parser("review-drawing-visual", help="离线筛查原生SVG中可能遮挡文字的导线")
    visual.add_argument("after", type=Path, help="drawing-svg 归档的证据 JSON")
    visual.add_argument("--before", type=Path, help="同一原理图页修改前的 SVG 证据 JSON")
    visual.add_argument("--save", action="store_true")
    circuit_audit = sub.add_parser("audit-drawing-circuit", help="只读核对已完成电路的最终网表与详细DRC")
    circuit_audit.add_argument("snapshot", type=Path)
    circuit_audit.add_argument("plan", type=Path)
    circuit_audit.add_argument("--port", type=int)
    drawing_components = sub.add_parser("drawing-components", help="只读归档当前页器件库身份及放置属性，供准备方案")
    drawing_components.add_argument("--port", type=int)
    drawing_components.add_argument("--window-id")
    drawing_pins = sub.add_parser("drawing-pins", help="只读归档单个画布器件的引脚编号、名称与原始坐标")
    drawing_pins.add_argument("--primitive-id", required=True)
    drawing_pins.add_argument("--port", type=int)
    drawing_pins.add_argument("--window-id")
    drawing_project = sub.add_parser("drawing-project-info", help="只读归档当前工程文件配置及库来源元数据，不保存CAD")
    drawing_project.add_argument("--port", type=int)
    drawing_project.add_argument("--window-id")
    relocate = sub.add_parser("relocate-drawing-component", help="核验后移动指定原理图器件并修正位号")
    relocate.add_argument("snapshot", type=Path)
    relocate.add_argument("--primitive-id", required=True)
    relocate.add_argument("--project-device-uuid", required=True)
    relocate.add_argument("--from-x", type=float, required=True)
    relocate.add_argument("--from-y", type=float, required=True)
    relocate.add_argument("--from-designator", required=True)
    relocate.add_argument("--to-x", type=float, required=True)
    relocate.add_argument("--to-y", type=float, required=True)
    relocate.add_argument("--to-designator", required=True)
    relocate.add_argument("--port", type=int)
    relocate.add_argument("--window-id")
    drawing_search = sub.add_parser("drawing-device-search", help="只读搜索系统器件库，归档最多十条候选，不自动选型")
    drawing_search.add_argument("--keyword", required=True)
    drawing_search.add_argument("--port", type=int)
    drawing_search.add_argument("--window-id")
    drawing_details = sub.add_parser("drawing-device-details", help="只读归档指定库器件属性及子部件名称")
    drawing_details.add_argument("--library-uuid", required=True)
    drawing_details.add_argument("--device-uuid", required=True)
    drawing_details.add_argument("--port", type=int)
    drawing_details.add_argument("--window-id")
    archive = sub.add_parser("drawing-device-archive", help="只读归档库器件 elibz2，供核对符号和引脚几何")
    archive.add_argument("--library-uuid", required=True)
    archive.add_argument("--device-uuid", required=True)
    archive.add_argument("--port", type=int)
    archive.add_argument("--window-id")
    for name in ("prepare-drawing-execution", "approve-drawing-plan", "execute-drawing-plan"):
        command = sub.add_parser(name, help={
            "prepare-drawing-execution": "离线核验可执行参数和快照，输出应向用户展示的具体方案",
            "approve-drawing-plan": "记录真实对话中的方案认可；不会调用 CAD",
            "execute-drawing-plan": "消费一次认可，执行受限原理图绘制并留存逐步日志"}[name])
        command.add_argument("project", type=Path)
        command.add_argument("plan", type=Path)
        if name == "approve-drawing-plan":
            command.add_argument("--shown-plan-sha256", required=True)
            command.add_argument("--user-message", required=True)
            command.add_argument("--reference", required=True)
        if name == "execute-drawing-plan":
            command.add_argument("approval", type=Path)
            command.add_argument("--port", type=int)
    project_guidance = sub.add_parser("project-guide", help="读取项目级阶段指引")
    project_guidance.add_argument("--stage", choices=sorted(PROJECT_STATES), required=True)
    review = sub.add_parser("project-review", help="报告项目档案缺项、任务依赖和关联任务状态")
    review.add_argument("project", type=Path)
    for name in ("project-impact", "project-revise"):
        command = sub.add_parser(name, help="比较显式依赖影响" if name == "project-impact" else "保留原记录并归档项目修订")
        command.add_argument("previous", type=Path)
        command.add_argument("current", type=Path)
        if name == "project-revise":
            command.add_argument("--reason", required=True)
    guidance = sub.add_parser("guide", help="读取 agent 工程工作指引")
    guidance.add_argument("--mode", choices=tuple(MODES), required=True)
    guidance_source = guidance.add_mutually_exclusive_group()
    guidance_source.add_argument("--role-id", choices=tuple(sorted(ROLE_TEMPLATES)),
                                  help="按注册专家角色加载 docs/ 下的继承知识")
    guidance_source.add_argument("--pcb-phase", choices=("layout", "routing"),
                                  help="PCB 任务仅加载指定阶段的专家知识")
    guidance.add_argument("--compact-pcb", action="store_true",
                           help="省略通用多模式指引，仅输出 PCB 方法和阶段专家知识")
    connect = sub.add_parser("connect", help="启动 bridge 并等待嘉立创 EDA API Gateway 接入")
    connect.add_argument("--timeout", type=float, default=60, help="等待客户端秒数，0 表示只启动 bridge")
    connect.add_argument("--skill-dir", type=Path, help="已安装 easyeda-api-skill 目录")
    connect.add_argument("--window-id", help="等待指定 EDA 窗口")
    for name in ("status", "context", "schematic"):
        command = sub.add_parser(name)
        command.add_argument("--port", type=int, help="本机 bridge 端口；默认扫描 49620–49629")
        if name != "status":
            command.add_argument("--window-id", help="多个窗口时必须明确指定")
            command.add_argument("--save", action="store_true", help="归档上下文并输出路径")
    query = sub.add_parser("inspect", help="按位号/网表元件键/网络查询同一次网表导出的关联连接")
    query.add_argument("snapshot", type=Path)
    target = query.add_mutually_exclusive_group(required=True)
    target.add_argument("--designator")
    target.add_argument("--component-id")
    target.add_argument("--net")
    query.add_argument("--depth", type=int, default=1)
    query.add_argument("--limit", type=int, default=100)
    task = sub.add_parser("new-task", help="生成待分析任务，不自动生成工程建议")
    task.add_argument("--mode", choices=tuple(MODES), required=True)
    task.add_argument("--goal", required=True)
    task.add_argument("--constraint", action="append", default=[])
    task.add_argument("--interaction", choices=tuple(INTERACTIONS), default="advice")
    task.add_argument("--scope", choices=SCOPES, default="module")
    task.add_argument("--signal", choices=tuple(SIGNALS), action="append", default=[])
    task.add_argument("--missing", choices=tuple(QUERY_HINTS), action="append", default=[])
    task.add_argument("--pcb-phase", choices=("layout", "routing"),
                      help="PCB 任务阶段；默认 layout，布线任务指定 routing")
    inputs = task.add_mutually_exclusive_group()
    inputs.add_argument("--context", type=Path, help="已归档/手动输入的 context JSON")
    inputs.add_argument("--live", action="store_true", help="从已连接的客户端采集上下文")
    inputs.add_argument("--kicad-snapshot", type=Path, help="把 KiCad 磁盘快照绑定为待复核来源")
    task.add_argument("--port", type=int)
    task.add_argument("--window-id")
    for name in ("validate-task", "handoff"):
        command = sub.add_parser(name)
        command.add_argument("task", type=Path)
        if name == "handoff":
            command.add_argument("--include-kicad-sources", action="store_true",
                                 help="把已绑定 KiCad snapshot、原始 artifacts 及同一任务的 drawing-feedback 复制进交接包")
    import_packet = sub.add_parser("import-handoff", help="重核搬动后的交接包并生成重新绑定 KiCad 来源的本机任务")
    import_packet.add_argument("manifest", type=Path)
    datasheet = sub.add_parser("import-datasheet", help="保留手册原件与文字索引，供按问题查询")
    datasheet.add_argument("task", type=Path)
    datasheet.add_argument("file", type=Path)
    datasheet.add_argument("--manufacturer")
    datasheet.add_argument("--mpn")
    datasheet.add_argument("--primitive-id", help="上下文有多个元件时指定目标图元 ID")
    datasheet.add_argument("--revision", help="声明的手册修订；导入后仍须对照原件核对")
    catalog = sub.add_parser("datasheets", help="列出任务可访问的手册清单")
    catalog.add_argument("task", type=Path)
    search = sub.add_parser("datasheet-search", help="按具体问题的关键词查询手册")
    search.add_argument("manifest", type=Path, help="datasheet.json 访问清单")
    search.add_argument("--query", required=True)
    search.add_argument("--limit", type=int, default=20)
    page = sub.add_parser("datasheet-page", help="查阅手册完整页，可渲染 PDF 原页")
    page.add_argument("manifest", type=Path)
    page.add_argument("--page", type=int, required=True)
    page.add_argument("--render", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            result = {"data_root": str(initialize())}
        elif args.command == "modes":
            result = {k: {"name": v[0], "required_inputs": v[1]} for k, v in MODES.items()}
        elif args.command == "workflow":
            result = workflow_guide(args.interaction, args.scope, args.signal, args.missing, args.mode)
        elif args.command == "execution-backends":
            result = {"shared_decision_layer": True, "backends": [
                {"backend": name, "operation_names": get_provider(name).operation_names}
                for name in ("easyeda", "kicad")
            ], "limitations": ["provider 白名单不改变用户决定或 CAD 写入审批。"]}
        elif args.command == "capabilities":
            result = capabilities(args.editor_version)
        elif args.command == "kicad-capabilities":
            result = kicad_capability_matrix()
        elif args.command == "kicad-board-context":
            result = inspect_kicad_board(args.board)
        elif args.command == "new-kicad-board-plan":
            result = {"plan_path": str(new_kicad_board_plan(args.snapshot, args.project, args.schematic, args.board,
                                                          request=args.request))}
        elif args.command == "review-kicad-board-plan":
            result = review_kicad_board_plan(args.plan)
        elif args.command == "prepare-kicad-board-candidate":
            result = _candidate_summary(prepare_kicad_board_candidate(args.plan, args.kicad_cli, args.kicad_python))
        elif args.command == "new-kicad-layout-plan":
            result = {"plan_path": str(new_kicad_layout_plan(
                args.snapshot, args.project, args.schematic, args.board, fixed_references=args.fixed_reference,
                grid_mm=args.grid_mm, edge_margin_mm=args.edge_margin_mm,
                footprint_clearance_mm=args.footprint_clearance_mm, max_passes=args.max_passes,
                route_intents=read_json(args.route_intents) if args.route_intents else None))}
        elif args.command == "review-kicad-layout-plan":
            result = review_kicad_layout_plan(args.plan)
        elif args.command == "prepare-kicad-layout-candidate":
            result = _candidate_summary(prepare_kicad_layout_candidate(args.plan, args.kicad_cli, args.kicad_python))
        elif args.command == "kicad-schematic-context":
            result = inspect_kicad_schematic(args.schematic)
        elif args.command == "review-kicad-schematic-readability":
            result = review_kicad_schematic_readability(args.schematic, args.policy)
        elif args.command == "kicad-schematic-branch-context":
            result = inspect_kicad_schematic_branches(args.snapshot, args.schematic)
        elif args.command == "new-kicad-schematic-plan":
            result = {"plan_path": str(new_kicad_schematic_plan(
                args.project, args.schematic, args.request,
                connectivity_snapshot=args.connectivity_snapshot,
                readability_policy=read_json(args.readability_policy) if args.readability_policy else None,
                layout_only=args.layout_only,
                symbol_libraries=[{"nickname": nickname, "path": path}
                                  for nickname, path in args.symbol_library]))}
        elif args.command == "review-kicad-schematic-plan":
            result = review_kicad_schematic_plan(args.plan)
        elif args.command == "prepare-kicad-schematic-candidate":
            result = _candidate_summary(prepare_kicad_schematic_candidate(args.plan, args.kicad_cli))
        elif args.command == "new-kicad-footprint-plan":
            result = {"plan_path": str(new_kicad_footprint_plan(
                args.snapshot, args.project, args.schematic, args.board,
                library_path=args.library_path, library_nickname=args.library_nickname,
                footprint_name=args.footprint, reference=args.reference,
                x_mm=args.x_mm, y_mm=args.y_mm, rotation_deg=args.rotation_deg))}
        elif args.command == "review-kicad-footprint-plan":
            result = review_kicad_footprint_plan(args.plan)
        elif args.command == "prepare-kicad-footprint-candidate":
            result = _candidate_summary(prepare_kicad_footprint_candidate(args.plan, args.kicad_cli, args.kicad_python))
        elif args.command == "new-kicad-footprint-batch-plan":
            result = {"plan_path": str(new_kicad_footprint_batch_plan(args.plans))}
        elif args.command == "review-kicad-footprint-batch-plan":
            result = review_kicad_footprint_batch_plan(args.plan)
        elif args.command == "prepare-kicad-footprint-batch-candidate":
            result = _candidate_summary(prepare_kicad_footprint_batch_candidate(args.plan, args.kicad_cli, args.kicad_python))
        elif args.command == "new-kicad-footprint-autoplace-plan":
            result = {"plan_path": str(new_kicad_footprint_autoplace_plan(
                args.batch_plan, grid_mm=args.grid_mm, edge_margin_mm=args.edge_margin_mm,
                footprint_clearance_mm=args.footprint_clearance_mm,
                rotations_deg=args.rotation if args.rotation else (0, 90, 180, 270)))}
        elif args.command == "review-kicad-footprint-autoplace-plan":
            result = review_kicad_footprint_autoplace_plan(args.plan)
        elif args.command == "prepare-kicad-footprint-autoplace-candidate":
            result = _candidate_summary(prepare_kicad_footprint_autoplace_candidate(
                args.plan, args.kicad_cli, args.kicad_python))
        elif args.command == "new-kicad-route-plan":
            result = {"plan_path": str(new_kicad_route_plan(
                args.snapshot, args.project, args.schematic, args.board, args.router,
                max_passes=args.max_passes, threads=args.threads, nets=args.net if args.net else None))}
        elif args.command == "review-kicad-route-plan":
            result = review_kicad_route_plan(args.plan)
        elif args.command == "prepare-kicad-route-candidate":
            result = _candidate_summary(prepare_kicad_route_candidate(args.plan, args.kicad_cli, args.kicad_python))
        elif args.command == "export-kicad-candidate-project":
            result = export_kicad_candidate(args.manifest, args.destination, license_files=args.license_file)
        elif args.command == "review-kicad-release":
            result = review_kicad_release(args.manifest)
        elif args.command == "new-kicad-apply-plan":
            result = {"plan_path": str(new_kicad_apply_plan(
                args.manifest, args.project, decision_project=args.decision_project,
                task_path=args.task, recommendation_ids=args.recommendation_id, decision_ids=args.decision_id))}
        elif args.command == "review-kicad-apply-plan":
            result = review_kicad_apply_plan(args.plan)
        elif args.command == "approve-kicad-apply-plan":
            result = {"approval_path": str(approve_kicad_apply_plan(
                args.plan, shown_plan_sha256=args.shown_plan_sha256, user_message=args.user_message,
                reference=args.reference))}
        elif args.command == "execute-kicad-apply-plan":
            result = execute_kicad_apply_plan(args.plan, args.approval)
        elif args.command == "kicad-apply-trace":
            result = trace_kicad_apply_execution(args.plan)
        elif args.command == "kicad-apply-feedback":
            result = {"feedback_path": str(kicad_apply_feedback(args.plan, args.snapshot))}
        elif args.command == "kicad-pcb-trace":
            result = trace_kicad_pcb_execution(args.plan, args.snapshot)
        elif args.command == "kicad-pcb-feedback":
            result = {"feedback_path": str(kicad_pcb_feedback(
                args.plan, args.snapshot, args.drc_difference))}
        elif args.command == "bind-kicad-plan-origin":
            result = {"plan_path": str(bind_kicad_plan_origin(
                args.plan, args.decision_project, task_path=args.task,
                recommendation_ids=args.recommendation_id, decision_ids=args.decision_id))}
        elif args.command == "bind-kicad-project-source":
            result = {"project_revision_path": str(bind_kicad_snapshot_to_project(args.project, args.snapshot))}
        elif args.command == "kicad-capture":
            result = capture_kicad_project(args.project, args.schematic, args.board,
                                           args.kicad_cli, args.kicad_python)
        elif args.command == "kicad-live-capture":
            result = capture_kicad_live_board(socket_path=args.socket,
                                               project_path=args.project,
                                               board_path=args.board)
        elif args.command == "kicad-live-drc":
            result = audit_kicad_live_board(args.snapshot, args.kicad_cli, socket_path=args.socket)
        elif args.command == "compare-kicad-live-drc":
            result = compare_kicad_live_drc(args.before, args.after)
        elif args.command == "kicad-export":
            result = export_kicad_design(args.kind, args.project, args.kicad_cli,
                                         schematic=args.schematic, board=args.board)
        elif args.command == "new-kicad-pcb-plan":
            result = {"plan_path": str(new_kicad_pcb_plan(args.snapshot, args.request))}
        elif args.command == "review-kicad-pcb-plan":
            result = review_kicad_pcb_plan(args.plan)
        elif args.command == "approve-kicad-pcb-plan":
            result = {"approval_path": str(approve_kicad_pcb_plan(
                args.plan, shown_plan_sha256=args.shown_plan_sha256,
                user_message=args.user_message, reference=args.reference))}
        elif args.command == "execute-kicad-pcb-plan":
            result = execute_kicad_pcb_plan(args.plan, args.approval, socket_path=args.socket)
        elif args.command == "kicad-inspect":
            result = inspect_kicad_snapshot(args.snapshot, designator=args.designator,
                                            net=args.net, depth=args.depth, limit=args.limit)
            if args.save:
                path = write_new(initialize() / "kicad-queries" / (new_id("kicad-query") + ".json"), result)
                result = {"query_path": str(path), "query_sha256": digest(path),
                          "capture_state": result["capture_state"],
                          "snapshot_sha256": result["snapshot_sha256"],
                          "netlist_sha256": result["netlist_sha256"],
                          "query": result["query"],
                          "components_returned": len(result["components"]),
                          "nets_returned": len(result["nets"]),
                          "truncated": result["truncated"]}
        elif args.command == "pcb-capture":
            record = discover(args.port).pcb_capture(args.window_id, with_drc=not args.without_drc)
            result = {"snapshot_path": str(write_new(initialize() / "pcb-snapshots" /
                              (new_id("pcb") + ".json"), record)),
                      "source_sha256": record["source_sha256"], "complete": record["complete"],
                      "read_errors": record["read_errors"]}
        elif args.command == "new-pcb-plan":
            result = {"plan_path": str(new_pcb_plan(args.snapshot, args.schematic, args.intent,
                      args.request, args.component_id, args.net))}
        elif args.command == "pcb-workflow":
            from .pcb import workflow as pcb_workflow_guide
            result = pcb_workflow_guide(args.intent)
        elif args.command == "compare-pcb":
            from .pcb import compare as compare_pcb
            result = compare_pcb(read_json(args.before), read_json(args.after))
        elif args.command == "review-pcb-plan":
            result = review_pcb(read_json(args.plan))
        elif args.command == "approve-pcb-plan":
            result = {"approval_path": str(approve_pcb(read_json(args.plan), args.shown_plan_sha256,
                      args.user_message, args.reference))}
        elif args.command == "execute-pcb-plan":
            pcb_plan_record = read_json(args.plan)
            pcb_preview = review_pcb(pcb_plan_record)
            if args.window_id and args.window_id != pcb_preview["target"]["window_id"]:
                raise ValueError("PCB执行窗口与方案基线不一致")
            result = execute_pcb(pcb_plan_record, args.approval,
                                 lambda: discover(args.port), experimental=args.experimental_pcb)
        elif args.command == "inspect-pcb":
            result = inspect_pcb(read_json(args.snapshot), net=args.net, component_id=args.component_id)
        elif args.command == "export-pcb":
            result = export_pcb_files(discover(args.port), args.window_id)
        elif args.command == "product-review":
            result = review_product(read_json(args.product))
        elif args.command == "drawing-trace":
            result = plan_trace(read_json(args.project), read_json(args.plan))
        elif args.command == "compare-design-audits":
            result = compare_files(args.before, args.after, args.save)
        elif args.command == "drawing-feedback":
            result = {"feedback_path": str(drawing_feedback(read_json(args.project), read_json(args.plan), args.comparison))}
        elif args.command == "prepare-source-validation":
            result = prepare_validation(args.source, args.audit, args.property, args.value)
        elif args.command == "check-source-validation":
            result = check_validation(args.case, args.source_after, args.audit_after, args.save)
        elif args.command == "check-source-roundtrip":
            expected = read_json(args.expected_drc_added) if args.expected_drc_added else []
            result = check_roundtrip(args.case, args.trial_source, args.trial_audit,
                                     args.restored_source, args.restored_audit, expected, args.save)
        elif args.command == "execute-source-trial":
            result = execute_trial(args.case, args.shown_sha256, args.user_message, args.reference,
                                   lambda: discover(args.port), args.reviewed_lock_sha256, backend=args.backend)
        elif args.command == "query":
            result = discover(args.port).design_query(args.kind, args.window_id, args.primitive_id)
            if args.save:
                result = {"query_path": str(write_new(initialize() / "queries" / (new_id("query") + ".json"), result))}
        elif args.command == "new-project":
            result = {"project_path": str(new_project(args.name, args.goal, interaction=args.interaction, scope=args.scope))}
        elif args.command == "validate-project":
            validate_project(read_json(args.project))
            result = {"valid": True, "scope": "仅检查结构、引用和任务依赖；不判定阶段通过或工程正确性"}
        elif args.command == "new-drawing-plan":
            result = {"plan_path": str(new_drawing_plan(read_json(args.project), args.request,
                      task_path=args.task, recommendation_ids=args.recommendation_id, decision_ids=args.decision_id))}
        elif args.command == "review-drawing-plan":
            result = review_drawing_plan(read_json(args.project), read_json(args.plan))
        elif args.command == "drawing-snapshot":
            result = {"snapshot_path": str(capture_snapshot(discover(args.port), args.window_id))}
        elif args.command == "capture-incremental-baseline":
            from .drawing_incremental import capture_baseline
            bundle = capture_baseline(discover(args.port), args.window_id)
            path = write_new(initialize() / "incremental-baselines" / (new_id("baseline") + ".json"), bundle)
            result = {"baseline_path": str(path), "baseline_sha256": digest(path)}
        elif args.command == "drawing-svg":
            record = discover(args.port).drawing_svg(args.window_id)
            path = write_new(initialize() / "drawing-snapshots" / (new_id("svg") + ".json"), record)
            svg_path = path.with_suffix(".svg")
            with svg_path.open("x", encoding="utf-8") as stream:
                stream.write(record["svg"])
            result = {"evidence_path": str(path), "svg_path": str(svg_path)}
        elif args.command == "review-drawing-visual":
            from .drawing_visual import review_files
            result = review_files(args.after, args.before, args.save)
        elif args.command == "audit-drawing-circuit":
            snapshot = read_json(args.snapshot)
            plan = read_json(args.plan)
            validate_snapshot(snapshot)
            if plan.get("execution_contract") != CONTRACT:
                raise ValueError("只支持 schematic-circuit-v3 审计计划")
            validate_circuit(plan, snapshot)
            raw = discover(args.port).drawing_circuit_audit(snapshot)
            summary = audit_circuit(raw, snapshot, {**plan, "result_designators": {}})
            path = write_new(initialize() / "drawing-audits" / (new_id("audit") + ".json"),
                             {"snapshot_path": str(args.snapshot.resolve()), "plan_path": str(args.plan.resolve()),
                              "raw": raw, "summary": summary})
            result = {"audit_path": str(path), "summary": summary}
        elif args.command == "drawing-components":
            record = discover(args.port).drawing_components(args.window_id)
            result = {"components_path": str(write_new(initialize() / "drawing-snapshots" /
                      (new_id("components") + ".json"), record)), "total": record["total"], "truncated": record["truncated"]}
        elif args.command == "drawing-device-search":
            record = discover(args.port).search_drawing_devices(args.keyword, args.window_id)
            result = {"search_path": str(write_new(initialize() / "drawing-snapshots" /
                      (new_id("device-search") + ".json"), record)), "count": len(record["items"])}
        elif args.command == "drawing-pins":
            record = discover(args.port).drawing_pins(args.primitive_id, args.window_id)
            result = {"pins_path": str(write_new(initialize() / "drawing-snapshots" /
                      (new_id("pins") + ".json"), record)), "total": record["total"], "truncated": record["truncated"]}
        elif args.command == "drawing-device-details":
            record = discover(args.port).drawing_device_details(args.library_uuid, args.device_uuid, args.window_id)
            result = {"details_path": str(write_new(initialize() / "drawing-snapshots" /
                      (new_id("device-details") + ".json"), record))}
        elif args.command == "drawing-project-info":
            record = discover(args.port).drawing_project_info(args.window_id)
            result = {"project_info_path": str(write_new(initialize() / "drawing-snapshots" /
                      (new_id("project-info") + ".json"), record))}
        elif args.command == "relocate-drawing-component":
            snapshot = read_json(args.snapshot)
            bridge = discover(args.port)
            if args.window_id and args.window_id != snapshot["window_id"]:
                raise ValueError("--window-id 必须与快照窗口一致")
            result = bridge.drawing_relocate_component(
                snapshot, args.primitive_id, args.project_device_uuid,
                {"x": args.from_x, "y": args.from_y, "designator": args.from_designator},
                {"x": args.to_x, "y": args.to_y, "designator": args.to_designator})
        elif args.command == "drawing-device-archive":
            record = discover(args.port).drawing_device_archive(args.library_uuid, args.device_uuid, args.window_id)
            result = {"archive_path": str(write_new(initialize() / "drawing-snapshots" /
                      (new_id("device-archive") + ".json"), record))}
        elif args.command == "prepare-drawing-execution":
            checked, _ = preflight(read_json(args.project), read_json(args.plan), for_execution=False)
            result = {**checked["preview"], **{k: checked[k] for k in ("route_metrics", "layout_review") if k in checked}}
        elif args.command == "approve-drawing-plan":
            result = {"approval_path": str(approve_plan(read_json(args.project), read_json(args.plan),
                      args.shown_plan_sha256, args.user_message, args.reference))}
        elif args.command == "execute-drawing-plan":
            result = execute_plan(read_json(args.project), read_json(args.plan), args.approval,
                                  lambda: discover(args.port))
        elif args.command == "project-guide":
            result = {"stage": args.stage, "guide": stage_guide(args.stage)}
        elif args.command == "project-review":
            result = project_review(read_json(args.project), args.project)
        elif args.command == "project-impact":
            result = project_impact(read_json(args.previous), read_json(args.current))
        elif args.command == "project-revise":
            result = {"project_path": str(revise_project(args.previous, args.current, args.reason))}
        elif args.command == "guide":
            result = {"mode": args.mode, "role_id": args.role_id,
                      "pcb_phase": args.pcb_phase,
                      "guide": guide(args.mode, role_id=args.role_id, pcb_phase=args.pcb_phase,
                                     compact_pcb=args.compact_pcb)}
        elif args.command == "status":
            bridge = discover(args.port)
            result = {"port": bridge.port, "health": bridge.health(), "windows": bridge.windows()}
        elif args.command == "connect":
            result = connect_api(args.timeout, args.skill_dir, args.window_id,
                                 progress=lambda message: print(message, file=sys.stderr, flush=True))
            result["status_path"] = str(write_new(
                external(initialize() / "connections" / (new_id("connection") + ".json")),
                {**result, "captured_at": now()},
            ))
        elif args.command == "context":
            result = discover(args.port).capture(args.window_id)
            if args.save:
                path = external(initialize() / "contexts" / (new_id("context") + ".json"))
                result = {"context_path": str(write_new(path, result))}
        elif args.command == "schematic":
            result = discover(args.port).schematic(args.window_id)
            if args.save:
                path = external(initialize() / "contexts" / (new_id("schematic") + ".json"))
                result = {"snapshot_path": str(write_new(path, result))}
        elif args.command == "inspect":
            result = neighborhood(read_json(args.snapshot), designator=args.designator,
                                  component_id=args.component_id, net=args.net,
                                  depth=args.depth, limit=args.limit)
            result['snapshot_path'] = str(args.snapshot.resolve())
        elif args.command == "datasheets":
            task_record = read_json(args.task)
            validate_task(task_record)
            result = {"datasheets": task_record.get("datasheets", []),
                      "hint": "report_path 指向手册访问清单；用 datasheet-search/page 按需查询"}
        elif args.command == "datasheet-search":
            result = search_document(args.manifest, args.query, args.limit)
        elif args.command == "datasheet-page":
            result = read_page(args.manifest, args.page, args.render)
        elif args.command == "new-task":
            if not args.live and (args.port is not None or args.window_id is not None):
                raise ValueError("--port/--window-id 需要 --live")
            context = read_json(args.context) if args.context else None
            sources = [make_snapshot_source(args.kicad_snapshot)] if args.kicad_snapshot else []
            if args.live:
                context = discover(args.port).capture(args.window_id)
            if context is not None:
                validate_context(context)
            result = {"task_path": str(create_task(args.mode, args.goal, args.constraint, context,
                      interaction=args.interaction, scope=args.scope, signals=args.signal, missing=args.missing,
                      sources=sources, pcb_phase=args.pcb_phase))}
        elif args.command == "validate-task":
            validate_task(read_json(args.task))
            result = {"valid": True, "scope": "仅检查记录结构与引用关系，不验证工程正确性"}
        elif args.command == "handoff":
            result = {"manifest_path": str(handoff(args.task,
                                                     include_kicad_sources=args.include_kicad_sources))}
        elif args.command == "import-handoff":
            result = {"task_path": str(import_handoff(args.manifest))}
        elif args.command == "import-datasheet":
            result = {"task_path": str(import_datasheet(args.task, args.file,
                                                         manufacturer=args.manufacturer, mpn=args.mpn,
                                                         primitive_id=args.primitive_id, revision=args.revision))}
    except (OSError, ValueError, KeyError, TypeError, BridgeError) as exc:
        print(f"失败：{exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.command == "execute-drawing-plan":
        return 0 if result["status"] == "verified" else 3
    if args.command == "execute-pcb-plan":
        return 0 if result["status"] == "verified" else 3
    if args.command == "execute-kicad-pcb-plan":
        return 0 if result["status"] == "operations_verified" else 3
    if args.command == "execute-kicad-apply-plan":
        return 0 if result["status"] == "applied_and_verified" else 3
    if args.command == "prepare-kicad-board-candidate" and result["status"] == "failed":
        return 3
    if args.command == "execute-source-trial":
        return 0 if result["status"] == "property_observed" else 3
    if args.command == "connect" and result["status"] != "connected":
        # timeout=0 explicitly asks only for a running bridge.
        return 0 if args.timeout == 0 and not args.window_id and result["status"] == "waiting_for_client" else 3
    return 0
