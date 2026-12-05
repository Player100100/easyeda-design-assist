from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from easyeda_assist.cli import main
from easyeda_assist.kicad_release import export_candidate, review_release
from easyeda_assist.storage import digest


class KiCadCandidateReleaseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.license = self.root / "LICENSE"
        self.license.write_bytes(b"MIT License\nCopyright pilot authors\n")

    def _candidate(self, folder, *, schematic=False, kind=None):
        root = self.root / folder
        root.mkdir()
        project_folder = "project" if schematic else "candidate_project"
        project = root / project_folder
        project.mkdir()
        for name, content in (("Fixture.kicad_pro", b"{}"), ("Fixture.kicad_sch", b"schematic source"),
                              ("Fixture.kicad_pcb", b"board source"), ("sym-lib-table", b"(sym_lib_table)"),
                              ("Local.pretty/Test.kicad_mod", b"(footprint test)")):
            path = project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        (root / "before.json").write_bytes(b'{"errors":2}')
        (root / "after.json").write_bytes(b'{"errors":2}')
        primary = project / ("Fixture.kicad_sch" if schematic else "Fixture.kicad_pcb")
        report = {
            "schema_version": 1, "backend": "kicad",
            "kind": kind or ("kicad-schematic-candidate" if schematic else "kicad-footprint-batch-candidate"),
            "status": ("electrical_checks_passed_visual_review_pending" if schematic else
                       "candidate_batch_placed_no_new_drc_errors"),
            "plan_sha256": "1" * 64, "writes_original": False, "writes_editor": False,
            "candidate_schematic" if schematic else "candidate_board": str(primary),
            "candidate_sha256" if schematic else "candidate_board_sha256": digest(primary),
            "artifacts": [{"file": item.relative_to(root).as_posix(), "sha256": digest(item)}
                          for item in sorted(root.rglob("*")) if item.is_file()],
        }
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps(report), encoding="utf-8")
        return manifest

    def test_board_and_schematic_packages_survive_move_and_removal_of_original_candidates(self):
        for schematic in (False, True):
            label = "schematic" if schematic else "board"
            candidate = self._candidate(label, schematic=schematic)
            original = {item: item.read_bytes() for item in candidate.parent.rglob("*") if item.is_file()}
            release = self.root / (label + "-release")
            report = export_candidate(candidate, release, license_files=[self.license])
            self.assertTrue(report["valid"])
            self.assertEqual(report["licenses_included"], 1)
            self.assertFalse(report["writes_original"])
            for path, content in original.items():
                self.assertEqual(path.read_bytes(), content)
            manifest = json.loads((release / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["candidate_manifest_sha256"], digest(candidate))
            self.assertEqual(manifest["project"], "project/Fixture.kicad_pro")
            self.assertEqual((release / "licenses/001-LICENSE").read_bytes(), self.license.read_bytes())
            # Delete source and move the entire package to prove no original paths are used.
            shutil.rmtree(candidate.parent)
            relocated = self.root / (label + "-relocated")
            shutil.move(str(release), relocated)
            checked = review_release(relocated / "manifest.json")
            self.assertTrue(checked["valid"])
            self.assertEqual(Path(checked["project_path"]), relocated / "project/Fixture.kicad_pro")
            self.assertEqual(checked["files_verified"], len(manifest["files"]))

    def test_all_board_candidate_kinds_retain_their_drc_review_status(self):
        for index, (kind, status) in enumerate((
                ("kicad-footprint-candidate", "candidate_placed_drc_review_required"),
                ("kicad-footprint-batch-candidate", "candidate_batch_placed_drc_review_required"),
                ("kicad-existing-footprint-layout-candidate", "candidate_layout_drc_review_required"),
                ("kicad-board-edit-candidate", "candidate_board_edit_drc_review_required"),
                ("kicad-autoroute-candidate", "candidate_selected_nets_routed_no_new_errors"),
                ("kicad-autoroute-candidate", "candidate_requires_drc_review"))):
            with self.subTest(kind=kind, status=status):
                candidate = self._candidate(f"candidate-{index}", kind=kind)
                report = json.loads(candidate.read_text(encoding="utf-8"))
                report["status"] = status
                candidate.write_text(json.dumps(report), encoding="utf-8")
                release = export_candidate(candidate, self.root / f"release-{index}")
                self.assertEqual(release["candidate_status"], status)
                self.assertEqual(release["engineering_validation"], "candidate-checks-only-review-still-required")

    def test_router_staging_documents_are_evidence_only_and_do_not_conflict_with_main_project(self):
        candidate = self._candidate("router", kind="kicad-autoroute-candidate")
        report = json.loads(candidate.read_text(encoding="utf-8"))
        report["status"] = "candidate_selected_nets_routed_no_new_errors"
        for name in ("Fixture.ses-staging.kicad_pro", "Fixture.ses-staging.kicad_pcb", "Fixture.kicad_prl"):
            path = candidate.parent / "candidate_project" / name
            path.write_bytes(b"staging only")
            report["artifacts"].append({"file": path.relative_to(candidate.parent).as_posix(), "sha256": digest(path)})
        candidate.write_text(json.dumps(report), encoding="utf-8")
        target = self.root / "router-release"
        saved = export_candidate(candidate, target)
        self.assertTrue(saved["valid"])
        self.assertFalse((target / "project/Fixture.ses-staging.kicad_pro").exists())
        self.assertFalse((target / "project/Fixture.kicad_prl").exists())
        self.assertTrue((target / "evidence/candidate/candidate_project/Fixture.ses-staging.kicad_pcb").is_file())

    def test_export_refuses_existing_destination_without_changing_it(self):
        candidate = self._candidate("candidate")
        target = self.root / "existing-project"
        target.mkdir()
        marker = target / "Fixture.kicad_pcb"
        marker.write_bytes(b"user board")
        with self.assertRaisesRegex(ValueError, "已存在"):
            export_candidate(candidate, target)
        self.assertEqual(marker.read_bytes(), b"user board")
        self.assertEqual(len(list(target.iterdir())), 1)

    def test_candidate_tampering_and_untracked_project_files_prevent_export(self):
        for mutation in ("tamper", "untracked"):
            candidate = self._candidate(mutation)
            project = candidate.parent / "candidate_project"
            if mutation == "tamper":
                (project / "Fixture.kicad_pcb").write_bytes(b"changed board")
            else:
                (project / "extra.kicad_sch").write_bytes(b"new sheet")
            target = self.root / (mutation + "-output")
            with self.assertRaises(ValueError):
                export_candidate(candidate, target)
            self.assertFalse(target.exists())

    def test_failed_candidates_and_path_escape_are_rejected_before_creating_output(self):
        for index, value in enumerate(("failed", "needs_review", "escape", "case-duplicate")):
            candidate = self._candidate(f"case-{index}")
            report = json.loads(candidate.read_text(encoding="utf-8"))
            if value == "escape":
                report["artifacts"].append({"file": "../LICENSE", "sha256": digest(self.license)})
            elif value == "case-duplicate":
                first = report["artifacts"][0]
                report["artifacts"].append({"file": first["file"].upper(), "sha256": first["sha256"]})
            else:
                report["status"] = value
            candidate.write_text(json.dumps(report), encoding="utf-8")
            target = self.root / f"output-{index}"
            with self.assertRaises(ValueError):
                export_candidate(candidate, target)
            self.assertFalse(target.exists())

    def test_release_review_detects_project_evidence_and_metadata_tampering(self):
        candidate = self._candidate("candidate")
        target = self.root / "release"
        export_candidate(candidate, target)
        manifest_path = target / "manifest.json"
        manifest_bytes = manifest_path.read_bytes()
        for relative in ("project/Fixture.kicad_pcb", "evidence/candidate/before.json"):
            path = target / relative
            original = path.read_bytes()
            path.write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "SHA256"):
                review_release(manifest_path)
            path.write_bytes(original)
        report = json.loads(manifest_bytes)
        report["candidate_status"] = "approved"
        manifest_path.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "来源状态/摘要"):
            review_release(manifest_path)
        manifest_path.write_bytes(manifest_bytes)
        (target / "project/new.kicad_sch").write_bytes(b"extra sheet")
        with self.assertRaisesRegex(ValueError, "未绑定的工程"):
            review_release(manifest_path)

    def test_cli_uses_fixed_candidate_release_entry_points(self):
        candidate = self._candidate("candidate")
        target = self.root / "cli-release"
        output = io.StringIO()
        with patch("easyeda_assist.cli.discover", side_effect=AssertionError("EasyEDA must not be used")), redirect_stdout(output):
            self.assertEqual(main(["export-kicad-candidate-project", str(candidate), "--destination", str(target),
                                   "--license-file", str(self.license)]), 0)
        self.assertTrue(json.loads(output.getvalue())["valid"])
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["review-kicad-release", str(target / "manifest.json")]), 0)
        self.assertTrue(json.loads(output.getvalue())["valid"])

    def test_rehashing_a_changed_project_cannot_hide_divergence_from_original_candidate(self):
        candidate = self._candidate("candidate")
        target = self.root / "release"
        export_candidate(candidate, target)
        primary = target / "project/Fixture.kicad_pcb"
        primary.write_bytes(b"changed project with updated top-level checksum")
        path = target / "manifest.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        for item in report["files"]:
            if item["path"] == "project/Fixture.kicad_pcb":
                item["sha256"] = digest(primary)
        path.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "工程文件与 candidate 不一致"):
            review_release(path)

    def test_failed_copy_preserves_an_explicit_incomplete_record(self):
        candidate = self._candidate("candidate")
        target = self.root / "release"
        read_bytes = Path.read_bytes

        def fail_while_copying(path):
            if path == self.license:
                raise OSError("simulated copy failure")
            return read_bytes(path)

        with patch.object(Path, "read_bytes", fail_while_copying):
            with self.assertRaisesRegex(OSError, "simulated copy failure"):
                export_candidate(candidate, target, license_files=[self.license])
        record = json.loads((target / "incomplete.json").read_text(encoding="utf-8"))
        self.assertIn("simulated copy failure", record["failure"])
        self.assertGreater(len(record["copied_files"]), 1)
        self.assertFalse((target / "manifest.json").exists())
        with self.assertRaisesRegex(ValueError, "已存在"):
            export_candidate(candidate, target)


if __name__ == "__main__":
    unittest.main()
