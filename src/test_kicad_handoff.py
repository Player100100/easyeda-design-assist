from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from easyeda_assist.cli import main
from easyeda_assist.contracts import validate_task
from easyeda_assist.kicad_capture import make_snapshot_source
from easyeda_assist.kicad_live import audit_live_board, capture_live_board
from easyeda_assist.kicad_pcb_execution import new_plan
from easyeda_assist.storage import digest, read_json
from easyeda_assist.tasks import create_task, handoff, import_handoff
from test_kicad_live import fixture_client


class KiCadHandoffImportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.data = self.root / "data"
        environment = patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(self.data)})
        environment.start()
        self.addCleanup(environment.stop)
        self.project_dir = self.root / "sender-project"
        self.project_dir.mkdir()
        self.project = self.project_dir / "Fixture.kicad_pro"
        self.board = self.project_dir / "Fixture.kicad_pcb"
        self.project.write_bytes(b"project")
        self.board.write_bytes(b"saved board")

    def _disk_source(self):
        folder = self.root / "disk-snapshot"
        folder.mkdir()
        artifacts = []
        for name in ("netlist.xml", "erc.json", "drc.json"):
            path = folder / name
            path.write_bytes(b"{}")
            artifacts.append({"file": name, "sha256": digest(path)})
        snapshot = folder / "snapshot.json"
        snapshot.write_text(json.dumps({"schema_version": 1, "backend": "kicad", "capture_state": "disk_files",
                                        "inputs": {"project": {"file": self.project.name}},
                                        "artifacts": artifacts}), encoding="utf-8")
        return make_snapshot_source(snapshot)

    def _live_source(self):
        (self.project_dir / "parts.pretty").mkdir()
        (self.project_dir / "parts.pretty" / "local.kicad_mod").write_bytes(b"local footprint")
        captured = capture_live_board(client=fixture_client(self.project_dir), document_type=7,
                                      project_path=self.project, board_path=self.board)
        return make_snapshot_source(captured["snapshot_path"])

    def _feedback_for(self, task):
        path = self.data / "drawing-feedback" / "fixture" / "feedback.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "schema_version": 1,
            "kind": "drawing-feedback",
            "backend": "kicad",
            "execution_provider": "kicad-candidate-apply",
            "project_id": "project-fixture",
            "plan_sha256": "a" * 64,
            "origin": {"task": {"task_id": task["id"]}, "decisions": []},
            "execution_status": "applied_and_verified",
            "needs_review": True,
            "engineering_verified": False,
        }, ensure_ascii=False), encoding="utf-8")
        return path

    def test_kicad_feedback_is_carried_and_rebound_as_historical_evidence(self):
        source = self._disk_source()
        task = create_task("pcb", "carry KiCad feedback", [], sources=[source])
        feedback = self._feedback_for(read_json(task))
        feedback_hash = digest(feedback)
        manifest = handoff(task, include_kicad_sources=True)
        packet_root = manifest.parent
        packet = read_json(manifest)
        self.assertIn("feedback/manifest.json", {item["path"] for item in packet["files"]})
        frozen = read_json(packet_root / "task.json")
        self.assertEqual(frozen["handoff_feedback"][0]["sha256"], feedback_hash)
        feedback_manifest = read_json(packet_root / "feedback/manifest.json")
        self.assertEqual(feedback_manifest["feedback"][0]["origin_task_id"], read_json(task)["id"])

        moved = self.root / "receiver" / "handoff"
        moved.parent.mkdir()
        shutil.move(str(packet_root), moved)
        imported = import_handoff(moved / "manifest.json")
        imported_task = read_json(imported)
        validate_task(imported_task)
        bound = imported_task["handoff_feedback"][0]
        self.assertEqual(bound["purpose"], "historical-review-evidence-not-live-write-baseline")
        self.assertTrue(Path(bound["path"]).is_file())
        self.assertEqual(digest(Path(bound["path"])), feedback_hash)

    def test_tampered_kicad_feedback_is_rejected(self):
        source = self._disk_source()
        task = create_task("pcb", "feedback tamper", [], sources=[source])
        self._feedback_for(read_json(task))
        manifest = handoff(task, include_kicad_sources=True)
        feedback_path = manifest.parent / "feedback/kicad-001.json"
        feedback_path.write_text(feedback_path.read_text(encoding="utf-8") + "\nchanged", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "KiCad package SHA256 不符"):
            import_handoff(manifest)

    def test_import_moved_disk_and_live_sources_without_sender_files_and_preserve_originals(self):
        sources = [self._disk_source(), self._live_source()]
        task = create_task("pcb", "handoff mixed KiCad evidence", [], sources=sources)
        task_bytes = task.read_bytes()
        package = handoff(task, include_kicad_sources=True)
        self.assertEqual(task.read_bytes(), task_bytes)
        source_index = read_json(package.parent / "sources/manifest.json")
        for source in source_index["sources"]:
            self.assertTrue(source["archived_path"].startswith("sources/kicad-"))
            self.assertFalse(Path(source["archived_path"]).is_absolute())
        raw_live = Path(sources[1]["reference"]).read_bytes()
        moved = self.root / "receiver" / "package"
        moved.parent.mkdir()
        shutil.move(str(package.parent), moved)
        # Delete sender snapshots, project, and original task to prove the import uses only the package.
        shutil.rmtree(self.project_dir)
        shutil.rmtree(Path(sources[0]["reference"]).parent)
        shutil.rmtree(Path(sources[1]["reference"]).parent)
        shutil.rmtree(task.parent)
        imported_path = import_handoff(moved / "manifest.json")
        imported = read_json(imported_path)
        validate_task(imported)
        self.assertEqual(imported["id"], json.loads(task_bytes)["id"])
        disk, live = imported["sources"]
        self.assertEqual(disk["snapshot_sha256"], sources[0]["snapshot_sha256"])
        self.assertNotEqual(live["snapshot_sha256"], sources[1]["snapshot_sha256"])
        self.assertEqual(live["imported_from"]["snapshot_sha256"], sources[1]["snapshot_sha256"])
        bound_live = read_json(Path(live["reference"]))
        self.assertEqual(bound_live["archived_handoff"]["purpose"], "historical-evidence-only-not-live-write-baseline")
        self.assertEqual(Path(bound_live["identity"]["board_file"]).read_bytes(), b"saved board")
        self.assertIsNone(bound_live["inputs"]["board"]["contains_unsaved_edits"])
        archived_live = imported_path.parent / "package" / "sources/kicad-002/snapshot.json"
        self.assertEqual(archived_live.read_bytes(), raw_live)
        with self.assertRaisesRegex(ValueError, "历史快照不能作为 live 写入基线"):
            new_plan(live["reference"], "reject historical write baseline")
        with self.assertRaisesRegex(ValueError, "历史快照不代表当前 editor"):
            audit_live_board(live["reference"], "unused", document_type=7)
        # Remove the received package too: the imported task has its own preserved evidence.
        shutil.rmtree(moved)
        validate_task(read_json(imported_path))

    def test_tampered_package_is_rejected_before_import_directory_is_created(self):
        source = self._disk_source()
        task = create_task("pcb", "tamper check", [], sources=[source])
        manifest = handoff(task, include_kicad_sources=True)
        (manifest.parent / "sources/kicad-001/netlist.xml").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "SHA256"):
            import_handoff(manifest)
        self.assertFalse((self.data / "handoff-imports").exists())

    def test_missing_live_disk_dependency_is_rejected_even_after_updating_package_manifest(self):
        source = self._live_source()
        task = create_task("pcb", "dependency check", [], sources=[source])
        manifest = handoff(task, include_kicad_sources=True)
        report = read_json(manifest)
        report["files"] = [record for record in report["files"] if not record["path"].endswith("parts.pretty/local.kicad_mod")]
        manifest.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "磁盘依赖未被完整绑定"):
            import_handoff(manifest)

    def test_cli_imports_moved_disk_handoff_and_existing_task_schema_still_validates(self):
        source = self._disk_source()
        task = create_task("pcb", "CLI import", [], sources=[source])
        manifest = handoff(task, include_kicad_sources=True)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["import-handoff", str(manifest)]), 0)
        imported = Path(json.loads(output.getvalue())["task_path"])
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["validate-task", str(imported)]), 0)
        self.assertTrue(json.loads(output.getvalue())["valid"])

    def test_legacy_live_handoff_without_dependencies_fails_explicitly(self):
        source = self._live_source()
        task = create_task("pcb", "old packet check", [], sources=[source])
        manifest = handoff(task, include_kicad_sources=True)
        source_manifest = manifest.parent / "sources/manifest.json"
        report = read_json(source_manifest)
        report["sources"][0].pop("project_copy")
        source_manifest.write_text(json.dumps(report), encoding="utf-8")
        packet = read_json(manifest)
        for item in packet["files"]:
            if item["path"] == "sources/manifest.json":
                item["sha256"] = digest(source_manifest)
        manifest.write_text(json.dumps(packet), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "旧 live handoff 没有磁盘依赖"):
            import_handoff(manifest)

    def test_new_disk_snapshot_handoff_carries_bound_project_and_rebinds_its_directory(self):
        schematic = self.project_dir / "Fixture.kicad_sch"
        schematic.write_bytes(b"schematic")
        source = self._disk_source()
        snapshot_path = Path(source["reference"])
        snapshot = read_json(snapshot_path)
        snapshot["inputs"] = {
            "project_directory": str(self.project_dir),
            "project": {"file": self.project.name, "sha256": digest(self.project)},
            "board": {"file": self.board.name, "sha256": digest(self.board)},
            "schematic": {"file": schematic.name, "sha256": digest(schematic)},
            "project_directory_files": [{"path": item.name, "sha256": digest(item)}
                                        for item in sorted(self.project_dir.iterdir())]}
        snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        source = make_snapshot_source(snapshot_path)
        task = create_task("pcb", "carry disk project", [], sources=[source])
        packet = handoff(task, include_kicad_sources=True)
        shutil.rmtree(self.project_dir)
        shutil.rmtree(snapshot_path.parent)
        imported = import_handoff(packet)
        record = read_json(imported)
        validate_task(record)
        rebound = read_json(Path(record["sources"][0]["reference"]))
        new_project = Path(rebound["inputs"]["project_directory"])
        self.assertEqual((new_project / "Fixture.kicad_pro").read_bytes(), b"project")
        self.assertEqual((new_project / "Fixture.kicad_sch").read_bytes(), b"schematic")
        self.assertEqual(rebound["imported_handoff"]["original_snapshot_sha256"], source["snapshot_sha256"])
        self.assertNotIn("archived_handoff", rebound)
        (new_project / "Fixture.kicad_pcb").write_bytes(b"changed after import")
        with self.assertRaisesRegex(ValueError, "inventory SHA256 已变化"):
            validate_task(read_json(imported))

    def test_new_disk_project_inventory_rejects_unlisted_files_and_missing_main_file_binding(self):
        schematic = self.project_dir / "Fixture.kicad_sch"
        schematic.write_bytes(b"schematic")
        source = self._disk_source()
        snapshot_path = Path(source["reference"])
        snapshot = read_json(snapshot_path)
        snapshot["inputs"] = {
            "project_directory": str(self.project_dir),
            "project": {"file": self.project.name, "sha256": digest(self.project)},
            "schematic": {"file": schematic.name, "sha256": digest(schematic)},
            "board": {"file": self.board.name, "sha256": digest(self.board)},
            "project_directory_files": [{"path": item.name, "sha256": digest(item)}
                                        for item in sorted(self.project_dir.iterdir())]}
        snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        self.assertEqual(make_snapshot_source(snapshot_path)["capture_state"], "disk_files")
        extra = self.project_dir / "unlisted.kicad_sch"
        extra.write_bytes(b"new child sheet")
        with self.assertRaisesRegex(ValueError, "已增加、删除或重命名"):
            make_snapshot_source(snapshot_path)
        extra.unlink()
        snapshot["inputs"]["board"]["sha256"] = "0" * 64
        snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "board 主文件不在绑定 inventory"):
            make_snapshot_source(snapshot_path)


if __name__ == "__main__":
    unittest.main()
