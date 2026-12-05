from __future__ import annotations

import ast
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
from easyeda_assist.kicad_capture import capture_project, make_snapshot_source
from easyeda_assist.storage import read_json
from easyeda_assist.tasks import create_task


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_kicad_snapshot(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    artifacts = []
    for name, content in (("netlist.xml", "<export version='E'/>") ,
                          ("erc.json", "{}"), ("drc.json", "{}")):
        path = folder / name
        path.write_text(content, encoding="utf-8")
        artifacts.append({"file": name, "sha256": sha256(path)})
    snapshot = {
        "schema_version": 1,
        "backend": "kicad",
        "capture_state": "disk_files",
        "kicad_version": "10.0.8",
        "inputs": {"project": {"file": "fixture.kicad_pro", "sha256": "a" * 64}},
        "artifacts": artifacts,
    }
    snapshot_path = folder / "snapshot.json"
    snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
    return snapshot_path


class KiCadCaptureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.project = self.source / "fixture.kicad_pro"
        self.schematic = self.source / "fixture.kicad_sch"
        self.board = self.source / "fixture.kicad_pcb"
        self.cli = self.root / "bin" / "kicad-cli.exe"
        self.python = self.root / "bin" / "python.exe"
        self.cli.parent.mkdir()
        for path, content in (
            (self.project, "project"),
            (self.schematic, "schematic"),
            (self.board, "board"),
            (self.cli, "cli"),
            (self.python, "python"),
        ):
            path.write_text(content, encoding="utf-8")
        self.data = self.root / "data"
        self.env = patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(self.data)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_explicit_project_inputs_must_share_directory_and_stem(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        other_schematic = elsewhere / "fixture.kicad_sch"
        other_schematic.write_text("other", encoding="utf-8")
        with patch("easyeda_assist.kicad_capture.subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "同目录"):
                capture_project(self.project, other_schematic, self.board, self.cli, self.python)
        run.assert_not_called()

        wrong_stem = self.source / "other.kicad_pcb"
        wrong_stem.write_text("other", encoding="utf-8")
        with patch("easyeda_assist.kicad_capture.subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "相同文件主名"):
                capture_project(self.project, self.schematic, wrong_stem, self.cli, self.python)
        run.assert_not_called()

    def test_capture_archives_disk_snapshot_outside_source_and_checks_hashes(self):
        before = {path: sha256(path) for path in (self.project, self.schematic, self.board)}

        def collect(command, **kwargs):
            output_dir = Path(command[command.index("--output") + 1])
            output_dir.mkdir(parents=True)
            artifacts = []
            for name, content in (("netlist.xml", "<export version='E'/>") ,
                                  ("erc.json", "{}"), ("drc.json", "{}")):
                artifact_path = output_dir / name
                artifact_path.write_text(content, encoding="utf-8")
                artifacts.append({"file": name, "sha256": sha256(artifact_path)})
            snapshot = {
                "schema_version": 1,
                "backend": "kicad",
                "capture_state": "disk_files",
                "inputs": {
                    "project": {"sha256": before[self.project]},
                    "schematic": {"sha256": before[self.schematic]},
                    "board": {"sha256": before[self.board]},
                },
                "kicad_version": "10.0.8",
                "schematic": {"components": 2},
                "board": {"counts": {"footprints": 3}},
                "artifacts": artifacts,
                "limitations": ["disk only"],
            }
            (output_dir / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="captured", stderr="")

        with patch("easyeda_assist.kicad_capture.subprocess.run", side_effect=collect) as run:
            result = capture_project(self.project, self.schematic, self.board, self.cli, self.python)

        self.assertEqual(result["capture_state"], "disk_files")
        self.assertEqual(result["kicad_version"], "10.0.8")
        self.assertEqual(result["board"]["counts"]["footprints"], 3)
        capture_dir = Path(result["capture_directory"])
        self.assertNotEqual(capture_dir.parent, self.source)
        self.assertEqual((capture_dir / "collector.stdout.txt").read_text(), "captured")
        self.assertEqual(before, {path: sha256(path) for path in before})
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs["timeout"], 300)
        self.assertNotIn("shell", run.call_args.kwargs)

    def test_capture_rejects_missing_artifact_even_if_collector_exits_successfully(self):
        before = {path: sha256(path) for path in (self.project, self.schematic, self.board)}

        def collect(command, **kwargs):
            output_dir = Path(command[command.index("--output") + 1])
            output_dir.mkdir(parents=True)
            artifact = output_dir / "netlist.xml"
            artifact.write_text("<export version='E'/>", encoding="utf-8")
            snapshot = {
                "schema_version": 1,
                "backend": "kicad",
                "capture_state": "disk_files",
                "inputs": {
                    "project": {"sha256": before[self.project]},
                    "schematic": {"sha256": before[self.schematic]},
                    "board": {"sha256": before[self.board]},
                },
                "artifacts": [
                    {"file": "netlist.xml", "sha256": sha256(artifact)},
                    {"file": "erc.json", "sha256": "a" * 64},
                ],
            }
            (output_dir / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch("easyeda_assist.kicad_capture.subprocess.run", side_effect=collect):
            with self.assertRaisesRegex(ValueError, "artifact 校验失败"):
                capture_project(self.project, self.schematic, self.board, self.cli, self.python)

    def test_changed_source_hash_rejects_capture(self):
        before = {path: sha256(path) for path in (self.project, self.schematic, self.board)}

        def collect(command, **kwargs):
            output_dir = Path(command[command.index("--output") + 1])
            output_dir.mkdir(parents=True)
            snapshot = {
                "backend": "kicad", "capture_state": "disk_files",
                "inputs": {
                    "project": {"sha256": before[self.project]},
                    "schematic": {"sha256": before[self.schematic]},
                    "board": {"sha256": before[self.board]},
                },
            }
            (output_dir / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
            self.board.write_text("changed", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch("easyeda_assist.kicad_capture.subprocess.run", side_effect=collect):
            with self.assertRaisesRegex(ValueError, "源工程文件发生变化"):
                capture_project(self.project, self.schematic, self.board, self.cli, self.python)

    def test_capture_rejects_missing_required_report_even_when_collector_exits_successfully(self):
        before = {path: sha256(path) for path in (self.project, self.schematic, self.board)}

        def collect(command, **kwargs):
            output_dir = Path(command[command.index("--output") + 1])
            output_dir.mkdir(parents=True)
            artifact = output_dir / "netlist.xml"
            artifact.write_text("<export version='E'/>", encoding="utf-8")
            snapshot = {
                "schema_version": 1,
                "backend": "kicad",
                "capture_state": "disk_files",
                "inputs": {
                    "project": {"sha256": before[self.project]},
                    "schematic": {"sha256": before[self.schematic]},
                    "board": {"sha256": before[self.board]},
                },
                "artifacts": [{"file": "netlist.xml", "sha256": sha256(artifact)}],
            }
            (output_dir / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch("easyeda_assist.kicad_capture.subprocess.run", side_effect=collect):
            with self.assertRaisesRegex(ValueError, "缺少必需报告"):
                capture_project(self.project, self.schematic, self.board, self.cli, self.python)

    def test_failed_collector_keeps_logs_and_does_not_fallback_to_easyeda(self):
        def fail(command, **kwargs):
            return SimpleNamespace(returncode=2, stdout="cli output", stderr="collector failed")

        with patch("easyeda_assist.kicad_capture.subprocess.run", side_effect=fail), \
             patch("easyeda_assist.cli.discover", side_effect=AssertionError("must not use EasyEDA")):
            with self.assertRaisesRegex(ValueError, "采集失败"):
                capture_project(self.project, self.schematic, self.board, self.cli, self.python)
        reports = list((self.data / "kicad-captures").glob("*/collector.stderr.txt"))
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0].read_text(encoding="utf-8"), "collector failed")

    def test_collector_timeout_is_archived(self):
        import subprocess

        def timeout(command, **kwargs):
            output_dir = Path(command[command.index("--output") + 1])
            output_dir.mkdir(parents=True)
            raise subprocess.TimeoutExpired(command, kwargs["timeout"], output="partial", stderr="hung")

        with patch("easyeda_assist.kicad_capture.subprocess.run", side_effect=timeout):
            with self.assertRaisesRegex(ValueError, "超时"):
                capture_project(self.project, self.schematic, self.board, self.cli, self.python)
        reports = list((self.data / "kicad-captures").glob("*/collector-timeout.txt"))
        self.assertEqual(len(reports), 1)
        report = reports[0].read_text(encoding="utf-8")
        self.assertIn("partial", report)
        self.assertIn("hung", report)

    def test_cli_selects_kicad_capture_without_bridge_discovery(self):
        result = {"capture_state": "disk_files", "snapshot_path": str(self.root / "snapshot.json")}
        output = io.StringIO()
        with patch("easyeda_assist.cli.capture_kicad_project", return_value=result) as capture, \
             patch("easyeda_assist.cli.discover", side_effect=AssertionError("must not use EasyEDA")), \
             redirect_stdout(output):
            self.assertEqual(main([
                "kicad-capture",
                "--project", str(self.project),
                "--schematic", str(self.schematic),
                "--board", str(self.board),
                "--kicad-cli", str(self.cli),
                "--kicad-python", str(self.python),
            ]), 0)
        capture.assert_called_once()
        self.assertEqual(json.loads(output.getvalue()), result)

    def test_collector_source_is_valid_python_without_importing_pcbnew(self):
        path = Path(__file__).with_name("easyeda_assist") / "kicad_collect.py"
        ast.parse(path.read_text(encoding="utf-8"))

    def test_snapshot_source_is_bound_to_snapshot_and_artifact_hashes(self):
        snapshot_path = write_kicad_snapshot(self.root / "capture")
        source = make_snapshot_source(snapshot_path)
        task_path = create_task("pcb", "review fixture", [], sources=[source])
        task = read_json(task_path)
        validate_task(task)
        self.assertEqual(task["sources"][0]["id"], source["id"])
        self.assertEqual(task["sources"][0]["snapshot_sha256"], source["snapshot_sha256"])

        (snapshot_path.parent / "netlist.xml").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "artifact SHA256 已变化"):
            validate_task(task)

    def test_new_task_can_bind_kicad_snapshot_without_easyeda_bridge(self):
        snapshot_path = write_kicad_snapshot(self.root / "capture")
        output = io.StringIO()
        with patch("easyeda_assist.cli.discover", side_effect=AssertionError("must stay offline")), \
             redirect_stdout(output):
            self.assertEqual(main([
                "new-task", "--mode", "pcb", "--goal", "review fixture",
                "--kicad-snapshot", str(snapshot_path),
            ]), 0)
        result = json.loads(output.getvalue())
        task_path = Path(result["task_path"])
        task = read_json(task_path)
        self.assertEqual(task["sources"][0]["kind"], "kicad_snapshot")
        self.assertEqual(task["sources"][0]["review_status"], "candidate")
        brief = (task_path.parent / "brief.md").read_text(encoding="utf-8")
        self.assertIn("已绑定的 KiCad 证据", brief)
        self.assertIn("未保存", brief)


if __name__ == "__main__":
    unittest.main()
