from __future__ import annotations

import hashlib
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from easyeda_assist.kicad_pcb_execution import (approve_plan, execute_plan, new_plan,
                                               review_plan, _readback)


class FakeFootprint:
    def __init__(self, kiid="footprint-id", reference="D1", x=1_000_000, y=2_000_000):
        self.id = SimpleNamespace(value=kiid)
        self.reference_field = SimpleNamespace(text=SimpleNamespace(value=reference))
        self.value_field = SimpleNamespace(text=SimpleNamespace(value="LED"))
        self.datasheet_field = SimpleNamespace(text=SimpleNamespace(value="https://example.test/old"))
        self.description_field = SimpleNamespace(text=SimpleNamespace(value="LED description"))
        self.position = SimpleNamespace(x=x, y=y)
        self.orientation = SimpleNamespace(degrees=0.0)
        self.layer = "F.Cu"
        self.definition = SimpleNamespace(id=SimpleNamespace(library="LED_THT", name="LED_D3.0mm"), pads=[])
        self.locked = False


class Track:
    def __init__(self):
        self.id = SimpleNamespace(value="track-id")
        self.net = SimpleNamespace(name="+3V3")
        self.layer = "F.Cu"
        self.start = SimpleNamespace(x=10_000_000, y=20_000_000)
        self.end = SimpleNamespace(x=11_000_000, y=20_000_000)
        self.width = 250_000
        self.locked = False


class FakeBoard:
    def __init__(self):
        self.footprint = FakeFootprint()
        self.footprint_removed = False
        self.tracks = []
        self._commit_id = 0
        self._open_commit = None

    def get_as_string(self):
        fp = self.footprint
        tracks = ";".join(f"{item.id.value}:{item.net.name}:{item.start.x}:{item.end.x}" for item in self.tracks)
        return (f"board:D1:{fp.position.x}:{fp.position.y}:{fp.orientation.degrees}:"
                f"{fp.value_field.text.value}:{fp.datasheet_field.text.value}:{fp.description_field.text.value}:"
                f"removed={self.footprint_removed}:{tracks}")

    def get_footprints(self):
        return [] if self.footprint_removed else [self.footprint]

    def get_items_by_id(self, identifier):
        if identifier.value == self.footprint.id.value and not self.footprint_removed:
            return [self.footprint]
        if not self.footprint_removed:
            pads = [pad for pad in self.footprint.definition.pads if pad.id.value == identifier.value]
            if pads:
                return pads
        return [item for item in self.tracks if identifier.value == item.id.value]

    def remove_items_by_id(self, identifier):
        if identifier.value == self.footprint.id.value:
            self.footprint_removed = True
        self.tracks = [item for item in self.tracks if item.id.value != identifier.value]

    def get_layer_name(self, layer):
        return layer

    def begin_commit(self):
        self._commit_id += 1
        self._open_commit = self._commit_id
        return self._commit_id

    def update_items(self, item):
        return [item]

    def push_commit(self, commit, message):
        if commit != self._open_commit:
            raise AssertionError("wrong commit")
        self._open_commit = None

    def drop_commit(self, commit):
        if commit != self._open_commit:
            raise AssertionError("wrong commit")
        self._open_commit = None


class FakeClient:
    def __init__(self, board, project_path):
        self.board = board
        self.project_path = str(project_path)

    def get_version(self):
        return "10.0.8"

    def get_open_documents(self, _kind):
        return [SimpleNamespace(board_filename="Fixture.kicad_pcb",
                                project=SimpleNamespace(name="Fixture", path=self.project_path))]

    def get_board(self):
        return self.board


class KiCadPcbExecutionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project_dir = self.root / "project"
        self.project_dir.mkdir()
        self.project = self.project_dir / "Fixture.kicad_pro"
        self.board_file = self.project_dir / "Fixture.kicad_pcb"
        self.project.write_text("project", encoding="utf-8")
        self.board_file.write_text("saved board", encoding="utf-8")
        self.data = self.root / "data"
        self.env = patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(self.data)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.board = FakeBoard()
        self.initial_source = self.board.get_as_string()
        self.snapshot_path = self.data / "fixtures" / "live-snapshot.json"
        self.snapshot_path.parent.mkdir(parents=True)
        snapshot = {
            "schema_version": 1, "backend": "kicad", "capture_state": "live_ipc",
            "kicad_version": "10.0.8", "artifacts": [],
            "identity": {"board_filename": "Fixture.kicad_pcb", "project_name": "Fixture",
                         "project_path": str(self.project_dir), "project_file": str(self.project),
                         "board_file": str(self.board_file)},
            "live_document": {"board_source": self.initial_source,
                              "board_source_sha256": __import__("hashlib").sha256(
                                  self.initial_source.encode("utf-8")).hexdigest()},
            "inputs": {
                "project": {"file": self.project.name,
                            "disk_sha256": hashlib.sha256(self.project.read_bytes()).hexdigest()},
                "project_inventory": [
                    {"path": self.board_file.name, "sha256": hashlib.sha256(self.board_file.read_bytes()).hexdigest()},
                    {"path": self.project.name, "sha256": hashlib.sha256(self.project.read_bytes()).hexdigest()},
                ],
                "board": {"file": self.board_file.name,
                          "disk_sha256": hashlib.sha256(self.board_file.read_bytes()).hexdigest(),
                          "contains_unsaved_edits": None},
            },
            "board": {
                "counts": {"footprints": 1, "tracks": 0, "vias": 0, "zones": 0, "nets": 1},
                "footprints": [{"kiid": "footprint-id", "reference": "D1", "value": "LED",
                                "library_id": "LED_THT:LED_D3.0mm",
                                "datasheet": "https://example.test/old", "description": "LED description",
                                "position_nm": {"x_nm": 1_000_000, "y_nm": 2_000_000},
                                "orientation_deg": 0.0, "layer": "F.Cu", "locked": False, "pads": []}],
                "tracks": [], "vias": [], "nets": ["+3V3"], "net_classes": [], "stackup": [],
                "selection": [],
            },
        }
        self.snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")

    def _move_plan(self):
        path = new_plan(self.snapshot_path, "move D1 0.25mm then restore")
        plan = json.loads(path.read_text(encoding="utf-8"))
        original = {"x_nm": 1_000_000, "y_nm": 2_000_000}
        shifted = {"x_nm": 1_250_000, "y_nm": 2_000_000}
        plan["operations"] = [
            {"id": "move", "operation": "move_footprint", "rationale": "temporary test",
             "parameters": {"kiid": "footprint-id", "reference": "D1", "before": original, "after": shifted}},
            {"id": "restore", "operation": "move_footprint", "rationale": "restore test baseline",
             "parameters": {"kiid": "footprint-id", "reference": "D1", "before": shifted, "after": original}},
            {"id": "property", "operation": "set_footprint_property", "rationale": "update board datasheet metadata",
             "parameters": {"kiid": "footprint-id", "reference": "D1", "field": "datasheet",
                            "before": "https://example.test/old", "after": "https://example.test/new"}},
            {"id": "value", "operation": "set_footprint_property", "rationale": "correct the PCB display value",
             "parameters": {"kiid": "footprint-id", "reference": "D1", "field": "value",
                            "before": "LED", "after": "Green LED"}},
        ]
        path.write_text(json.dumps(plan), encoding="utf-8")
        return path

    def test_live_plan_restores_position_and_commits_both_property_updates(self):
        plan_path = self._move_plan()
        review = review_plan(plan_path)
        approval = approve_plan(plan_path, shown_plan_sha256=review["plan_sha256"],
                               user_message="unit-test approval", reference="unit-test")
        result = execute_plan(plan_path, approval, client=FakeClient(self.board, self.project_dir),
                              document_type=7)
        self.assertEqual(result["status"], "operations_verified")
        self.assertEqual([step["status"] for step in result["steps"]],
                         ["verified", "verified", "verified", "verified"])
        self.assertEqual(self.board.footprint.datasheet_field.text.value, "https://example.test/new")
        self.assertEqual(self.board.footprint.value_field.text.value, "Green LED")
        self.assertNotEqual(self.board.get_as_string(), self.initial_source)
        self.assertEqual(self.board.footprint.position.x, 1_000_000)
        self.assertEqual(self.board.footprint.position.y, 2_000_000)
        self.assertFalse(result["document_saved"])
        claim_path = Path(review["plan_path"]).parent / "claim.json"
        claim = json.loads(claim_path.read_text(encoding="utf-8"))
        self.assertEqual(claim["plan_sha256"], review["plan_sha256"])
        with self.assertRaisesRegex(ValueError, "PCB 源已变化"):
            execute_plan(plan_path, approval, client=FakeClient(self.board, self.project_dir), document_type=7)

    def _remove_footprint_plan(self):
        snapshot = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
        footprint = snapshot["board"]["footprints"][0]
        plan_path = new_plan(self.snapshot_path, "remove one exact unlocked footprint")
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["operations"] = [{"id": "remove-footprint", "operation": "remove_footprint",
                               "rationale": "remove the explicitly selected test component",
                               "parameters": {key: deepcopy(value) for key, value in footprint.items()
                                              if key != "locked"}}]
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        return plan_path

    def test_live_execution_rechecks_shared_decision_between_steps(self):
        from easyeda_assist.kicad_plan_origin import bind_origin
        from easyeda_assist.project import new_project

        decision_project = new_project("Fixture decisions", "Shared source for the live PCB execution")
        plan = bind_origin(self._move_plan(), decision_project)
        review = review_plan(plan)
        approval = approve_plan(plan, shown_plan_sha256=review["plan_sha256"],
                                user_message="mock-only approval", reference="unit-test harness")
        push_commit = self.board.push_commit

        def commit_then_decision_changes(commit, message):
            push_commit(commit, message)
            record = json.loads(decision_project.read_text(encoding="utf-8"))
            record["goal"] = "Changed while IPC operation was in progress"
            decision_project.write_text(json.dumps(record), encoding="utf-8")

        with patch.object(self.board, "push_commit", side_effect=commit_then_decision_changes):
            result = execute_plan(plan, approval, client=FakeClient(self.board, self.project_dir), document_type=7)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(result["completed_steps"]), 1)
        self.assertIn("共享项目决策上下文已变化", result["failure"])
        self.assertEqual(self.board.footprint.position.x, 1_250_000)
        self.assertEqual(result["decision_context"]["project_id"], review["decision_context"]["project_id"])

    def test_revocation_blocks_only_the_revoked_plan_hash(self):
        plan_path = self._move_plan()
        reviewed = review_plan(plan_path)
        revocation = {"schema_version": 1, "kind": "kicad-pcb-approval-revocation",
                      "plan_sha256": reviewed["plan_sha256"], "reason": "test revocation"}
        (plan_path.parent / "revocation.json").write_text(json.dumps(revocation), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "已撤销"):
            approve_plan(plan_path, shown_plan_sha256=reviewed["plan_sha256"],
                         user_message="approval", reference="test")
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["request"] += "; revision"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        revised = review_plan(plan_path)
        approval = approve_plan(plan_path, shown_plan_sha256=revised["plan_sha256"],
                               user_message="approval for revised plan", reference="test")
        self.assertTrue(approval.is_file())

    def test_plan_rejects_locked_target_before_approval(self):
        snapshot = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
        snapshot["board"]["footprints"][0]["locked"] = True
        self.snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        plan_path = self._move_plan()
        with self.assertRaisesRegex(ValueError, "已锁定"):
            review_plan(plan_path)

    def test_plan_rejects_new_track_using_net_outside_snapshot(self):
        path = new_plan(self.snapshot_path, "add track")
        plan = json.loads(path.read_text(encoding="utf-8"))
        plan["operations"] = [{"id": "track", "operation": "add_track", "rationale": "test",
                               "parameters": {"net": "GHOST", "layer": "F.Cu",
                                              "start": {"x_nm": 1, "y_nm": 2},
                                              "end": {"x_nm": 3, "y_nm": 4}, "width_nm": 200_000}}]
        path.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "网络不在基线"):
            review_plan(path)

    def test_approved_plan_removes_only_the_exact_unlocked_track_and_reads_back_absence(self):
        track = Track()
        self.board.tracks = [track]
        snapshot = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
        snapshot["live_document"]["board_source"] = self.board.get_as_string()
        snapshot["live_document"]["board_source_sha256"] = hashlib.sha256(
            self.board.get_as_string().encode("utf-8")).hexdigest()
        snapshot["board"]["counts"]["tracks"] = 1
        snapshot["board"]["nets"] = ["+3V3"]
        snapshot["board"]["tracks"] = [{
            "kiid": "track-id", "kind": "Track", "net": "+3V3", "layer": "F.Cu",
            "width_nm": 250_000, "locked": False,
            "start_nm": {"x_nm": 10_000_000, "y_nm": 20_000_000},
            "end_nm": {"x_nm": 11_000_000, "y_nm": 20_000_000},
        }]
        self.snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        plan_path = new_plan(self.snapshot_path, "remove one exact track after approval")
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["operations"] = [{
            "id": "remove-track", "operation": "remove_track", "rationale": "rework one named net segment",
            "parameters": {"kiid": "track-id", "net": "+3V3", "layer": "F.Cu",
                           "start": {"x_nm": 10_000_000, "y_nm": 20_000_000},
                           "end": {"x_nm": 11_000_000, "y_nm": 20_000_000}, "width_nm": 250_000},
        }]
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        review = review_plan(plan_path)
        approval = approve_plan(plan_path, shown_plan_sha256=review["plan_sha256"],
                                user_message="unit-test exact removal approval", reference="unit-test")
        result = execute_plan(plan_path, approval, client=FakeClient(self.board, self.project_dir), document_type=7)
        self.assertEqual(result["status"], "operations_verified")
        self.assertEqual(result["steps"][0]["observed"], {"kiid": "track-id", "removed": True})
        self.assertEqual(self.board.tracks, [])
        self.assertNotEqual(result["before_source_sha256"], result["after_source_sha256"])

    def test_approved_plan_removes_exact_footprint_identity_and_reads_back_absence(self):
        plan_path = self._remove_footprint_plan()
        review = review_plan(plan_path)
        approval = approve_plan(plan_path, shown_plan_sha256=review["plan_sha256"],
                                user_message="unit-test exact footprint removal approval", reference="unit-test")
        result = execute_plan(plan_path, approval, client=FakeClient(self.board, self.project_dir), document_type=7)
        self.assertEqual(result["status"], "operations_verified")
        self.assertEqual(result["steps"][0]["observed"],
                         {"kiid": "footprint-id", "reference": "D1", "removed": True})
        self.assertTrue(self.board.footprint_removed)
        self.assertEqual(self.board.get_footprints(), [])
        self.assertNotEqual(result["before_source_sha256"], result["after_source_sha256"])

    def test_footprint_removal_rejects_conflicting_sequential_operations_during_review(self):
        move_plan = self._move_plan()
        edits = [operation for operation in json.loads(move_plan.read_text(encoding="utf-8"))["operations"]
                 if operation["id"] != "restore"]  # Only operations valid as the first step.
        edits.append({"id": "rotate", "operation": "rotate_footprint", "rationale": "fixture",
                      "parameters": {"kiid": "footprint-id", "reference": "D1", "before": 0.0, "after": 90.0}})
        plan_path = self._remove_footprint_plan()
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        removal = plan["operations"][0]
        duplicate = deepcopy(removal)
        duplicate["id"] = "duplicate-removal"
        for operation in edits + [duplicate]:
            for operations in ([operation, removal], [removal, operation]):
                with self.subTest(operations=[item["id"] for item in operations]):
                    plan["operations"] = operations
                    plan_path.write_text(json.dumps(plan), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "旧基线删除|本批次删除"):
                        review_plan(plan_path)

    def test_footprint_geometry_changes_require_refill_after_the_last_change(self):
        snapshot = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
        snapshot["board"]["counts"]["zones"] = 1
        self.snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        for kind in ("remove_footprint", "move_footprint", "rotate_footprint"):
            path = self._remove_footprint_plan() if kind == "remove_footprint" else self._move_plan()
            plan = json.loads(path.read_text(encoding="utf-8"))
            if kind == "rotate_footprint":
                plan["operations"] = [{"id": "rotate", "operation": kind, "rationale": "fixture",
                                       "parameters": {"kiid": "footprint-id", "reference": "D1",
                                                      "before": 0.0, "after": 90.0}}]
            with self.subTest(operation=kind):
                path.write_text(json.dumps(plan), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "refill_zones"):
                    review_plan(path)
                refill = {"id": "refill", "operation": "refill_zones", "rationale": "refresh copper",
                          "parameters": {"scope": "all-zones"}}
                plan["operations"].insert(0, refill)
                path.write_text(json.dumps(plan), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "refill_zones"):
                    review_plan(path)
                plan["operations"] = plan["operations"][1:] + [refill]
                path.write_text(json.dumps(plan), encoding="utf-8")
                self.assertTrue(review_plan(path)["valid"])

    def test_footprint_removal_stops_on_live_library_or_pad_net_drift(self):
        footprint = self.board.footprint
        pad = SimpleNamespace(id=SimpleNamespace(value="pad-id"), number="1",
                              net=SimpleNamespace(name="+3V3"), position=SimpleNamespace(x=1, y=2))
        footprint.definition.pads = [pad]
        snapshot = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
        snapshot["board"]["footprints"][0]["pads"] = [
            {"kiid": "pad-id", "number": "1", "net": "+3V3", "position_nm": {"x_nm": 1, "y_nm": 2}}]
        self.snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        for drift in (lambda: setattr(pad.net, "name", "GND"),
                      lambda: setattr(footprint.definition.id, "name", "LED_D5.0mm")):
            path = self._remove_footprint_plan()
            reviewed = review_plan(path)
            approval = approve_plan(path, shown_plan_sha256=reviewed["plan_sha256"],
                                    user_message="fixture approval", reference="unit-test")
            begin_commit = self.board.begin_commit

            def drift_at_commit():
                commit = begin_commit()
                drift()
                return commit

            with patch.object(self.board, "begin_commit", side_effect=drift_at_commit):
                result = execute_plan(path, approval, client=FakeClient(self.board, self.project_dir), document_type=7)
            self.assertEqual(result["status"], "partial")
            self.assertIn("完整身份/焊盘映射", result["failure"])
            self.assertFalse(self.board.footprint_removed)
            self.assertTrue((path.parent / "claim.json").is_file())
            pad.net.name = "+3V3"
            footprint.definition.id.name = "LED_D3.0mm"

    def test_failed_footprint_removal_is_detected_and_claim_blocks_replay(self):
        path = self._remove_footprint_plan()
        reviewed = review_plan(path)
        approval = approve_plan(path, shown_plan_sha256=reviewed["plan_sha256"],
                                user_message="fixture approval", reference="unit-test")
        with patch.object(self.board, "remove_items_by_id") as remove:
            result = execute_plan(path, approval, client=FakeClient(self.board, self.project_dir), document_type=7)
            self.assertEqual(result["status"], "partial")
            self.assertIn("写后仍回读", result["failure"])
            self.assertEqual(result["completed_steps"][0]["status"], "committed-awaiting-readback")
            replay = execute_plan(path, approval, client=FakeClient(self.board, self.project_dir), document_type=7)
            self.assertEqual(replay["status"], "claimed")
            self.assertEqual(remove.call_count, 1)

    def test_footprint_removal_readback_checks_orphan_pads_and_full_reference_inventory(self):
        path = self._remove_footprint_plan()
        operation = json.loads(path.read_text(encoding="utf-8"))["operations"][0]
        operation["parameters"]["pads"] = [{"kiid": "orphan-pad"}]
        board = SimpleNamespace(get_items_by_id=lambda identifier: [object()] if identifier.value == "orphan-pad" else [],
                                get_footprints=lambda: [])
        with self.assertRaisesRegex(ValueError, "焊盘.*仍存在"):
            _readback(board, operation, [])
        operation["parameters"]["pads"] = []
        board.get_footprints = lambda: [FakeFootprint(kiid="another-id", reference="D1")]
        with self.assertRaisesRegex(ValueError, "完整封装清单"):
            _readback(board, operation, [])

    def test_remove_footprint_plan_rejects_locked_or_stale_pad_net_identity(self):
        original = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
        for mutation, message in ((lambda value: value.update(locked=True), "已锁定"),
                                  (lambda value: value["pads"].append({"kiid": "pad", "number": "1",
                                                                       "net": "+3V3", "position_nm":
                                                                       {"x_nm": 1, "y_nm": 2}}), "基线不一致")):
            snapshot = json.loads(json.dumps(original))
            mutation(snapshot["board"]["footprints"][0])
            self.snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
            plan_path = new_plan(self.snapshot_path, "reject unsafe footprint removal")
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            plan["operations"] = [{"id": "remove-footprint", "operation": "remove_footprint",
                                   "rationale": "fixture", "parameters": {
                                       key: snapshot["board"]["footprints"][0][key] for key in
                                       ("kiid", "reference", "value", "library_id", "position_nm", "orientation_deg",
                                        "layer", "datasheet", "description", "pads")}}]
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            if message == "基线不一致":
                # Plan pads must match the bound snapshot pad/net inventory.
                value = json.loads(plan_path.read_text(encoding="utf-8"))
                value["operations"][0]["parameters"]["pads"] = []
                plan_path.write_text(json.dumps(value), encoding="utf-8")
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                review_plan(plan_path)
        self.snapshot_path.write_text(json.dumps(original), encoding="utf-8")

    def test_track_deletion_with_zones_requires_explicit_all_zone_refill(self):
        track = Track()
        snapshot = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
        snapshot["live_document"]["board_source"] = self.board.get_as_string()
        snapshot["board"]["counts"]["tracks"] = 1
        snapshot["board"]["counts"]["zones"] = 1
        snapshot["board"]["nets"] = ["+3V3"]
        snapshot["board"]["tracks"] = [{
            "kiid": "track-id", "kind": "Track", "net": "+3V3", "layer": "F.Cu",
            "width_nm": 250_000, "locked": False,
            "start_nm": {"x_nm": 10_000_000, "y_nm": 20_000_000},
            "end_nm": {"x_nm": 11_000_000, "y_nm": 20_000_000},
        }]
        self.snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        path = new_plan(self.snapshot_path, "remove track on zoned board")
        plan = json.loads(path.read_text(encoding="utf-8"))
        plan["operations"] = [{
            "id": "remove-track", "operation": "remove_track", "rationale": "fixture",
            "parameters": {"kiid": "track-id", "net": "+3V3", "layer": "F.Cu",
                           "start": {"x_nm": 10_000_000, "y_nm": 20_000_000},
                           "end": {"x_nm": 11_000_000, "y_nm": 20_000_000}, "width_nm": 250_000},
        }]
        path.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "refill_zones"):
            review_plan(path)

    def test_geometry_change_with_existing_zones_requires_all_zone_refill(self):
        snapshot = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
        snapshot["board"]["counts"]["zones"] = 1
        snapshot["board"]["stackup"] = [{"layer": "F.Cu", "enabled": True}]
        self.snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        path = new_plan(self.snapshot_path, "add a line but remember existing copper")
        plan = json.loads(path.read_text(encoding="utf-8"))
        plan["operations"] = [{"id": "line", "operation": "add_track", "rationale": "test",
                               "parameters": {"net": "+3V3", "layer": "F.Cu",
                                              "start": {"x_nm": 1, "y_nm": 2},
                                              "end": {"x_nm": 3, "y_nm": 4}, "width_nm": 200_000}}]
        path.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "必须明确计划一次 refill_zones"):
            review_plan(path)

    def test_invalid_copper_outline_self_intersection_is_rejected(self):
        snapshot = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
        snapshot["board"]["stackup"] = [{"layer": "F.Cu", "enabled": True}]
        self.snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        path = new_plan(self.snapshot_path, "reject a bow-tie zone")
        plan = json.loads(path.read_text(encoding="utf-8"))
        plan["operations"] = [{"id": "zone", "operation": "add_zone", "rationale": "test polygon check",
                               "parameters": {"name": "test", "net": "+3V3", "layers": ["F.Cu"],
                                              "outline": [{"x_nm": 0, "y_nm": 0},
                                                          {"x_nm": 1000, "y_nm": 1000},
                                                          {"x_nm": 0, "y_nm": 1000},
                                                          {"x_nm": 1000, "y_nm": 0}],
                                              "clearance_nm": 100, "min_thickness_nm": 100}}
        ]
        path.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "自交"):
            review_plan(path)

    def test_plan_requires_live_snapshot_to_match_current_board_source(self):
        path = self._move_plan()
        snapshot = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
        snapshot["live_document"]["board_source"] += "changed"
        import hashlib
        snapshot["live_document"]["board_source_sha256"] = hashlib.sha256(
            snapshot["live_document"]["board_source"].encode("utf-8")).hexdigest()
        self.snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "live snapshot 已变化"):
            review_plan(path)

    def test_added_track_and_via_readbacks_compare_all_declared_properties(self):
        track = SimpleNamespace(
            id=SimpleNamespace(value="track-id"), net=SimpleNamespace(name="+3V3"), layer=2,
            start=SimpleNamespace(x=10, y=20), end=SimpleNamespace(x=30, y=40), width=200,
        )
        board = SimpleNamespace(get_items_by_id=lambda _kiid: [track], get_layer_name=lambda _layer: "F.Cu")
        operation = {"operation": "add_track", "parameters": {
            "net": "+3V3", "layer": "F.Cu", "start": {"x_nm": 10, "y_nm": 20},
            "end": {"x_nm": 30, "y_nm": 40}, "width_nm": 200,
        }}
        result = _readback(board, operation, [SimpleNamespace(id=SimpleNamespace(value="track-id"))])
        self.assertEqual(result["net"], "+3V3")
        self.assertEqual(result["width_nm"], 200)
        operation["parameters"]["width_nm"] = 201
        with self.assertRaisesRegex(ValueError, "回读不符"):
            _readback(board, operation, [SimpleNamespace(id=SimpleNamespace(value="track-id"))])


if __name__ == "__main__":
    unittest.main()
