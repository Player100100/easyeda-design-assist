from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

from easyeda_assist.cli import main
from easyeda_assist.contracts import validate_task
from easyeda_assist.kicad_capture import make_snapshot_source
from easyeda_assist.kicad_live import audit_live_board, capture_live_board, compare_live_drc
from easyeda_assist.kicad_pcb_execution import approve_plan, new_plan, review_plan
from easyeda_assist.kicad_pcb_execution import execute_plan as execute_live_plan, trace_execution as trace_live_plan
from easyeda_assist.kicad_feedback import apply_live_pcb_feedback
from easyeda_assist.storage import read_json
from easyeda_assist.tasks import create_task


def vector(x, y):
    return SimpleNamespace(x=x, y=y)


def field(value):
    return SimpleNamespace(text=SimpleNamespace(value=value))


class FakeClient:
    def __init__(self, board, documents):
        self.board = board
        self.documents = documents

    def get_version(self):
        return "10.0.8"

    def get_open_documents(self, _kind):
        return self.documents

    def get_board(self):
        return self.board


def fixture_client(project_dir: Path, *, modified_reader=False, documents=None):
    pad = SimpleNamespace(id=SimpleNamespace(value="pad-id"), number="1",
                          net=SimpleNamespace(name="+3V3"), position=vector(1_000_000, 2_000_000))
    footprint = SimpleNamespace(
        id=SimpleNamespace(value="footprint-id"), reference_field=field("D1"), value_field=field("LED"),
        datasheet_field=field("https://example.test/ds"), description_field=field("LED part"),
        position=vector(1_000_000, 2_000_000), orientation=SimpleNamespace(degrees=0.0),
        layer=0, locked=False, definition=SimpleNamespace(
            id=SimpleNamespace(library="LED_THT", name="LED_D3.0mm"), pads=[pad]),
    )
    track = SimpleNamespace(
        id=SimpleNamespace(value="track-id"), net=SimpleNamespace(name="+3V3"), layer=2,
        width=200_000, locked=False, start=vector(0, 0), end=vector(1_000_000, 0),
    )
    zone = SimpleNamespace(id=SimpleNamespace(value="zone-id"), name="GND-zone",
                           net=SimpleNamespace(name="GND"), layers=[34], clearance=200_000,
                           min_thickness=200_000, filled_polygons={34: [object()]}, locked=False)
    net_class = SimpleNamespace(name="Default", clearance=200_000, track_width=250_000,
                                via_diameter=800_000, via_drill=400_000)
    stack_layer = SimpleNamespace(layer=34, enabled=True, thickness=35_000, material_name="copper")
    board = SimpleNamespace(
        name="Fixture.kicad_pcb", get_as_string=lambda: "(kicad_pcb (version 20260206))",
        get_footprints=lambda: [footprint], get_tracks=lambda: [track], get_vias=lambda: [],
        get_zones=lambda: [zone], get_selection=lambda: [footprint],
        get_nets=lambda: [SimpleNamespace(name="+3V3"), SimpleNamespace(name="GND")],
        get_layer_name=lambda layer: {0: "F.Cu", 2: "B.Cu", 34: "F.SilkS"}[layer],
        get_project=lambda: SimpleNamespace(get_net_classes=lambda: [net_class]),
        get_stackup=lambda: SimpleNamespace(layers=[stack_layer]),
    )
    if modified_reader:
        board.is_document_modified = lambda: False
    doc = SimpleNamespace(
        board_filename="Fixture.kicad_pcb",
        project=SimpleNamespace(name="Fixture", path=str(project_dir)),
    )
    return FakeClient(board, list(documents) if documents is not None else [doc])


class KiCadLiveCaptureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project_dir = self.root / "fixture"
        self.project_dir.mkdir()
        self.project = self.project_dir / "Fixture.kicad_pro"
        self.board = self.project_dir / "Fixture.kicad_pcb"
        self.project.write_text("project", encoding="utf-8")
        self.board.write_text("saved disk board", encoding="utf-8")
        self.data = self.root / "external-data"
        self.env = patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(self.data)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_live_snapshot_reads_objects_and_distinguishes_unsaved_state_unknown(self):
        client = fixture_client(self.project_dir)
        result = capture_live_board(client=client, document_type=7, project_path=self.project,
                                    board_path=self.board)
        snapshot = json.loads(Path(result["snapshot_path"]).read_text(encoding="utf-8"))
        self.assertEqual(result["capture_state"], "live_ipc")
        self.assertIsNone(result["contains_unsaved_edits"])
        self.assertEqual(snapshot["live_document"]["board_source"], "(kicad_pcb (version 20260206))")
        self.assertEqual(snapshot["board"]["counts"]["footprints"], 1)
        self.assertEqual(snapshot["board"]["footprints"][0]["pads"][0]["net"], "+3V3")
        self.assertEqual(snapshot["board"]["footprints"][0]["library_id"], "LED_THT:LED_D3.0mm")
        self.assertEqual(snapshot["board"]["selection"][0], {"kiid": "footprint-id", "kind": "SimpleNamespace"})
        self.assertEqual(snapshot["inputs"]["board"]["unsaved_state"], "unknown")

    def test_live_snapshot_has_capture_time_and_trace_keeps_save_unknown(self):
        capture = capture_live_board(client=fixture_client(self.project_dir), document_type=7,
                                     project_path=self.project, board_path=self.board)
        snapshot = json.loads(Path(capture["snapshot_path"]).read_text(encoding="utf-8"))
        self.assertTrue(snapshot["captured_at_utc"])
        plan = new_plan(capture["snapshot_path"], "inspect only fixture trace")
        value = trace_live_plan(plan, capture["snapshot_path"])
        self.assertEqual(value["execution_status"], "not_executed")
        self.assertEqual(value["save_state"], "unknown")
        self.assertEqual(value["live_editor_state"], "matches_baseline")

    def test_live_pcb_feedback_without_execution_remains_pending(self):
        capture = capture_live_board(client=fixture_client(self.project_dir), document_type=7,
                                     project_path=self.project, board_path=self.board)
        plan = new_plan(capture["snapshot_path"], "inspect fixture before execution")
        path = apply_live_pcb_feedback(plan, capture["snapshot_path"])
        feedback = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(feedback["execution_status"], "not_executed")
        self.assertTrue(feedback["needs_review"])
        self.assertFalse(feedback["engineering_verified"])
        self.assertIn("capture_live_drc_difference", {item["action"] for item in feedback["next_actions"]})

    def test_live_snapshot_can_be_bound_and_revalidated_as_a_task_source(self):
        client = fixture_client(self.project_dir, modified_reader=True)
        capture = capture_live_board(client=client, document_type=7, project_path=self.project,
                                     board_path=self.board)
        source = make_snapshot_source(capture["snapshot_path"])
        task_path = create_task("pcb", "inspect current board", [], sources=[source])
        validate_task(read_json(task_path))
        self.assertEqual(source["capture_state"], "live_ipc")
        self.assertIs(False, read_json(Path(capture["snapshot_path"]))["inputs"]["board"]["contains_unsaved_edits"])

        snapshot_path = Path(capture["snapshot_path"])
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        snapshot["live_document"]["board_source"] += " modified"
        snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        task = read_json(task_path)
        task["sources"][0]["snapshot_sha256"] = hashlib.sha256(snapshot_path.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, "原始 PCB 文档源哈希不符"):
            validate_task(task)

    def test_multiple_open_pcb_documents_require_identity_selection(self):
        client = fixture_client(self.project_dir)
        client.documents.append(SimpleNamespace(
            board_filename="Fixture.kicad_pcb",
            project=SimpleNamespace(name="Fixture", path=str(self.project_dir)),
        ))
        with self.assertRaisesRegex(ValueError, "多个 PCB"):
            capture_live_board(client=client, document_type=7, board_path=self.board)

    def test_live_snapshot_refuses_wrong_project_identity(self):
        client = fixture_client(self.project_dir)
        other = self.project_dir / "Other.kicad_pro"
        other.write_text("other", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "身份不匹配"):
            capture_live_board(client=client, document_type=7, project_path=other)

    def test_live_drc_runs_on_bound_ipc_source_and_preserves_disk_design(self):
        client = fixture_client(self.project_dir, modified_reader=True)
        capture = capture_live_board(client=client, document_type=7, project_path=self.project,
                                     board_path=self.board)
        cli = self.root / "kicad-cli.exe"
        cli.write_text("cli", encoding="utf-8")
        before = hashlib.sha256(self.board.read_bytes()).hexdigest()

        def run(command, **kwargs):
            copied_board = Path(command[-1]).read_text(encoding="utf-8")
            self.assertEqual(copied_board, "(kicad_pcb (version 20260206))")
            report = Path(command[command.index("--output") + 1])
            report.write_text(json.dumps({
                "kicad_version": "10.0.8",
                "violations": [{"type": "clearance", "severity": "error"}],
                "unconnected_items": [],
                "schematic_parity": [{"type": "net_conflict"}],
            }), encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(self.data)}), \
             patch("easyeda_assist.kicad_live._project_files", return_value=[self.board, self.project]), \
             patch("easyeda_assist.kicad_live.subprocess.run", side_effect=run):
            result = audit_live_board(capture["snapshot_path"], cli, client=client, document_type=7)
        self.assertEqual(result["violations"], 1)
        self.assertEqual(result["by_severity"], {"error": 1})
        self.assertEqual(hashlib.sha256(self.board.read_bytes()).hexdigest(), before)
        summary = json.loads(Path(result["summary_path"]).read_text(encoding="utf-8"))
        self.assertEqual(summary["capture_state"], "derived_from_live_ipc_board_source")

    def test_live_drc_refuses_a_different_cli_version_after_preserving_report(self):
        client = fixture_client(self.project_dir, modified_reader=True)
        capture = capture_live_board(client=client, document_type=7, project_path=self.project,
                                     board_path=self.board)
        cli = self.root / "kicad-cli.exe"
        cli.write_text("cli", encoding="utf-8")

        def run(command, **kwargs):
            report = Path(command[command.index("--output") + 1])
            report.write_text(json.dumps({"kicad_version": "11.0.0", "violations": [],
                                          "unconnected_items": [], "schematic_parity": []}), encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(self.data)}), \
             patch("easyeda_assist.kicad_live._project_files", return_value=[self.board, self.project]), \
             patch("easyeda_assist.kicad_live.subprocess.run", side_effect=run):
            with self.assertRaisesRegex(ValueError, "版本.*不一致"):
                audit_live_board(capture["snapshot_path"], cli, client=client, document_type=7)
        reports = list((self.data / "kicad-live-audits").glob("*/drc.json"))
        self.assertEqual(len(reports), 1)

    def test_live_drc_difference_compares_same_disk_baseline(self):
        client = fixture_client(self.project_dir, modified_reader=True)
        snapshots = [capture_live_board(client=client, document_type=7, project_path=self.project,
                                        board_path=self.board) for _ in range(2)]
        cli = self.root / "kicad-cli.exe"
        cli.write_text("cli", encoding="utf-8")
        count = {"value": 0}

        def run(command, **kwargs):
            count["value"] += 1
            report = Path(command[command.index("--output") + 1])
            violations = [] if count["value"] == 1 else [
                {"type": "clearance", "severity": "error", "description": "new"}
            ]
            report.write_text(json.dumps({"kicad_version": "10.0.8", "violations": violations,
                                          "unconnected_items": [], "schematic_parity": []}), encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(self.data)}), \
             patch("easyeda_assist.kicad_live._project_files", return_value=[self.board, self.project]), \
             patch("easyeda_assist.kicad_live.subprocess.run", side_effect=run):
            before = audit_live_board(snapshots[0]["snapshot_path"], cli, client=client, document_type=7)
            after = audit_live_board(snapshots[1]["snapshot_path"], cli, client=client, document_type=7)
            diff = compare_live_drc(before["summary_path"], after["summary_path"])
        self.assertEqual(diff["drc_added"], 1)
        self.assertEqual(diff["drc_removed"], 0)
        comparison = json.loads(Path(diff["difference_path"]).read_text(encoding="utf-8"))
        self.assertTrue(comparison["same_disk_schematic_and_project_baseline"])

    def test_live_pcb_plan_binds_snapshot_and_requires_exact_approval_hash(self):
        capture = capture_live_board(client=fixture_client(self.project_dir, modified_reader=True),
                                     document_type=7, project_path=self.project, board_path=self.board)
        plan_path = new_plan(capture["snapshot_path"], "move D1 and restore it in an isolated test")
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        item = json.loads(Path(capture["snapshot_path"]).read_text(encoding="utf-8"))["board"]["footprints"][0]
        after = {"x_nm": item["position_nm"]["x_nm"] + 250_000,
                 "y_nm": item["position_nm"]["y_nm"]}
        plan["operations"] = [
            {"id": "move", "operation": "move_footprint", "rationale": "isolated API roundtrip",
             "parameters": {"kiid": item["kiid"], "reference": item["reference"],
                            "before": item["position_nm"], "after": after}},
            {"id": "restore", "operation": "move_footprint", "rationale": "restore isolated board",
             "parameters": {"kiid": item["kiid"], "reference": item["reference"],
                            "before": after, "after": item["position_nm"]}},
            {"id": "refill", "operation": "refill_zones", "rationale": "refresh copper after moving pads",
             "parameters": {"scope": "all-zones"}},
        ]
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        reviewed = review_plan(plan_path)
        with self.assertRaisesRegex(ValueError, "已展示版本不同"):
            approve_plan(plan_path, shown_plan_sha256="0" * 64,
                         user_message="approved", reference="pilot")
        approval_path = approve_plan(plan_path, shown_plan_sha256=reviewed["plan_sha256"],
                                     user_message="本会话授权的开源样板隔离编辑往返试验",
                                     reference="external goal / EasyPicoPCB")
        approval = json.loads(approval_path.read_text(encoding="utf-8"))
        self.assertEqual(approval["plan_sha256"], reviewed["plan_sha256"])
        self.assertEqual([item["operation"] for item in reviewed["operations"]],
                         ["move_footprint", "move_footprint", "refill_zones"])

    def test_cli_uses_live_provider_without_easyeda_bridge(self):
        output = io.StringIO()
        result = {"snapshot_path": str(self.root / "snapshot.json"), "capture_state": "live_ipc"}
        with patch("easyeda_assist.cli.capture_kicad_live_board", return_value=result) as capture, \
             patch("easyeda_assist.cli.discover", side_effect=AssertionError("must not use EasyEDA")), \
             redirect_stdout(output):
            self.assertEqual(main(["kicad-live-capture", "--socket", "ipc://fixture",
                                   "--project", str(self.project)]), 0)
        capture.assert_called_once_with(socket_path="ipc://fixture", project_path=self.project, board_path=None)
        self.assertEqual(json.loads(output.getvalue()), result)


if __name__ == "__main__":
    unittest.main()
