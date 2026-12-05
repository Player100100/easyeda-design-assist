"""KiCad execution provider.

This module is the only command-layer boundary for KiCad.  The implementation
modules remain independently testable and are loaded lazily, so installing the
core package does not require KiCad, kicad-python, or an active editor.
"""
from __future__ import annotations

import importlib
from typing import Any

from .contracts import ProviderOperationError


class KicadExecutionProvider:
    backend = "kicad"

    # Keep this table explicit.  It is an allow-list, not a way to execute a
    # user supplied module/function name.
    _OPERATIONS = {
        "capability_matrix": ("kicad_capabilities", "capability_matrix"),
        "capture_project": ("kicad_capture", "capture_project"),
        "make_snapshot_source": ("kicad_capture", "make_snapshot_source"),
        "inspect_snapshot": ("kicad_inspect", "inspect"),
        "capture_live_board": ("kicad_live", "capture_live_board"),
        "audit_live_board": ("kicad_live", "audit_live_board"),
        "compare_live_drc": ("kicad_live", "compare_live_drc"),
        "export_design": ("kicad_exports", "export_design"),
        "new_pcb_plan": ("kicad_pcb_execution", "new_plan"),
        "review_pcb_plan": ("kicad_pcb_execution", "review_plan"),
        "approve_pcb_plan": ("kicad_pcb_execution", "approve_plan"),
        "execute_pcb_plan": ("kicad_pcb_execution", "execute_plan"),
        "trace_pcb_execution": ("kicad_pcb_execution", "trace_execution"),
        "inspect_schematic": ("kicad_schematic", "inspect_schematic"),
        "review_schematic_readability": ("kicad_schematic_readability", "review_readability"),
        "new_schematic_plan": ("kicad_schematic", "new_plan"),
        "review_schematic_plan": ("kicad_schematic", "review_plan"),
        "prepare_schematic_candidate": ("kicad_schematic", "prepare_candidate"),
        "inspect_schematic_branches": ("kicad_schematic_branch", "context"),
        "new_footprint_plan": ("kicad_footprint_candidates", "new_footprint_plan"),
        "review_footprint_plan": ("kicad_footprint_candidates", "review_footprint_plan"),
        "prepare_footprint_candidate": ("kicad_footprint_candidates", "prepare_footprint_candidate"),
        "new_footprint_batch_plan": ("kicad_footprint_candidates", "new_footprint_batch_plan"),
        "review_footprint_batch_plan": ("kicad_footprint_candidates", "review_footprint_batch_plan"),
        "prepare_footprint_batch_candidate": ("kicad_footprint_candidates", "prepare_footprint_batch_candidate"),
        "new_footprint_autoplace_plan": ("kicad_footprint_candidates", "new_footprint_autoplace_plan"),
        "review_footprint_autoplace_plan": ("kicad_footprint_candidates", "review_footprint_autoplace_plan"),
        "prepare_footprint_autoplace_candidate": ("kicad_footprint_candidates", "prepare_footprint_autoplace_candidate"),
        "new_route_plan": ("kicad_routing", "new_plan"),
        "review_route_plan": ("kicad_routing", "review_plan"),
        "prepare_route_candidate": ("kicad_routing", "prepare_candidate"),
        "bind_project_snapshot": ("kicad_project", "bind_snapshot"),
        "export_candidate": ("kicad_release", "export_candidate"),
        "review_release": ("kicad_release", "review_release"),
        "new_apply_plan": ("kicad_apply", "new_plan"),
        "review_apply_plan": ("kicad_apply", "review_plan"),
        "approve_apply_plan": ("kicad_apply", "approve_plan"),
        "execute_apply_plan": ("kicad_apply", "execute_plan"),
        "trace_apply_execution": ("kicad_apply", "trace_execution"),
        "bind_plan_origin": ("kicad_plan_origin", "bind_origin"),
        "apply_feedback": ("kicad_feedback", "apply_feedback"),
        "apply_live_pcb_feedback": ("kicad_feedback", "apply_live_pcb_feedback"),
        "new_layout_plan": ("kicad_layout", "new_plan"),
        "review_layout_plan": ("kicad_layout", "review_plan"),
        "prepare_layout_candidate": ("kicad_layout", "prepare_candidate"),
        "inspect_board": ("kicad_board_edit", "inspect_board"),
        "new_board_plan": ("kicad_board_edit", "new_plan"),
        "review_board_plan": ("kicad_board_edit", "review_plan"),
        "prepare_board_candidate": ("kicad_board_edit", "prepare_candidate"),
    }

    @property
    def operation_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._OPERATIONS))

    def _resolve(self, operation: str):
        try:
            module_name, function_name = self._OPERATIONS[operation]
        except KeyError as exc:
            raise ProviderOperationError(
                f"KiCad execution operation 未列入白名单: {operation!r}") from exc
        module = importlib.import_module(f"{__package__.rsplit('.', 1)[0]}.{module_name}")
        function = getattr(module, function_name, None)
        if not callable(function):
            raise ProviderOperationError(f"KiCad execution operation 实现缺失: {operation}")
        return function

    def invoke(self, operation: str, *args: Any, **kwargs: Any) -> Any:
        return self._resolve(operation)(*args, **kwargs)

    def export_kinds(self):
        module = importlib.import_module(f"{__package__.rsplit('.', 1)[0]}.kicad_exports")
        return module.EXPORT_KINDS

    @property
    def command_names(self) -> tuple[str, ...]:
        return tuple(sorted(_COMMANDS))

    def handles_command(self, command: str) -> bool:
        return command in _COMMANDS

    def dispatch(self, args):
        """Execute one registered KiCad CLI command and shape its report."""
        try:
            handler = _COMMANDS[args.command]
        except KeyError as exc:
            raise ProviderOperationError(f"KiCad command 未列入 provider: {args.command!r}") from exc
        return handler(self, args)

    def __getattr__(self, name: str):
        # Compatibility aliases used by the CLI are still resolved through
        # the allow-list, never through arbitrary attribute names.
        if name in self._OPERATIONS:
            return self._resolve(name)
        raise AttributeError(name)


provider = KicadExecutionProvider()


def _candidate_summary(report: dict) -> dict:
    fields = ("kind", "status", "plan_sha256", "candidate_board", "candidate_board_sha256",
              "decision_context", "candidate_schematic", "candidate_sha256", "manifest_path",
              "manifest_sha256", "writes_original", "writes_editor", "engineering_validation",
              "unselected_track_geometry_preserved", "unconnected_before", "unconnected_after",
              "placement_strategy", "autoplace_plan_path", "readability", "readability_policy_passed")
    return {key: report[key] for key in fields if key in report}


def _simple(operation, *names, wrap=None, kwargs=None):
    def run(provider: KicadExecutionProvider, args):
        values = [getattr(args, name) for name in names]
        result = provider.invoke(operation, *values, **(kwargs(args) if kwargs else {}))
        return wrap(result) if wrap else result
    return run


def _plan_result(operation, *names, kwargs=None):
    return _simple(operation, *names, wrap=lambda path: {"plan_path": str(path)}, kwargs=kwargs)


def _approval_result(operation, *names, kwargs=None):
    return _simple(operation, *names, wrap=lambda path: {"approval_path": str(path)}, kwargs=kwargs)


def _candidate(operation, *names):
    return _simple(operation, *names, wrap=_candidate_summary)


def _readability_policy(path):
    from ..storage import read_json
    return read_json(path) if path is not None else None


def _inspect_saved(provider: KicadExecutionProvider, args):
    from ..storage import digest, initialize, new_id, write_new
    result = provider.invoke("inspect_snapshot", args.snapshot,
                             designator=args.designator, net=args.net,
                             depth=args.depth, limit=args.limit)
    if not args.save:
        return result
    path = write_new(initialize() / "kicad-queries" / (new_id("kicad-query") + ".json"), result)
    return {"query_path": str(path), "query_sha256": digest(path),
            "capture_state": result["capture_state"], "snapshot_sha256": result["snapshot_sha256"],
            "netlist_sha256": result["netlist_sha256"], "query": result["query"],
            "components_returned": len(result["components"]), "nets_returned": len(result["nets"]),
            "truncated": result["truncated"]}


_COMMANDS = {
    "kicad-capabilities": _simple("capability_matrix"),
    "kicad-board-context": _simple("inspect_board", "board"),
    "new-kicad-board-plan": _plan_result("new_board_plan", "snapshot", "project", "schematic", "board",
                                            kwargs=lambda a: {"request": a.request}),
    "review-kicad-board-plan": _simple("review_board_plan", "plan"),
    "prepare-kicad-board-candidate": _candidate("prepare_board_candidate", "plan", "kicad_cli", "kicad_python"),
    "new-kicad-layout-plan": _plan_result("new_layout_plan", "snapshot", "project", "schematic", "board",
                                              kwargs=lambda a: {"fixed_references": a.fixed_reference,
                                                                "grid_mm": a.grid_mm,
                                                                "edge_margin_mm": a.edge_margin_mm,
                                                                "footprint_clearance_mm": a.footprint_clearance_mm,
                                                                "max_passes": a.max_passes}),
    "review-kicad-layout-plan": _simple("review_layout_plan", "plan"),
    "prepare-kicad-layout-candidate": _candidate("prepare_layout_candidate", "plan", "kicad_cli", "kicad_python"),
    "kicad-schematic-context": _simple("inspect_schematic", "schematic"),
    "review-kicad-schematic-readability": _simple("review_schematic_readability", "schematic",
                                                kwargs=lambda a: {"policy_path": a.policy}),
    "kicad-schematic-branch-context": _simple("inspect_schematic_branches", "snapshot", "schematic"),
    "new-kicad-schematic-plan": _plan_result("new_schematic_plan", "project", "schematic", "request",
                                                kwargs=lambda a: {
                                                    "connectivity_snapshot": a.connectivity_snapshot,
                                                    "readability_policy": _readability_policy(a.readability_policy),
                                                    "layout_only": a.layout_only,
                                                    "symbol_libraries": [{"nickname": name, "path": path}
                                                                         for name, path in a.symbol_library]}),
    "review-kicad-schematic-plan": _simple("review_schematic_plan", "plan"),
    "prepare-kicad-schematic-candidate": _candidate("prepare_schematic_candidate", "plan", "kicad_cli"),
    "new-kicad-footprint-plan": _plan_result("new_footprint_plan", "snapshot", "project", "schematic", "board",
                                                kwargs=lambda a: {"library_path": a.library_path,
                                                                  "library_nickname": a.library_nickname,
                                                                  "footprint_name": a.footprint,
                                                                  "reference": a.reference,
                                                                  "x_mm": a.x_mm, "y_mm": a.y_mm,
                                                                  "rotation_deg": a.rotation_deg}),
    "review-kicad-footprint-plan": _simple("review_footprint_plan", "plan"),
    "prepare-kicad-footprint-candidate": _candidate("prepare_footprint_candidate", "plan", "kicad_cli", "kicad_python"),
    "new-kicad-footprint-batch-plan": _plan_result("new_footprint_batch_plan", "plans"),
    "review-kicad-footprint-batch-plan": _simple("review_footprint_batch_plan", "plan"),
    "prepare-kicad-footprint-batch-candidate": _candidate("prepare_footprint_batch_candidate", "plan", "kicad_cli", "kicad_python"),
    "new-kicad-footprint-autoplace-plan": _plan_result("new_footprint_autoplace_plan", "batch_plan",
                                                          kwargs=lambda a: {"grid_mm": a.grid_mm,
                                                                            "edge_margin_mm": a.edge_margin_mm,
                                                                            "footprint_clearance_mm": a.footprint_clearance_mm,
                                                                            "rotations_deg": a.rotation if a.rotation else (0, 90, 180, 270)}),
    "review-kicad-footprint-autoplace-plan": _simple("review_footprint_autoplace_plan", "plan"),
    "prepare-kicad-footprint-autoplace-candidate": _candidate("prepare_footprint_autoplace_candidate", "plan", "kicad_cli", "kicad_python"),
    "new-kicad-route-plan": _plan_result("new_route_plan", "snapshot", "project", "schematic", "board", "router",
                                            kwargs=lambda a: {"max_passes": a.max_passes, "threads": a.threads,
                                                              "nets": a.net or None}),
    "review-kicad-route-plan": _simple("review_route_plan", "plan"),
    "prepare-kicad-route-candidate": _candidate("prepare_route_candidate", "plan", "kicad_cli", "kicad_python"),
    "export-kicad-candidate-project": _simple("export_candidate", "manifest", "destination",
                                                 kwargs=lambda a: {"license_files": a.license_file}),
    "review-kicad-release": _simple("review_release", "manifest"),
    "new-kicad-apply-plan": _plan_result("new_apply_plan", "manifest", "project",
                                            kwargs=lambda a: {"decision_project": a.decision_project,
                                                              "task_path": a.task,
                                                              "recommendation_ids": a.recommendation_id,
                                                              "decision_ids": a.decision_id}),
    "review-kicad-apply-plan": _simple("review_apply_plan", "plan"),
    "approve-kicad-apply-plan": _approval_result("approve_apply_plan", "plan",
                                                    kwargs=lambda a: {"shown_plan_sha256": a.shown_plan_sha256,
                                                                      "user_message": a.user_message,
                                                                      "reference": a.reference}),
    "execute-kicad-apply-plan": _simple("execute_apply_plan", "plan", "approval"),
    "kicad-apply-trace": _simple("trace_apply_execution", "plan"),
    "kicad-apply-feedback": _simple("apply_feedback", "plan", "snapshot",
                                      wrap=lambda path: {"feedback_path": str(path)}),
    "kicad-pcb-trace": _simple("trace_pcb_execution", "plan", "snapshot"),
    "kicad-pcb-feedback": _simple("apply_live_pcb_feedback", "plan", "snapshot", "drc_difference",
                                    wrap=lambda path: {"feedback_path": str(path)}),
    "bind-kicad-plan-origin": _plan_result("bind_plan_origin", "plan", "decision_project",
                                              kwargs=lambda a: {"task_path": a.task,
                                                                "recommendation_ids": a.recommendation_id,
                                                                "decision_ids": a.decision_id}),
    "bind-kicad-project-source": _simple("bind_project_snapshot", "project", "snapshot",
                                            wrap=lambda path: {"project_revision_path": str(path)}),
    "kicad-capture": _simple("capture_project", "project", "schematic", "board", "kicad_cli", "kicad_python"),
    "kicad-live-capture": _simple("capture_live_board", kwargs=lambda a: {"socket_path": a.socket,
                                                                            "project_path": a.project,
                                                                            "board_path": a.board}),
    "kicad-live-drc": _simple("audit_live_board", "snapshot", "kicad_cli",
                                kwargs=lambda a: {"socket_path": a.socket}),
    "compare-kicad-live-drc": _simple("compare_live_drc", "before", "after"),
    "kicad-export": _simple("export_design", "kind", "project", "kicad_cli",
                              kwargs=lambda a: {"schematic": a.schematic, "board": a.board}),
    "new-kicad-pcb-plan": _plan_result("new_pcb_plan", "snapshot", "request"),
    "review-kicad-pcb-plan": _simple("review_pcb_plan", "plan"),
    "approve-kicad-pcb-plan": _approval_result("approve_pcb_plan", "plan",
                                                  kwargs=lambda a: {"shown_plan_sha256": a.shown_plan_sha256,
                                                                    "user_message": a.user_message,
                                                                    "reference": a.reference}),
    "execute-kicad-pcb-plan": _simple("execute_pcb_plan", "plan", "approval",
                                        kwargs=lambda a: {"socket_path": a.socket}),
    "kicad-inspect": _inspect_saved,
}

__all__ = ["KicadExecutionProvider", "provider"]
