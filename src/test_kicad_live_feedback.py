from __future__ import annotations

from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from easyeda_assist.cli import main
from easyeda_assist.kicad_feedback import apply_live_pcb_feedback
from easyeda_assist.kicad_live import compare_live_drc
from easyeda_assist.kicad_pcb_execution import approve_plan, execute_plan, new_plan, trace_execution
from easyeda_assist.kicad_plan_origin import bind_origin
from easyeda_assist.project import new_project, validate_project
from easyeda_assist.storage import digest, now, read_json
from test_kicad_pcb_execution import FakeClient, KiCadPcbExecutionTests


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class KiCadLiveFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.fixture = KiCadPcbExecutionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root, self.data = self.fixture.root, self.fixture.data
        self.plan_path = self.fixture._move_plan()
        self.shared = new_project("Live PCB feedback fixture", "A shared project source for a mock IPC batch")
        shared = read_json(self.shared)
        shared["decisions"] = [{"id": "D1", "status": "open",
                                "rationale": "Synthetic fixture reference; not a user design decision."}]
        validate_project(shared)
        self.shared.write_text(json.dumps(shared), encoding="utf8")
        self.plan_path = bind_origin(self.plan_path, self.shared, decision_ids=["D1"])
        reviewed = __import__("easyeda_assist.kicad_pcb_execution", fromlist=["review_plan"]).review_plan(self.plan_path)
        approval = approve_plan(self.plan_path, shown_plan_sha256=reviewed["plan_sha256"],
                                user_message="synthetic unit-test approval only", reference="mock IPC test")
        with patch("easyeda_assist.kicad_pcb_execution._connect", return_value=FakeClient(
                self.fixture.board, self.fixture.project_dir)):
            self.execution = execute_plan(self.plan_path, approval, document_type=7)
        self.assertEqual(self.execution["status"], "operations_verified")
        self.snapshot = self._post_snapshot()

    def _post_snapshot(self):
        value = read_json(self.fixture.snapshot_path)
        value["captured_at_utc"] = now()
        value["live_document"]["board_source"] = self.fixture.board.get_as_string()
        value["live_document"]["board_source_sha256"] = hashlib.sha256(
            value["live_document"]["board_source"].encode("utf-8")).hexdigest()
        path = self.data / "post-live-snapshot.json"
        path.write_text(json.dumps(value), encoding="utf8")
        return path

    def _drc_summary(self, snapshot_path, report, name):
        snapshot = read_json(snapshot_path)
        folder = self.data / ("drc-" + name)
        folder.mkdir()
        report_path = folder / "drc.json"
        report_path.write_text(json.dumps(report), encoding="utf8")
        inventory = snapshot["inputs"]["project_inventory"]
        summary = {"schema_version": 1, "kind": "kicad-live-board-drc",
                   "capture_state": "derived_from_live_ipc_board_source",
                   "snapshot_sha256": _sha(snapshot_path),
                   "board_source_sha256": snapshot["live_document"]["board_source_sha256"],
                   "identity": snapshot["identity"], "kicad_version": snapshot["kicad_version"],
                   "source_inputs": {"project_sha256": snapshot["inputs"]["project"]["disk_sha256"],
                                     "schematic_file": None, "schematic_sha256": None,
                                     "project_inventory": inventory},
                   "artifacts": [{"file": "drc.json", "sha256": _sha(report_path)}]}
        path = folder / "summary.json"
        path.write_text(json.dumps(summary), encoding="utf8")
        return path

    def _difference(self, *, added=True):
        before = self._drc_summary(self.fixture.snapshot_path, {
            "kicad_version": "10.0.8", "violations": [], "unconnected_items": [], "schematic_parity": []}, "before")
        after = self._drc_summary(self.snapshot, {
            "kicad_version": "10.0.8",
            "violations": ([{"severity": "error", "type": "clearance", "description": "new"}] if added else []),
            "unconnected_items": [], "schematic_parity": []}, "after")
        return compare_live_drc(before, after)

    def test_live_trace_archives_plan_approval_and_keeps_save_state_unknown(self):
        trace = trace_execution(self.plan_path, self.snapshot)
        self.assertEqual(trace["execution_status"], "operations_verified")
        self.assertEqual(trace["live_editor_state"], "matches_execution")
        self.assertFalse(trace["document_saved"])
        self.assertEqual(trace["save_state"], "unknown")
        self.assertTrue(trace["origin_archive_available"])
        self.assertEqual(trace["result"]["approval_sha256"], digest(Path(trace["execution_directory"]) / "approval.json"))

    def test_live_feedback_recomputes_bound_drc_reports_and_preserves_unknown_save(self):
        diff = self._difference(added=True)
        feedback = read_json(apply_live_pcb_feedback(
            self.plan_path, self.snapshot, diff["difference_path"]))
        self.assertEqual(feedback["execution_provider"], "kicad-pcb-ipc")
        self.assertEqual(feedback["execution_status"], "operations_verified")
        self.assertTrue(feedback["needs_review"])
        self.assertEqual(feedback["save_state"], "unknown")
        self.assertEqual(feedback["live_drc_difference"]["drc_changes"]["added"][0]["finding"]["type"], "clearance")
        self.assertFalse(feedback["engineering_verified"])
        self.assertIn("resolve_document_persistence", {item["action"] for item in feedback["next_actions"]})
        self.assertIn("review_live_drc_delta", {item["action"] for item in feedback["next_actions"]})
        self.assertIn(str(Path(feedback["plan_path"])), trace_execution(self.plan_path)["plan_path"])

    def test_live_feedback_accepts_clean_drc_delta_only_as_pending_save_review(self):
        diff = self._difference(added=False)
        feedback = read_json(apply_live_pcb_feedback(self.plan_path, self.snapshot, diff["difference_path"]))
        self.assertTrue(feedback["needs_review"])
        self.assertFalse(feedback["engineering_verified"])
        self.assertEqual(feedback["review_targets"][0]["object"], "decisions/" + read_json(self.shared)["decisions"][0]["id"])

    def test_live_feedback_rejects_difference_for_unrelated_live_source(self):
        diff = self._difference(added=False)
        value = read_json(Path(diff["difference_path"]))
        value["after_summary"]["board_source_sha256"] = "0" * 64
        path = self.data / "tampered-difference.json"
        path.write_text(json.dumps(value), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "摘要与对应 IPC 快照不符"):
            apply_live_pcb_feedback(self.plan_path, self.snapshot, path)

    def test_post_capture_before_execution_cannot_be_passed_off_as_post_state(self):
        value = read_json(self.snapshot)
        value["captured_at_utc"] = "2000-01-01T00:00:00+00:00"
        self.snapshot.write_text(json.dumps(value), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "早于执行结果"):
            trace_execution(self.plan_path, self.snapshot)

    def test_cli_live_feedback_calls_provider_function(self):
        output = io.StringIO()
        expected = self.root / "feedback-cli.json"
        with patch("easyeda_assist.cli.kicad_pcb_feedback", return_value=expected) as feedback, \
             redirect_stdout(output):
            self.assertEqual(main(["kicad-pcb-feedback", "plan.json", "--snapshot", "snapshot.json",
                                   "--drc-difference", "difference.json"]), 0)
        feedback.assert_called_once_with(Path("plan.json"), Path("snapshot.json"), Path("difference.json"))
        self.assertEqual(json.loads(output.getvalue()), {"feedback_path": str(expected)})


if __name__ == "__main__":
    unittest.main()
