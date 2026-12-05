from __future__ import annotations

from copy import deepcopy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
from types import SimpleNamespace

from easyeda_assist.cli import main, _candidate_summary
from easyeda_assist.kicad_board_edit import (_apply, _hash, _merge_fills, _outline, _polygon, _semantic,
                                             inspect_board, new_plan, review_plan)
from easyeda_assist.kicad_board_edit import prepare_candidate, _net_name
from easyeda_assist.kicad_sexpr import parse
from easyeda_assist.storage import digest, read_json


ZONE_ID = "00000000-0000-4000-8000-000000000001"
NEW_ID = "00000000-0000-4000-8000-000000000002"
BASE = '''(kicad_pcb (version 20241229) (generator "pcbnew")
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (44 "Edge.Cuts" user))
 (net 0 "") (net 1 "GND")
 (footprint "Test" (layer "F.Cu") (uuid "00000000-0000-4000-8000-000000000009")
  (property "Reference" "R1") (pad "1" thru_hole circle (net 1 "GND")))
 (zone (net 1) (net_name "GND") (layer "B.Cu") (uuid "''' + ZONE_ID + '''")
  (connect_pads (clearance 0.5)) (min_thickness 0.25) (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))
  (polygon (pts (xy 1 1) (xy 9 1) (xy 9 9) (xy 1 9)))
  (filled_polygon (layer "B.Cu") (pts (xy 2 2) (xy 8 2) (xy 8 8)))))'''


def rect(left=1, top=1, right=9, bottom=9):
    return [{"x_nm": x * 1_000_000, "y_nm": y * 1_000_000}
            for x, y in ((left, top), (right, top), (right, bottom), (left, bottom))]


def op(kind, parameters, identifier="edit"):
    return {"id": identifier, "operation": kind, "parameters": parameters, "rationale": "fixture board edit"}


def add_zone():
    return op("add_copper_zone", {"kiid": NEW_ID, "name": "test plane", "net": "GND", "layers": ["F.Cu"],
                                    "outline_nm": rect(), "clearance_nm": 500_000, "min_thickness_nm": 250_000,
                                    "thermal_gap_nm": 500_000, "thermal_bridge_width_nm": 500_000})


class KiCadBoardEditTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        environment = patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(self.root / "data")})
        environment.start()
        self.addCleanup(environment.stop)
        self.project_dir = self.root / "project"
        self.project_dir.mkdir()
        self.roles = {}
        for role, suffix in (("project", "kicad_pro"), ("schematic", "kicad_sch"), ("board", "kicad_pcb")):
            path = self.project_dir / ("Fixture." + suffix)
            path.write_bytes(BASE.encode() if role == "board" else role.encode())
            self.roles[role] = path
        folder = self.root / "capture"
        folder.mkdir()
        artifacts = []
        for name in ("netlist.xml", "erc.json", "drc.json"):
            path = folder / name
            path.write_bytes(b"{}")
            artifacts.append({"file": name, "sha256": digest(path)})
        self.snapshot = folder / "snapshot.json"
        self.artifacts = artifacts

    def _plan(self, operations):
        self.snapshot.write_text(json.dumps({"schema_version": 1, "backend": "kicad", "capture_state": "disk_files",
            "inputs": {role: {"file": path.name, "sha256": digest(path)} for role, path in self.roles.items()},
            "artifacts": self.artifacts}), encoding="utf-8")
        path = new_plan(self.snapshot, **self.roles, request="board outline and copper fixture")
        plan = read_json(path)
        plan["operations"] = operations
        path.write_text(json.dumps(plan), encoding="utf-8")
        return path

    def _replace(self):
        zone = parse(BASE).one("zone")
        return op("replace_zone_outline", {"kiid": ZONE_ID, "before_sha256": _hash(BASE[zone.start:zone.end]),
                                               "outline_nm": rect(2, 2, 8, 8)})

    def test_zone_rebuild_preserves_all_other_bytes_and_removes_stale_fill(self):
        before_footprint = parse(BASE).one("footprint")
        source = _apply(BASE, self._replace())
        root = parse(source)
        footprint = root.one("footprint")
        self.assertEqual(source[footprint.start:footprint.end], BASE[before_footprint.start:before_footprint.end])
        self.assertEqual(_outline(root.one("zone")), rect(2, 2, 8, 8))
        self.assertEqual(root.one("zone").children("filled_polygon"), [])
        self.assertEqual(root.one("zone").one("net").value(), "1")
        self.assertEqual(root.one("zone").one("min_thickness").value(), "0.25")

    def test_locked_keepout_or_stale_zone_identity_is_rejected(self):
        for source in (BASE.replace("(zone (net", "(zone locked (net"), BASE.replace("(zone (net", "(zone (keepout (tracks not_allowed)) (net")):
            operation = self._replace()
            node = parse(source).one("zone")
            operation["parameters"]["before_sha256"] = _hash(source[node.start:node.end])
            with self.assertRaisesRegex(ValueError, "锁定或 keepout"):
                _apply(source, operation)
        operation = self._replace()
        operation["parameters"]["before_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "完整源 SHA256"):
            _apply(BASE, operation)

    def test_polygon_rejects_self_intersection_duplicate_vertices_and_touching_edges(self):
        for points in ([(0, 0), (4, 4), (0, 4), (4, 0)],
                       [(0, 0), (4, 0), (4, 4), (0, 0)],
                       [(0, 0), (4, 0), (4, 4), (2, 0), (0, 4)]):
            with self.subTest(points=points), self.assertRaises(ValueError):
                _polygon([{"x_nm": x, "y_nm": y} for x, y in points])

    def test_new_outline_is_closed_and_refuses_existing_or_footprint_edge_cuts(self):
        operation = op("add_board_outline", {"outline_nm": rect(0, 0, 10, 10), "width_nm": 50_000,
            "edge_ids": [f"00000000-0000-4000-8000-{index:012d}" for index in range(10, 14)]})
        source = _apply(BASE, operation)
        lines = parse(source).children("gr_line")
        self.assertEqual(len(lines), 4)
        self.assertEqual([line.one("end").value() for line in lines], ["10", "10", "0", "0"])
        with self.assertRaisesRegex(ValueError, "已有 Edge.Cuts"):
            _apply(source, operation)
        embedded = BASE.replace('(property "Reference" "R1")', '(fp_line (start 0 0) (end 1 1) (layer "Edge.Cuts")) (property "Reference" "R1")')
        with self.assertRaisesRegex(ValueError, "已有 Edge.Cuts"):
            _apply(embedded, operation)

    def test_copper_zone_creation_binds_net_layers_and_unique_uuid(self):
        operation = add_zone()
        with_edge = BASE[:-1] + ' (gr_rect (start 0 0) (end 10 10) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts") (uuid "00000000-0000-4000-8000-000000000008")))'
        source = _apply(with_edge, operation)
        zone = parse(source).children("zone")[1]
        self.assertEqual(zone.one("net").value(), "1")
        self.assertEqual(zone.one("name").value(), "test plane")
        self.assertEqual(_outline(zone), rect())
        self.assertEqual(zone.one("layer").value(), "F.Cu")
        for field, value, message in (("net", "GHOST", "网络"), ("layers", ["F.SilkS"], "铜层"),
                                      ("kiid", ZONE_ID, "UUID 已存在")):
            altered = deepcopy(operation)
            altered["parameters"][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, message):
                _apply(with_edge, altered)

    def test_copper_zone_uses_legacy_ids_and_fill_thickness_only_in_old_boards(self):
        with_edge = BASE[:-1] + ' (gr_line (layer "Edge.Cuts") (uuid "00000000-0000-4000-8000-000000000008")))'
        legacy = with_edge.replace('20241229', '20211014')
        source = _apply(legacy, add_zone())
        zone = parse(source).children("zone")[-1]
        self.assertEqual(zone.one("tstamp").value(), NEW_ID)
        self.assertEqual(zone.one("layer").value(), "F.Cu")
        self.assertEqual(zone.one("filled_areas_thickness").value(), "no")
        modern = with_edge.replace('(net 0 "") (net 1 "GND")', '').replace('(net 1 "GND")', '(net "GND")')
        modern = modern.replace('(net 1) (net_name "GND")', '(net "GND")').replace('20241229', '20260206')
        zone = parse(_apply(modern, add_zone())).children("zone")[-1]
        self.assertEqual(zone.one("uuid").value(), NEW_ID)
        self.assertEqual(zone.one("net").value(), "GND")
        self.assertEqual(zone.children("net_name"), [])
        self.assertEqual(zone.children("filled_areas_thickness"), [])
        self.assertEqual(_net_name(zone), "GND")

    def test_prepare_preserves_source_and_reports_failed_optional_worker_without_success_status(self):
        path = self._plan([self._replace(), op("refill_zones", {"scope": "all-zones"}, "fill")])
        original = {role: value.read_bytes() for role, value in self.roles.items()}
        tool = self.root / "tool.exe"
        tool.write_bytes(b"tool")
        with patch("easyeda_assist.kicad_board_edit._run_cli"), patch(
                "easyeda_assist.kicad_board_edit.subprocess.run", return_value=SimpleNamespace(returncode=2, stderr="fixture readback failed", stdout="")):
            result = prepare_candidate(path, tool, tool)
        self.assertEqual(result["status"], "failed")
        self.assertIn("readback failed", result["failure"])
        self.assertNotIn("candidate_board_sha256", result)
        self.assertTrue(Path(result["manifest_path"]).is_file())
        for role, value in self.roles.items():
            self.assertEqual(value.read_bytes(), original[role])

    def test_merge_fills_ignores_staging_property_changes_outside_the_filling_scope(self):
        altered = BASE.replace('(property "Reference" "R1")', '(property "Reference" "TAMPER")')
        merged = _merge_fills(BASE, altered)
        self.assertIn('(property "Reference" "R1")', merged)
        self.assertNotIn('TAMPER', merged)

    def test_timeout_records_failure_and_cli_returns_nonzero_without_full_drc_payload(self):
        path = self._plan([self._replace(), op("refill_zones", {"scope": "all-zones"}, "fill")])
        tool = self.root / "tool.exe"
        tool.write_bytes(b"tool")
        import subprocess
        with patch("easyeda_assist.kicad_board_edit._run_cli"), patch(
                "easyeda_assist.kicad_board_edit.subprocess.run", side_effect=subprocess.TimeoutExpired(["fixture"], 45)):
            result = prepare_candidate(path, tool, tool)
        self.assertEqual(result["status"], "failed")
        self.assertIn("45 秒", result["failure"])
        output = io.StringIO()
        with patch("easyeda_assist.cli.prepare_kicad_board_candidate", return_value=result), redirect_stdout(output):
            self.assertEqual(main(["prepare-kicad-board-candidate", str(path), "--kicad-cli", str(tool),
                                   "--kicad-python", str(tool)]), 3)
        summary = json.loads(output.getvalue())
        self.assertIn("failure", summary)
        self.assertNotIn("artifacts", summary)

    def test_geometry_summary_reports_verified_scope_without_dumping_zone_fill_polygons(self):
        result = _candidate_summary({"board_edit_readback": {"footprints_pads_tracks_preserved": True,
            "zones": [{"kiid": ZONE_ID, "filled_polygons": list(range(10000))}], "edge_cuts_count": 4},
            "zones_refilled": True, "non_fill_records_match_plan": True})
        self.assertEqual(result["board_edit"]["zone_count"], 1)
        self.assertEqual(result["board_edit"]["edge_cuts_count"], 4)
        self.assertNotIn("filled_polygons", json.dumps(result))

    def test_review_requires_final_refill_with_remaining_zones_and_allows_last_zone_removal(self):
        path = self._plan([self._replace()])
        with self.assertRaisesRegex(ValueError, "全板 refill_zones"):
            review_plan(path)
        refill = op("refill_zones", {"scope": "all-zones"}, "refill")
        plan = read_json(path)
        plan["operations"].append(refill)
        path.write_text(json.dumps(plan), encoding="utf-8")
        self.assertTrue(review_plan(path)["valid"])
        plan["operations"] = [refill, self._replace()]
        path.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "最后一项"):
            review_plan(path)
        removal = self._replace()
        removal["operation"] = "remove_copper_zone"
        removal["parameters"].pop("outline_nm")
        path = self._plan([removal])
        self.assertTrue(review_plan(path)["valid"])

    def test_staging_fill_merge_preserves_definitions_and_rejects_missing_zone(self):
        edited = _apply(BASE, self._replace())
        merged = _merge_fills(edited, BASE)
        self.assertEqual(_outline(parse(merged).one("zone")), rect(2, 2, 8, 8))
        self.assertEqual(len(parse(merged).one("zone").children("filled_polygon")), 1)
        with self.assertRaisesRegex(ValueError, "改变了铜区 UUID"):
            _merge_fills(edited, '(kicad_pcb)')

    def test_context_and_cli_plan_use_board_provider_without_easyeda(self):
        context = inspect_board(self.roles["board"])
        self.assertEqual(context["zones"][0]["kiid"], ZONE_ID)
        self.assertEqual(context["zones"][0]["outline_nm"], rect())
        self._plan([self._replace(), op("refill_zones", {"scope": "all-zones"}, "fill")])
        output = io.StringIO()
        with patch("easyeda_assist.cli.discover", side_effect=AssertionError("EasyEDA forbidden")), redirect_stdout(output):
            self.assertEqual(main(["kicad-board-context", str(self.roles["board"])]), 0)
        self.assertEqual(json.loads(output.getvalue())["zones"][0]["net"], "GND")


if __name__ == "__main__":
    unittest.main()
