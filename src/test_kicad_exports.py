from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from easyeda_assist.kicad_exports import export_design


class KiCadExportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project_dir = self.root / "project"
        self.project_dir.mkdir()
        self.project = self.project_dir / "Fixture.kicad_pro"
        self.schematic = self.project_dir / "Fixture.kicad_sch"
        self.board = self.project_dir / "Fixture.kicad_pcb"
        self.cli = self.root / "kicad-cli.exe"
        for path, content in ((self.project, "project"), (self.schematic, "schematic"),
                              (self.board, "board"), (self.cli, "cli")):
            path.write_text(content, encoding="utf-8")
        self.data = self.root / "external-data"

    def test_schematic_export_uses_temp_copy_and_records_hashed_output(self):
        before = hashlib.sha256(self.schematic.read_bytes()).hexdigest()

        def run(command, **kwargs):
            args = command[1:]
            output = Path(args[args.index("--output") + 1])
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b"netlist data")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(self.data)}), \
             patch("easyeda_assist.kicad_exports.subprocess.run", side_effect=run) as mocked:
            result = export_design("schematic-netlist", self.project, self.cli, schematic=self.schematic)

        mocked.assert_called_once()
        self.assertEqual(mocked.call_args.kwargs["timeout"], 300)
        self.assertNotIn("shell", mocked.call_args.kwargs)
        self.assertEqual(hashlib.sha256(self.schematic.read_bytes()).hexdigest(), before)
        manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
        self.assertEqual(manifest["export_kind"], "schematic-netlist")
        self.assertEqual(manifest["outputs"][0]["sha256"], hashlib.sha256(b"netlist data").hexdigest())
        self.assertEqual(Path(result["export_directory"]).parent, self.data.resolve() / "kicad-exports")

    def test_export_preserves_nested_schematic_and_local_footprint_library_inputs(self):
        nested = self.project_dir / "sheets" / "power" / "regulator.kicad_sch"
        custom_fp = self.project_dir / "libraries" / "custom.pretty" / "Part.kicad_mod"
        for path in (nested, custom_fp):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture", encoding="utf-8")

        def run(command, **kwargs):
            work = Path(kwargs["cwd"])
            self.assertTrue((work / "sheets/power/regulator.kicad_sch").is_file())
            self.assertTrue((work / "libraries/custom.pretty/Part.kicad_mod").is_file())
            output = Path(command[command.index("--output") + 1])
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b"bom")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(self.data)}), \
             patch("easyeda_assist.kicad_exports.subprocess.run", side_effect=run):
            result = export_design("schematic-bom", self.project, self.cli, schematic=self.schematic)
        manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
        paths = {item["path"] for item in manifest["project_inventory"]}
        self.assertIn("sheets/power/regulator.kicad_sch", paths)
        self.assertIn("libraries/custom.pretty/Part.kicad_mod", paths)

    def test_board_export_requires_project_and_board_identity(self):
        with patch("easyeda_assist.kicad_exports.subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "需要 --board"):
                export_design("pcb-stats", self.project, self.cli)
            with self.assertRaisesRegex(ValueError, "同目录且同名"):
                other = self.root / "Other.kicad_pcb"
                other.write_text("board", encoding="utf-8")
                export_design("pcb-stats", self.project, self.cli, board=other)
        run.assert_not_called()

    def test_failed_export_keeps_source_and_fails_without_fallback(self):
        def run(command, **kwargs):
            return SimpleNamespace(returncode=3, stdout="", stderr="missing library")

        original = self.board.read_bytes()
        with patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(self.data)}), \
             patch("easyeda_assist.kicad_exports.subprocess.run", side_effect=run):
            with self.assertRaisesRegex(ValueError, "missing library"):
                export_design("pcb-stats", self.project, self.cli, board=self.board)
        self.assertEqual(self.board.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
