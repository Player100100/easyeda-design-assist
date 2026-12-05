from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from easyeda_assist.kicad_apply import (approve_plan, execute_plan, new_plan, review_plan,
                                        trace_execution)
from easyeda_assist.kicad_plan_origin import bind_origin
from easyeda_assist.project import new_project
from easyeda_assist.storage import read_json, write_new
from easyeda_assist.cli import main


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical_sha(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


class KiCadApplyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.data = self.root / "data"
        self.target = self.root / "target"
        self.target.mkdir()
        self.project = self.target / "Fixture.kicad_pro"
        self.schematic = self.target / "Fixture.kicad_sch"
        self.board = self.target / "Fixture.kicad_pcb"
        self.project.write_bytes(b"project settings")
        self.schematic.write_bytes(b"schematic stays fixed")
        self.board.write_bytes(b"original board")
        self.candidate_root = self.root / "candidate"
        self.candidate_project = self.candidate_root / "candidate_project"
        self.candidate_project.mkdir(parents=True)
        for name in (self.project.name, self.schematic.name, self.board.name):
            (self.candidate_project / name).write_bytes((self.target / name).read_bytes())
        self.candidate_board = self.candidate_project / self.board.name
        self.candidate_board.write_bytes(b"reviewed board change")
        self.inventory = [{"path": path.name, "sha256": _sha(path)}
                          for path in sorted(self.target.iterdir(), key=lambda item: item.name.casefold())]
        self.source = {"project": str(self.project), "project_inventory": self.inventory,
                       "project_sha256": _sha(self.project), "schematic_sha256": _sha(self.schematic),
                       "board_sha256": _sha(self.board)}
        source_plan = {"schema_version": 1, "kind": "kicad-board-edit-plan", "target": self.source}
        (self.candidate_root / "plan.json").write_text(json.dumps(source_plan), encoding="utf-8")
        (self.candidate_root / "before-drc.json").write_text('{"violations":[]}', encoding="utf-8")
        (self.candidate_root / "after-drc.json").write_text('{"violations":[]}', encoding="utf-8")
        report = {"schema_version": 1, "kind": "kicad-board-edit-candidate", "backend": "kicad",
                  "status": "candidate_board_edit_no_new_findings", "created_at": "test",
                  "plan_sha256": _canonical_sha(source_plan), "source_target": self.source,
                  "candidate_board": str(self.candidate_board), "candidate_board_sha256": _sha(self.candidate_board),
                  "writes_original": False, "writes_editor": False,
                  "artifacts": [{"file": path.relative_to(self.candidate_root).as_posix(), "sha256": _sha(path)}
                                for path in sorted(self.candidate_root.rglob("*")) if path.is_file()]}
        self.manifest = self.candidate_root / "manifest.json"
        self.manifest.write_text(json.dumps(report), encoding="utf-8")
        self.environment = patch.dict("os.environ", {"EASYEDA_ASSIST_DATA_DIR": str(self.data)})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def _plan(self):
        return new_plan(self.manifest, self.project)

    def _decision_project(self):
        path = new_project("Shared design", "One decision record is shared by CAD backends")
        value = read_json(path)
        value["decisions"] = [{"id": "use-reviewed-board-change", "status": "selected",
                               "rationale": "A project-level decision consumed by a KiCad apply plan"}]
        revised = Path(path).parent / "shared-project.json"
        write_new(revised, value)
        return revised

    def _approval(self, plan):
        report = review_plan(plan)
        return approve_plan(plan, shown_plan_sha256=report["plan_sha256"],
                            user_message="只在隔离验收副本应用已展示的 PCB 文件差异", reference="fixture-test")

    def test_review_apply_backup_readback_and_one_shot_claim(self):
        plan = self._plan()
        review = review_plan(plan)
        self.assertEqual(review["changes"][0]["path"], self.board.name)
        self.assertTrue(review["approval_required"])
        approval = self._approval(plan)
        with patch("easyeda_assist.kicad_apply._editor_processes", return_value=[]):
            result = execute_plan(plan, approval)
        self.assertEqual(result["status"], "applied_and_verified")
        self.assertEqual(_sha(self.board), review["changes"][0]["after_sha256"])
        self.assertEqual(Path(result["backup_path"]).read_bytes(), b"original board")
        self.assertTrue(Path(result["result_path"]).is_file())
        self.assertFalse((self.target / ".easyeda-assist-apply.lock").exists())
        with self.assertRaisesRegex(ValueError, "已被领取"):
            execute_plan(plan, approval)

        trace = trace_execution(plan)
        self.assertEqual(trace["execution_status"], "applied_and_verified")
        self.assertTrue(trace["claimed"])
        self.assertFalse(trace["engineering_verified"])
        self.assertTrue(trace["result_path"])

    def test_trace_before_execution_exposes_shared_decision_context_without_claim(self):
        decision_project = self._decision_project()
        plan = new_plan(self.manifest, self.project, decision_project=decision_project,
                        decision_ids=["use-reviewed-board-change"])
        trace = trace_execution(plan)
        self.assertEqual(trace["execution_status"], "not_executed")
        self.assertFalse(trace["claimed"])
        self.assertEqual(trace["decision_context"]["project_id"], read_json(decision_project)["id"])

    def test_trace_rejects_tampered_execution_result(self):
        plan = self._plan()
        approval = self._approval(plan)
        with patch("easyeda_assist.kicad_apply._editor_processes", return_value=[]):
            result = execute_plan(plan, approval)
        result_path = Path(result["result_path"])
        payload = read_json(result_path)
        payload["plan_sha256"] = "0" * 64
        result_path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "执行结果与计划"):
            trace_execution(plan)

    def test_trace_preserves_completed_history_when_decision_and_target_later_change(self):
        decision_project = self._decision_project()
        plan = new_plan(self.manifest, self.project, decision_project=decision_project,
                        decision_ids=["use-reviewed-board-change"])
        with patch("easyeda_assist.kicad_apply._editor_processes", return_value=[]):
            result = execute_plan(plan, self._approval(plan))
        self.board.write_bytes(b"later design revision")
        decision_project.unlink()
        trace = trace_execution(plan)
        self.assertEqual(trace["execution_status"], "applied_and_verified")
        self.assertEqual(trace["current_target_state"], "changed")
        self.assertTrue(trace["needs_review"])
        self.assertEqual(trace["result_path"], result["result_path"])
        self.assertEqual({item["scope"] for item in trace["findings"]}, {"target", "decision_context"})

    def test_trace_receipt_detects_changed_status_with_same_plan_hash(self):
        plan = self._plan()
        with patch("easyeda_assist.kicad_apply._editor_processes", return_value=[]):
            result = execute_plan(plan, self._approval(plan))
        path = Path(result["result_path"])
        value = read_json(path)
        value["status"] = "failed_after_replace"
        path.write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "receipt SHA256"):
            trace_execution(plan)

    def test_candidate_apply_inherits_bound_native_plan_decision_context(self):
        source_plan = self.candidate_root / "plan.json"
        decision_project = self._decision_project()
        bound = bind_origin(source_plan, decision_project, decision_ids=["use-reviewed-board-change"])
        bound_value = read_json(bound)
        # The fixture manifest is rebuilt as if the candidate worker archived
        # this bound plan; no approval or execution claim is carried over.
        manifest = read_json(self.manifest)
        manifest["plan_sha256"] = _canonical_sha(bound_value)
        source_plan.write_bytes(Path(bound).read_bytes())
        for item in manifest["artifacts"]:
            if item["file"] == "plan.json":
                item["sha256"] = _sha(source_plan)
        self.manifest.write_text(json.dumps(manifest), encoding="utf-8")
        applied_plan = self._plan()
        self.assertEqual(read_json(applied_plan)["decision_context"], bound_value["decision_context"])
        modified = read_json(applied_plan)
        modified["decision_context"] = None
        applied_plan.write_text(json.dumps(modified), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "不得丢失或替换"):
            review_plan(applied_plan)
        other_project = new_project("Different decisions", "Independent project")
        with self.assertRaisesRegex(ValueError, "另一份共享决策来源"):
            new_plan(self.manifest, self.project, decision_project=other_project)

    def test_target_drift_library_drift_and_added_candidate_file_are_refused(self):
        plan = self._plan()
        self.schematic.write_bytes(b"edited after plan")
        with self.assertRaisesRegex(ValueError, "inventory 已变化"):
            review_plan(plan)

        self.schematic.write_bytes(b"schematic stays fixed")
        (self.target / "Local.pretty").mkdir()
        (self.target / "Local.pretty/Part.kicad_mod").write_bytes(b"footprint")
        with self.assertRaisesRegex(ValueError, "inventory 已变化"):
            review_plan(plan)

        (self.target / "Local.pretty/Part.kicad_mod").unlink()
        (self.target / "Local.pretty").rmdir()
        reviewed = Path(plan).parent / "candidate/project" / self.board.name
        original = reviewed.read_bytes()
        reviewed.write_bytes(b"changed after review")
        with self.assertRaisesRegex(ValueError, "SHA256"):
            review_plan(plan)
        reviewed.write_bytes(original)

    def test_editor_open_blocks_before_claim_or_write(self):
        plan = self._plan()
        approval = self._approval(plan)
        with patch("easyeda_assist.kicad_apply._editor_processes", return_value=["kicad"]):
            with self.assertRaisesRegex(ValueError, "关闭目标"):
                execute_plan(plan, approval)
        self.assertEqual(self.board.read_bytes(), b"original board")
        self.assertFalse((Path(plan).parent / "claim.json").exists())
        self.assertFalse((self.target / ".easyeda-assist-apply.lock").exists())

    def test_replace_failure_keeps_backup_lock_and_claim_for_manual_recovery(self):
        plan = self._plan()
        approval = self._approval(plan)
        with patch("easyeda_assist.kicad_apply._editor_processes", return_value=[]), \
             patch("easyeda_assist.kicad_apply.os.replace", side_effect=OSError("simulated replace failure")):
            result = execute_plan(plan, approval)
        self.assertEqual(result["status"], "replace_outcome_unknown")
        self.assertEqual(Path(result["backup_path"]).read_bytes(), b"original board")
        self.assertTrue((self.target / ".easyeda-assist-apply.lock").exists())
        self.assertTrue((Path(plan).parent / "claim.json").exists())
        with self.assertRaisesRegex(ValueError, "已被领取"):
            execute_plan(plan, approval)

    def test_unapproved_or_wrong_hash_plan_cannot_be_approved(self):
        plan = self._plan()
        report = review_plan(plan)
        with self.assertRaisesRegex(ValueError, "不同"):
            approve_plan(plan, shown_plan_sha256="0" * 64, user_message="ok", reference="x")
        with self.assertRaisesRegex(ValueError, "认可原话"):
            approve_plan(plan, shown_plan_sha256=report["plan_sha256"], user_message=" ", reference="x")


    def test_shared_project_decision_is_bound_and_stale_decision_blocks_review(self):
        decision_project = self._decision_project()
        plan = new_plan(self.manifest, self.project, decision_project=decision_project,
                        decision_ids=["use-reviewed-board-change"])
        review = review_plan(plan)
        self.assertEqual(review["decision_context"]["project_id"], read_json(decision_project)["id"])
        record = read_json(decision_project)
        record["decisions"][0]["rationale"] = "Changed decision"
        decision_project.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "共享项目决策上下文已变化"):
            review_plan(plan)

    def test_archived_plan_survives_source_candidate_and_original_plan_removal(self):
        plan = self._plan()
        shutil.rmtree(self.candidate_root)
        self.assertTrue(review_plan(plan)["valid"])
        with patch("easyeda_assist.kicad_apply._editor_processes", return_value=[]):
            result = execute_plan(plan, self._approval(plan))
        self.assertEqual(result["status"], "applied_and_verified")

    def test_different_project_settings_cannot_be_silently_applied_with_board(self):
        settings = self.candidate_project / self.project.name
        settings.write_bytes(b"different design rules")
        manifest = read_json(self.manifest)
        for record in manifest["artifacts"]:
            if record["file"] == "candidate_project/" + self.project.name:
                record["sha256"] = _sha(settings)
        self.manifest.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "只允许主文档变化"):
            self._plan()
        self.assertFalse(self.data.exists())

    def test_post_replace_external_edit_is_reported_without_automatic_rollback(self):
        import os
        replace = os.replace
        plan = self._plan()
        approval = self._approval(plan)

        def replace_then_external_edit(source, target):
            replace(source, target)
            self.schematic.write_bytes(b"external edit during application")

        with patch("easyeda_assist.kicad_apply._editor_processes", return_value=[]), \
             patch("easyeda_assist.kicad_apply.os.replace", side_effect=replace_then_external_edit):
            result = execute_plan(plan, approval)
        self.assertEqual(result["status"], "failed_after_replace")
        self.assertEqual(self.board.read_bytes(), b"reviewed board change")
        self.assertEqual(self.schematic.read_bytes(), b"external edit during application")
        self.assertTrue(Path(result["result_path"]).is_file())
        self.assertTrue((self.target / ".easyeda-assist-apply.lock").exists())

    def test_legacy_router_external_plan_is_hash_checked_and_archived(self):
        source = self.candidate_root / "plan.json"
        plan = read_json(source)
        plan["kind"] = "kicad-autoroute-candidate-plan"
        original = self.root / "original-router-plan.json"
        original.write_text(json.dumps(plan), encoding="utf-8")
        source.unlink()
        report = read_json(self.manifest)
        report.update(kind="kicad-autoroute-candidate", status="candidate_routed_no_new_errors",
                      plan_path=str(original), plan_sha256=_canonical_sha(plan))
        del report["source_target"]
        report["artifacts"] = [item for item in report["artifacts"] if item["file"] != "plan.json"]
        self.manifest.write_text(json.dumps(report), encoding="utf-8")
        apply_plan = self._plan()
        original.unlink()
        self.assertTrue(review_plan(apply_plan)["valid"])

    def test_cli_uses_fixed_apply_entry_points_and_never_easyeda_discovery(self):
        output = io.StringIO()
        with patch("easyeda_assist.cli.discover", side_effect=AssertionError("unexpected EasyEDA discovery")), \
             redirect_stdout(output):
            self.assertEqual(main(["new-kicad-apply-plan", str(self.manifest), "--project", str(self.project)]), 0)
        path = json.loads(output.getvalue())["plan_path"]
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["review-kicad-apply-plan", path]), 0)
        self.assertTrue(json.loads(output.getvalue())["valid"])
        reviewed = review_plan(path)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["approve-kicad-apply-plan", path,
                                   "--shown-plan-sha256", reviewed["plan_sha256"],
                                   "--user-message", "Fixture-only approval for this test",
                                   "--reference", "test harness"]), 0)
        approval = json.loads(output.getvalue())["approval_path"]
        output = io.StringIO()
        with patch("easyeda_assist.kicad_apply._editor_processes", return_value=[]), redirect_stdout(output):
            self.assertEqual(main(["execute-kicad-apply-plan", path, "--approval", approval]), 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "applied_and_verified")
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["kicad-apply-trace", path]), 0)
        self.assertEqual(json.loads(output.getvalue())["execution_status"], "applied_and_verified")

    @unittest.skipUnless(__import__("os").name == "nt", "Windows window identity")
    def test_target_window_unknown_window_and_unrelated_window_identity(self):
        from types import SimpleNamespace
        from easyeda_assist.kicad_apply import _editor_processes
        cases = [("Arduino_Nano — KiCad 10.0", False), ("Fixture — PCB Editor", True), ("", True)]
        for title, blocked in cases:
            payload = json.dumps({"name": "kicad", "title": title})
            with self.subTest(title=title), patch("easyeda_assist.kicad_apply.subprocess.run",
                                                 return_value=SimpleNamespace(stdout=payload)):
                self.assertEqual(bool(_editor_processes(self.project)), blocked)

    def test_kicad_lock_file_blocks_without_claim_or_write(self):
        plan = self._plan()
        approval = self._approval(plan)
        (self.target / "~Fixture.kicad_pcb.lck").write_bytes(b"editor lock")
        with patch("easyeda_assist.kicad_apply._editor_processes", return_value=[]):
            with self.assertRaisesRegex(ValueError, "锁文件"):
                execute_plan(plan, approval)
        self.assertFalse((Path(plan).parent / "claim.json").exists())
        self.assertEqual(self.board.read_bytes(), b"original board")


if __name__ == "__main__":
    unittest.main()
