"""Shared decision records remain authoritative across native KiCad execution."""
from __future__ import annotations

from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from easyeda_assist.cli import main
from easyeda_assist.kicad_plan_origin import bind_origin, combine_origins
from easyeda_assist.kicad_schematic import new_plan, review_plan
from easyeda_assist.project import new_project
from easyeda_assist.storage import digest, read_json, write_new
from easyeda_assist.traceability import make_decision_context, validate_decision_context
from test_kicad_schematic import FIXTURE
from test_workflow_build import advice


class KiCadPlanOriginTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        environment = patch.dict("os.environ", {"EASYEDA_ASSIST_DATA_DIR": str(self.root / "data")})
        environment.start()
        self.addCleanup(environment.stop)
        path = new_project("Shared decisions", "Drive CAD providers from the same task and project")
        project = read_json(path)
        project["decisions"] = [{"id": "keep-component", "status": "open", "rationale": "Fixture only"}]
        self.decision_project = write_new(self.root / "decision-project.json", project)
        self.task = write_new(self.root / "task.json", advice())
        self.cad_folder = self.root / "cad"
        self.cad_folder.mkdir()
        self.project = self.cad_folder / "Board.kicad_pro"
        self.schematic = self.cad_folder / "Board.kicad_sch"
        self.project.write_bytes(b"{}")
        self.schematic.write_text(FIXTURE, encoding="utf-8")
        self.original = new_plan(self.project, self.schematic, "Update the fixture resistor value")
        native = read_json(self.original)
        native["operations"] = [{"id": "value", "operation": "set_symbol_property", "rationale": "Fixture stimulus",
                                 "parameters": {"reference": "R1", "uuid": "symbol-1", "field": "Value",
                                                "before": "47", "after": "100"}}]
        self.original.write_text(json.dumps(native), encoding="utf-8")

    def _bind(self):
        return bind_origin(self.original, self.decision_project, task_path=self.task,
                           recommendation_ids=["r1"], decision_ids=["keep-component"])

    def test_native_plan_uses_existing_project_task_and_recommendation_without_changing_inputs(self):
        before = {path: digest(path) for path in (self.original, self.task, self.decision_project, self.schematic)}
        bound = self._bind()
        self.assertTrue(review_plan(bound)["valid"])
        value = read_json(bound)
        context = value["decision_context"]
        self.assertEqual(context["project_id"], read_json(self.decision_project)["id"])
        self.assertEqual(context["origin"]["task"]["task_id"], "t1")
        self.assertEqual(context["origin"]["task"]["recommendations"][0]["id"], "r1")
        self.assertEqual(value["operations"], read_json(self.original)["operations"])
        self.assertEqual({path: digest(path) for path in before}, before)
        self.assertFalse((Path(bound).parent / "approval.json").exists())
        self.assertFalse((Path(bound).parent / "claim.json").exists())

    def test_task_change_prevents_schematic_candidate_preflight(self):
        bound = self._bind()
        task = read_json(self.task)
        task["recommendations"][0]["validation"] = ["Changed verification requirement"]
        self.task.write_text(json.dumps(task), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "任务或建议依据已变化"):
            review_plan(bound)

    def test_progress_metadata_is_allowed_but_changed_design_decision_is_not(self):
        bound = self._bind()
        project = read_json(self.decision_project)
        project["updated_at"] = "progress-only change"
        self.decision_project.write_text(json.dumps(project), encoding="utf-8")
        self.assertTrue(review_plan(bound)["valid"])
        project["decisions"][0]["rationale"] = "Changed engineering decision"
        self.decision_project.write_text(json.dumps(project), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "共享项目决策上下文已变化"):
            review_plan(bound)

    def test_composite_plan_preserves_bound_children_and_refuses_conflicting_contexts(self):
        first = make_decision_context(self.decision_project, decision_ids=["keep-component"])
        second = make_decision_context(new_project("Another board", "Independent decisions"))
        self.assertEqual(combine_origins({}, [{"decision_context": first}, {}]), first)
        with self.assertRaisesRegex(ValueError, "不同的共享决策来源"):
            combine_origins({"decision_context": second}, [{"decision_context": first}])

    def test_history_structure_can_be_checked_when_current_decisions_are_unavailable(self):
        context = make_decision_context(self.decision_project)
        self.decision_project.unlink()
        validate_decision_context(context, check_files=False)
        with self.assertRaises(OSError):
            validate_decision_context(context)
        invalid = deepcopy(context)
        invalid["origin"]["decisions"] = [{"id": "x", "sha256": "bad"}]
        with self.assertRaisesRegex(ValueError, "摘要无效"):
            validate_decision_context(invalid, check_files=False)

    def test_bind_cli_is_offline_and_refuses_non_kicad_plans(self):
        output = io.StringIO()
        with patch("easyeda_assist.cli.discover", side_effect=AssertionError("unexpected EasyEDA connection")), \
             redirect_stdout(output):
            self.assertEqual(main(["bind-kicad-plan-origin", str(self.original), "--decision-project",
                                   str(self.decision_project), "--decision-id", "keep-component"]), 0)
        bound = Path(json.loads(output.getvalue())["plan_path"])
        self.assertTrue(review_plan(bound)["valid"])
        with self.assertRaisesRegex(ValueError, "KiCad native plan"):
            bind_origin(self.task, self.decision_project)

    def test_every_native_provider_rejects_stale_shared_decisions_before_cad_access(self):
        from easyeda_assist.kicad_board_edit import review_plan as board_review
        from easyeda_assist.kicad_layout import review_plan as layout_review
        from easyeda_assist.kicad_pcb_execution import review_plan as live_review
        from easyeda_assist.kicad_routing import review_plan as route_review
        from easyeda_assist.kicad_footprint_candidates import (review_footprint_plan, review_footprint_batch_plan,
                                                             review_footprint_autoplace_plan)
        context = make_decision_context(self.decision_project)
        project = read_json(self.decision_project)
        project["goal"] = "A changed design goal"
        self.decision_project.write_text(json.dumps(project), encoding="utf-8")
        cases = [("kicad-schematic-candidate-plan", review_plan), ("kicad-board-edit-plan", board_review),
                 ("kicad-existing-footprint-layout-plan", layout_review), ("kicad-pcb-plan", live_review),
                 ("kicad-autoroute-candidate-plan", route_review),
                 ("kicad-footprint-candidate-plan", review_footprint_plan),
                 ("kicad-footprint-batch-candidate-plan", review_footprint_batch_plan),
                 ("kicad-footprint-autoplace-plan", review_footprint_autoplace_plan)]
        for index, (kind, reviewer) in enumerate(cases):
            path = write_new(self.root / f"provider-{index}.json",
                             {"schema_version": 1, "kind": kind, "decision_context": context})
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "共享项目决策上下文已变化"):
                reviewer(path)


if __name__ == "__main__":
    unittest.main()
