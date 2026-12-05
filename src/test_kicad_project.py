from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from easyeda_assist.kicad_capture import make_snapshot_source, validate_snapshot_source
from easyeda_assist.kicad_project import bind_snapshot
from easyeda_assist.project import new_project, project_review
from easyeda_assist.storage import digest, read_json
from easyeda_assist.tasks import create_task, handoff


class KiCadProjectBindingTests(unittest.TestCase):
    def _snapshot(self, root):
        folder = root / "capture"
        folder.mkdir()
        artifacts = []
        for name, content in (("netlist.xml", b"<export/>") , ("erc.json", b"{}"), ("drc.json", b"{}")):
            path = folder / name
            path.write_bytes(content)
            artifacts.append({"file": name, "sha256": hashlib.sha256(content).hexdigest()})
        snapshot = folder / "snapshot.json"
        snapshot.write_text(json.dumps({
            "schema_version": 1, "backend": "kicad", "capture_state": "disk_files",
            "kicad_version": "10.0.8", "inputs": {"project": {"file": "Fixture.kicad_pro"}},
            "artifacts": artifacts,
        }), encoding="utf-8")
        return snapshot, folder

    def test_binding_creates_immutable_project_revision_and_reviews_stale_artifacts(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(temporary) / "data")}):
            root = Path(temporary)
            project_path = new_project("Fixture", "Bind a KiCad snapshot")
            previous_bytes = project_path.read_bytes()
            snapshot, capture = self._snapshot(root)
            revision_path = bind_snapshot(project_path, snapshot)
            revision = read_json(revision_path)
            self.assertEqual(project_path.read_bytes(), previous_bytes)
            self.assertEqual(len(revision["sources"]), 1)
            source = revision["sources"][0]
            self.assertEqual(source["kind"], "kicad_snapshot")
            self.assertEqual(source["capture_state"], "disk_files")
            report = project_review(revision, revision_path)
            self.assertEqual(report["sources"][0]["status"], "candidate_matches")
            self.assertIn("sources/" + source["id"], revision["pending_reviews"])
            archive = revision_path.parent
            self.assertEqual((archive / "previous-project.json").read_bytes(), previous_bytes)
            manifest = read_json(archive / "manifest.json")
            for record in manifest["files"]:
                self.assertEqual(digest(archive / record["path"]), record["sha256"])

            (capture / "netlist.xml").write_bytes(b"<export><changed/></export>")
            stale = project_review(revision, revision_path)
            self.assertEqual(stale["sources"][0]["status"], "needs_review")
            self.assertTrue(any(item["object"] == "sources/" + source["id"] for item in stale["findings"]))

    def test_duplicate_snapshot_binding_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(temporary) / "data")}):
            root = Path(temporary)
            project_path = new_project("Fixture", "Bind once")
            snapshot, _ = self._snapshot(root)
            revision_path = bind_snapshot(project_path, snapshot)
            with self.assertRaisesRegex(ValueError, "已绑定"):
                bind_snapshot(revision_path, snapshot)

    def test_handoff_can_include_hash_verified_kicad_snapshot_and_raw_artifacts(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(temporary) / "data")}):
            root = Path(temporary)
            snapshot, capture = self._snapshot(root)
            source = make_snapshot_source(snapshot)
            task_path = create_task("pcb", "Review this KiCad board", [], sources=[source])
            original_task = task_path.read_bytes()
            package_manifest_path = handoff(task_path, include_kicad_sources=True)
            package_manifest = read_json(package_manifest_path)
            package_root = package_manifest_path.parent
            self.assertEqual(task_path.read_bytes(), original_task)
            handed_task = read_json(package_root / "task.json")
            self.assertNotEqual(handed_task["sources"][0]["reference"], source["reference"])
            self.assertEqual(Path(handed_task["sources"][0]["reference"]).parent.name, "kicad-001")
            copied_files = [item for item in package_manifest["files"] if item["path"].startswith("sources/")]
            self.assertEqual(len(copied_files), 5)  # snapshot, three raw artifacts, source manifest
            for item in package_manifest["files"]:
                self.assertEqual(digest(package_root / item["path"]), item["sha256"])
            source_manifest_path = next(package_root.glob("sources/manifest.json"))
            source_manifest = read_json(source_manifest_path)
            source_entry = source_manifest["sources"][0]
            archived = dict(source)
            archived["reference"] = str(package_root / source_entry["archived_path"])
            self.assertEqual(validate_snapshot_source(archived)["backend"], "kicad")
            self.assertEqual(source_entry["source_snapshot_sha256"], source["snapshot_sha256"])


if __name__ == "__main__":
    unittest.main()
