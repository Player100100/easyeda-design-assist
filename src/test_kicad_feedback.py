from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

from easyeda_assist.cli import main
from easyeda_assist.kicad_apply import execute_plan, new_plan, trace_execution
from easyeda_assist.kicad_feedback import apply_feedback
from easyeda_assist.storage import digest, now, read_json, write_new
import test_kicad_apply as apply_fixtures
from test_workflow_build import advice


class KiCadFeedbackTests(unittest.TestCase):
    _approval = apply_fixtures.KiCadApplyTests._approval

    def setUp(self):
        apply_fixtures.KiCadApplyTests.setUp(self)
        self.task = write_new(self.root / "shared-task.json", advice())
        self.shared = apply_fixtures.KiCadApplyTests._decision_project(self)
        project = read_json(self.shared)
        project["tasks"] = [
            {"id": "T1", "status": "ready", "depends_on": [],
             "decision_ids": ["use-reviewed-board-change"],
             "task_path": str(self.task), "task_id": "t1", "task_sha256": digest(self.task)},
            {"id": "T2", "status": "blocked", "depends_on": ["T1"]}]
        project["verifications"] = [{"id": "V1", "method": "test", "result": "planned", "task_ids": ["T2"]}]
        self.shared.write_text(json.dumps(project), encoding="utf8")
        baseline = {"kicad_version": "10.0.8", "violations": [], "unconnected_items": [], "schematic_parity": []}
        (self.candidate_root / "before-drc.json").write_text(json.dumps(baseline), encoding="utf8")
        manifest = read_json(self.manifest)
        for item in manifest["artifacts"]:
            if item["file"] == "before-drc.json":
                item["sha256"] = digest(self.candidate_root / "before-drc.json")
        self.manifest.write_text(json.dumps(manifest), encoding="utf8")

    def _plan(self):
        return new_plan(self.manifest, self.project, decision_project=self.shared,
                        task_path=self.task, recommendation_ids=["r1"], decision_ids=["use-reviewed-board-change"])

    def _execute(self, plan=None):
        plan = plan or self._plan()
        with patch("easyeda_assist.kicad_apply._editor_processes", return_value=[]):
            result = execute_plan(plan, self._approval(plan))
        self.assertEqual(result["status"], "applied_and_verified")
        return plan, result

    def _capture(self, *, target=None, violations=(), erc=(), parity=(), unconnected=(), **extra):
        target = target or self.target
        folder = self.root / ("capture-" + str(len(list(self.root.glob("capture-*")))))
        folder.mkdir()
        drc = {"kicad_version": "10.0.8", "violations": list(violations),
               "unconnected_items": list(unconnected), "schematic_parity": list(parity)}
        write_new(folder / "drc.json", drc)
        write_new(folder / "erc.json", {"kicad_version": "10.0.8", "sheets": [{"violations": list(erc)}]})
        (folder / "netlist.xml").write_text("<export><components/><nets/></export>", encoding="utf8")
        snapshot = {"schema_version": 1, "backend": "kicad", "capture_state": "disk_files",
                    "capture_method": "kicad-cli-and-pcbnew-temporary-copy", "captured_at_utc": now(),
                    "kicad_version": "10.0.8",
                    "inputs": {"project_directory": str(target), "project_directory_files": [
                        {"path": p.name, "sha256": digest(p)} for p in sorted(target.glob("*.kicad_*"))],
                        **{role: {"file": "Fixture" + suffix, "sha256": digest(target / ("Fixture" + suffix))}
                           for role, suffix in (("project", ".kicad_pro"), ("board", ".kicad_pcb"), ("schematic", ".kicad_sch"))}},
                    "board": {"drc": {"total_violations": len(violations), "unconnected_items": len(unconnected),
                                      "schematic_parity_issues": len(parity)}},
                    "schematic": {"erc": {"total_violations": len(erc)}},
                    "artifacts": [{"file": p.name, "sha256": digest(p)} for p in sorted(folder.iterdir())],
                    **extra}
        return write_new(folder / "snapshot.json", snapshot)

    def test_unexecuted_feedback_preserves_choices_and_propagates_explicit_dependents(self):
        plan = self._plan()
        originals = {p: p.read_bytes() for p in (plan, self.shared, self.task, self.board)}
        value = read_json(apply_feedback(plan))
        self.assertEqual(value["kind"], "drawing-feedback")
        self.assertEqual(value["backend"], "kicad")
        self.assertEqual(value["execution_status"], "not_executed")
        self.assertEqual(value["origin_evidence_state"], "archived")
        self.assertEqual(value["original_validation_items"], [{"recommendation_id": "r1", "validation": ["fixture"]}])
        self.assertEqual({x["object"] for x in value["review_targets"]},
                         {"decisions/use-reviewed-board-change", "tasks/T1", "tasks/T2", "verifications/V1"})
        self.assertTrue(value["needs_review"])
        self.assertFalse(value["engineering_verified"])
        self.assertFalse((plan.parent / "claim.json").exists())
        self.assertFalse((plan.parent / "approval.json").exists())
        self.assertEqual({p: p.read_bytes() for p in originals}, originals)

    def test_executed_feedback_keeps_post_apply_capture_pending_and_is_discoverable(self):
        plan, result = self._execute()
        path = apply_feedback(plan)
        value = read_json(path)
        self.assertTrue(value["needs_review"])
        self.assertEqual(value["execution"]["path"], result["result_path"])
        self.assertIn("capture_post_apply_evidence", {i["action"] for i in value["next_actions"]})
        self.assertIn(str(path), trace_execution(plan)["feedback_paths"])

    def test_post_apply_capture_binds_exact_inputs_and_keeps_drc_erc_and_parity_open(self):
        plan, _ = self._execute()
        snapshot = self._capture(violations=[{"severity": "warning", "type": "clearance"}],
                                 erc=[{"severity": "warning"}], parity=[{"type": "net_conflict"}])
        feedback = read_json(apply_feedback(plan, snapshot))
        self.assertTrue(feedback["comparison"]["current_inputs_match_execution"])
        self.assertEqual(feedback["comparison"]["counts"]["warnings"], 1)
        self.assertEqual(feedback["comparison"]["counts"]["erc"], 1)
        self.assertEqual(feedback["comparison"]["drc_delta"]["violations"]["added"], 1)
        self.assertFalse(feedback["comparison"]["no_added_drc_findings"])
        self.assertTrue(feedback["needs_review"])
        self.assertFalse(feedback["engineering_verified"])
        self.assertTrue(all(t["review_required"] for t in feedback["review_targets"]))

    def test_clean_bound_capture_can_close_cad_followup_but_never_engineering_acceptance(self):
        plan, _ = self._execute()
        feedback = read_json(apply_feedback(plan, self._capture()))
        self.assertFalse(feedback["needs_review"])
        self.assertFalse(feedback["engineering_verified"])
        self.assertIn("engineering_validation", {i["action"] for i in feedback["next_actions"]})
        self.assertEqual(read_json(self.task)["recommendations"][0]["decision"], "pending")
        self.assertEqual(read_json(self.shared)["verifications"][0]["result"], "planned")

    def test_identical_files_in_another_project_directory_are_not_execution_evidence(self):
        plan, _ = self._execute()
        other = self.root / "other"
        shutil.copytree(self.target, other)
        with self.assertRaisesRegex(ValueError, "目标目录"):
            apply_feedback(plan, self._capture(target=other))

    def test_snapshot_must_follow_execution_and_cannot_be_handoff_history(self):
        plan, _ = self._execute()
        with self.assertRaisesRegex(ValueError, "早于"):
            apply_feedback(plan, self._capture(captured_at_utc="2000-01-01T00:00:00+00:00"))
        for field in ("imported_handoff", "archived_handoff"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "交接历史"):
                apply_feedback(plan, self._capture(**{field: {"fixture": True}}))

    def test_later_target_edit_cannot_be_attached_as_successful_execution_capture(self):
        plan, _ = self._execute()
        self.board.write_bytes(b"later revision")
        with self.assertRaisesRegex(ValueError, "偏离执行版本"):
            apply_feedback(plan, self._capture())
        value = read_json(apply_feedback(plan))
        self.assertTrue(value["needs_review"])
        self.assertIn("review_current_target", {i["action"] for i in value["next_actions"]})

    def test_archived_sources_preserve_original_validation_after_original_files_disappear(self):
        plan, _ = self._execute()
        self.task.unlink()
        self.shared.unlink()
        value = read_json(apply_feedback(plan))
        self.assertEqual(value["origin_evidence_state"], "archived")
        self.assertEqual(value["review_targets_basis"], "archived_project")
        self.assertTrue(value["original_validation_items"])
        self.assertEqual(len(value["review_targets"]), 4)
        self.assertIn("revisit_origin", {i["action"] for i in value["next_actions"]})

    def test_changed_recommendation_uses_frozen_validation_and_reopens_current_dependencies(self):
        plan, _ = self._execute()
        task = read_json(self.task)
        task["recommendations"][0]["validation"] = ["new validation must not replace old one"]
        self.task.write_text(json.dumps(task), encoding="utf8")
        value = read_json(apply_feedback(plan))
        self.assertEqual(value["original_validation_items"][0]["validation"], ["fixture"])
        self.assertTrue(value["needs_review"])
        self.assertTrue(all(t["review_required"] for t in value["review_targets"]))

    def test_tampered_frozen_task_or_cli_artifact_is_rejected(self):
        plan, _ = self._execute()
        archive = plan.parent / "decision-evidence/task.json"
        raw = archive.read_bytes()
        archive.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "SHA256"):
            apply_feedback(plan)
        archive.write_bytes(raw)
        snapshot = self._capture()
        (snapshot.parent / "drc.json").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "SHA256"):
            apply_feedback(plan, snapshot)

    def test_legacy_plan_missing_archive_is_explicit_and_survives_missing_sources(self):
        plan = self._plan()
        old = read_json(plan)
        del old["decision_evidence"]
        plan.write_text(json.dumps(old), encoding="utf8")
        self._execute(plan)
        value = read_json(apply_feedback(plan))
        self.assertEqual(value["origin_evidence_state"], "validated_current_source")
        self.task.unlink()
        value = read_json(apply_feedback(plan))
        self.assertEqual(value["origin_evidence_state"], "unavailable")
        self.assertEqual(value["original_validation_items"], [])
        self.assertTrue(value["needs_review"])

    def test_cli_feedback_is_offline_and_preserves_all_inputs_and_approval(self):
        plan, result = self._execute()
        capture = self._capture()
        approval = Path(result["approval_path"])
        paths = (plan, self.shared, self.task, self.board, capture, approval)
        original = {p: p.read_bytes() for p in paths}
        output = io.StringIO()
        with patch("easyeda_assist.cli.discover", side_effect=AssertionError("offline")), redirect_stdout(output):
            self.assertEqual(main(["kicad-apply-feedback", str(plan), "--snapshot", str(capture)]), 0)
        path = Path(json.loads(output.getvalue())["feedback_path"])
        self.assertTrue(path.is_file())
        self.assertEqual({p: p.read_bytes() for p in paths}, original)

    def test_failed_apply_retains_lock_and_feedback_requires_scene_inspection(self):
        plan = self._plan()
        approval = self._approval(plan)
        with patch("easyeda_assist.kicad_apply._editor_processes", return_value=[]), \
             patch("easyeda_assist.kicad_apply.os.replace", side_effect=OSError("fixture unknown replacement")):
            result = execute_plan(plan, approval)
        lock = self.target / ".easyeda-assist-apply.lock"
        self.assertEqual(result["status"], "replace_outcome_unknown")
        old_lock = lock.read_bytes()
        feedback = read_json(apply_feedback(plan))
        self.assertEqual(feedback["execution_status"], "replace_outcome_unknown")
        self.assertTrue(feedback["needs_review"])
        self.assertEqual(lock.read_bytes(), old_lock)
        self.assertIn("inspect_scene_and_request", {x["action"] for x in feedback["next_actions"]})
        with self.assertRaisesRegex(ValueError, "未知执行先核对现场"):
            apply_feedback(plan, self._capture())

    def test_later_project_dependencies_are_reviewed_against_the_current_graph(self):
        plan, _ = self._execute()
        project = read_json(self.shared)
        project["tasks"].append({"id": "T3", "status": "blocked", "depends_on": ["T2"]})
        self.shared.write_text(json.dumps(project), encoding="utf8")
        feedback = read_json(apply_feedback(plan))
        self.assertEqual(feedback["review_targets_basis"], "current_project")
        self.assertIn("tasks/T3", {x["object"] for x in feedback["review_targets"]})
        self.assertTrue(feedback["needs_review"])

    def test_capture_summary_and_inventory_cannot_disagree_with_artifacts(self):
        plan, _ = self._execute()
        snapshot = self._capture(violations=[{"type": "short", "severity": "error"}])
        value = read_json(snapshot)
        value["board"]["drc"]["total_violations"] = 0
        snapshot.write_text(json.dumps(value), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "汇总与 CLI 报告原件不符"):
            apply_feedback(plan, snapshot)
        snapshot = self._capture()
        value = read_json(snapshot)
        value["inputs"]["board"]["sha256"] = "0" * 64
        snapshot.write_text(json.dumps(value), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "board.*inventory"):
            apply_feedback(plan, snapshot)

    def test_changed_tool_version_keeps_baseline_comparison_unestablished(self):
        plan, _ = self._execute()
        snapshot = self._capture(kicad_version="11.0.0")
        report_path = snapshot.parent / "drc.json"
        value = read_json(report_path)
        value["kicad_version"] = "11.0.0"
        report_path.write_text(json.dumps(value), encoding="utf8")
        value = read_json(snapshot)
        for artifact in value["artifacts"]:
            if artifact["file"] == "drc.json":
                artifact["sha256"] = digest(report_path)
        snapshot.write_text(json.dumps(value), encoding="utf8")
        feedback = read_json(apply_feedback(plan, snapshot))
        self.assertIsNone(feedback["comparison"]["drc_delta"])
        self.assertTrue(feedback["needs_review"])
        self.assertIn("review_baseline_comparison", {x["action"] for x in feedback["next_actions"]})


if __name__ == "__main__":
    unittest.main()
