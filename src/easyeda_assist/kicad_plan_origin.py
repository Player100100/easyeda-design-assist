"""Attach shared project/task decisions to fixed KiCad native plans."""
from __future__ import annotations

from pathlib import Path

from .storage import external, initialize, new_id, now, read_json, write_new
from .traceability import archive_decision_evidence, make_decision_context, validate_decision_context


PLAN_KINDS = frozenset({
    "kicad-schematic-candidate-plan", "kicad-footprint-candidate-plan",
    "kicad-footprint-batch-candidate-plan", "kicad-footprint-autoplace-plan",
    "kicad-autoroute-candidate-plan", "kicad-existing-footprint-layout-plan",
    "kicad-board-edit-plan", "kicad-pcb-plan",
})


def check_origin(plan):
    if isinstance(plan, dict):
        validate_decision_context(plan.get("decision_context"))


def combine_origins(plan, children):
    """A composite plan may not drop or replace a bound child's decisions."""
    contexts = [item.get("decision_context") for item in [plan, *children] if item.get("decision_context") is not None]
    if contexts and any(item != contexts[0] for item in contexts[1:]):
        raise ValueError("KiCad 组合计划绑定了不同的共享决策来源")
    return contexts[0] if contexts else None


def bind_origin(plan_path, decision_project, *, task_path=None, recommendation_ids=(), decision_ids=()):
    """Create a new plan revision; never transfer an approval or execution claim."""
    path = external(Path(plan_path).expanduser().resolve(strict=True))
    plan = read_json(path)
    if not isinstance(plan, dict) or plan.get("schema_version") != 1 or plan.get("kind") not in PLAN_KINDS:
        raise ValueError("需要受支持的 KiCad native plan；应用计划在 new-kicad-apply-plan 中绑定来源")
    context = make_decision_context(decision_project, task_path=task_path,
                                    recommendation_ids=recommendation_ids, decision_ids=decision_ids)
    revision = {**plan, "id": new_id("kicad-bound-plan"), "created_at": now(), "decision_context": context}
    folder = external(initialize() / "kicad-bound-plans" / revision["id"])
    folder.mkdir(parents=True, exist_ok=False)
    if plan["kind"] == "kicad-pcb-plan":
        revision["decision_evidence"] = archive_decision_evidence(context, folder)
    elif plan["kind"] == "kicad-autoroute-candidate-plan":
        revision["decision_evidence"] = archive_decision_evidence(context, folder)
    return write_new(folder / "plan.json", revision)
