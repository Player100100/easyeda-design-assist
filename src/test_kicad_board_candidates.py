from __future__ import annotations

from pathlib import Path
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from easyeda_assist.cli import _candidate_summary
from easyeda_assist.kicad_footprint_candidates import (_parse_netlist, new_footprint_batch_plan,
                                                       review_footprint_batch_plan,
                                                       new_footprint_autoplace_plan,
                                                       review_footprint_autoplace_plan)
from easyeda_assist.kicad_routing import (_diff, _records, _unconnected_net_names,
                                          _restore_project_settings, _route_status, filter_dsn_networks)
from easyeda_assist.storage import read_json


class KiCadBoardCandidateTests(unittest.TestCase):
    def test_router_does_not_report_success_with_new_warnings_or_parity(self):
        before = {"violations": [], "unconnected_items": [], "schematic_parity": []}
        for group, finding in (("violations", {"severity": "warning", "type": "clearance"}),
                               ("schematic_parity", {"type": "net_conflict"})):
            after = {**before, group: [finding]}
            difference = _diff(_records(before), _records(after))
            with self.subTest(group=group):
                self.assertEqual(_route_status(difference, 0), "candidate_requires_drc_review")
                self.assertEqual(_route_status(difference, 0, selected_nets=["N1"]),
                                 "candidate_requires_drc_review")

    def test_router_requires_connections_in_scope_to_be_complete(self):
        report = {"violations": [], "unconnected_items": [], "schematic_parity": []}
        difference = _diff(_records(report), _records(report))
        self.assertEqual(_route_status(difference, 1), "candidate_requires_drc_review")
        self.assertEqual(_route_status(difference, 0), "candidate_routed_no_new_errors")
        self.assertEqual(_route_status(difference, 1, selected_nets=["N1"],
                                       selected_nets_remaining=["N1"]), "candidate_requires_drc_review")
        self.assertEqual(_route_status(difference, 1, selected_nets=["N1"]),
                         "candidate_selected_nets_routed_no_new_errors")
        self.assertEqual(_route_status(difference, 0, selected_nets=["N1"],
                                       net_parse_error="ambiguous"), "candidate_requires_drc_review")
        self.assertEqual(_route_status(difference, 0, selected_nets=["N1"],
                                       routing_verified=False), "candidate_requires_drc_review")

    def test_router_candidate_archives_and_restores_pcbnew_project_migration(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            candidate = root / "candidate"
            output = root / "output"
            source.mkdir()
            candidate.mkdir()
            output.mkdir()
            project = source / "Fixture.kicad_pro"
            project.write_bytes(b"original project settings")
            (candidate / project.name).write_bytes(b"pcbnew migrated settings")

            changed = _restore_project_settings(project, candidate, output)

            self.assertTrue(changed)
            self.assertEqual((candidate / project.name).read_bytes(), project.read_bytes())
            self.assertEqual((output / "tool-migrated-project.kicad_pro").read_bytes(),
                             b"pcbnew migrated settings")
            self.assertFalse(_restore_project_settings(project, candidate, output))

    def test_netlist_maps_pin_number_to_unique_net_and_unconnected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "netlist.xml"
            path.write_text('''<export><components><comp ref="D1"><value>LED</value>
              <footprint>LED_THT:LED_D3.0mm</footprint></comp></components><nets>
              <net code="1" name="K"><node ref="D1" pin="1"/></net>
              <net code="2" name=""><node ref="D1" pin="2"/></net>
            </nets></export>''', encoding="utf-8")
            result = _parse_netlist(path)
        self.assertEqual(result["D1"]["pins"], {"1": "K", "2": None})
        self.assertEqual(result["D1"]["footprint"], "LED_THT:LED_D3.0mm")

    def test_netlist_rejects_duplicate_pin_assignment_and_unknown_reference(self):
        bad = (
            '<export><components><comp ref="D1"/></components><nets>'
            '<net code="1" name="A"><node ref="D1" pin="1"/></net>'
            '<net code="2" name="B"><node ref="D1" pin="1"/></net></nets></export>',
            '<export><components/><nets><net code="1" name="A"><node ref="U1" pin="1"/></net></nets></export>',
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "netlist.xml"
            for content in bad:
                path.write_text(content, encoding="utf-8")
                with self.subTest(content=content), self.assertRaises(ValueError):
                    _parse_netlist(path)

    def test_routing_difference_preserves_repeated_findings(self):
        before = {"violations": [{"type": "short", "severity": "error"}],
                  "unconnected_items": [{"net": "N1"}, {"net": "N1"}],
                  "schematic_parity": []}
        after = {"violations": [{"type": "short", "severity": "error"},
                                {"type": "clearance", "severity": "warning"}],
                 "unconnected_items": [{"net": "N1"}],
                 "schematic_parity": [{"type": "mismatch"}]}
        difference = _diff(_records(before), _records(after))
        self.assertEqual(difference["added"]["violations"], [
            {"finding": {"severity": "warning", "type": "clearance"}, "count": 1}
        ])
        self.assertEqual(difference["removed"]["unconnected_items"], [
            {"finding": {"net": "N1"}, "count": 1}
        ])
        self.assertEqual(difference["added"]["schematic_parity"], [
            {"finding": {"type": "mismatch"}, "count": 1}
        ])

    def test_footprint_batch_binds_same_target_and_rechecks_child_plan_hashes(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "data")}):
            root = Path(folder)
            target = {"project": "Fixture.kicad_pro", "schematic": "Fixture.kicad_sch",
                      "board": "Fixture.kicad_pcb", "snapshot": "snapshot.json",
                      "snapshot_sha256": "a" * 64}
            plans, reviews = [], {}
            for index, reference in enumerate(("R1", "R2")):
                path = root / f"{reference}.json"
                path.write_text(json.dumps({"id": reference}), encoding="utf-8")
                plans.append(path)
                reviews[path.resolve()] = {
                    "target": target,
                    "placement": {"reference": reference, "value": "10k", "symbol_uuid": f"uuid-{index}",
                                  "position_mm": {"x": 10 + index, "y": 10}, "rotation_deg": 0,
                                  "pad_nets": {"1": "A", "2": "B"}},
                    "library": {"path": str(root / "Resistor_THT.pretty"), "nickname": "Resistor_THT",
                                "footprint_name": "R_Axial_DIN0207", "module_sha256": "b" * 64},
                }
            with patch("easyeda_assist.kicad_footprint_candidates.review_footprint_plan",
                       side_effect=lambda path: reviews[Path(path).resolve()]):
                batch_path = new_footprint_batch_plan(plans)
                checked = review_footprint_batch_plan(batch_path)
                auto_path = new_footprint_autoplace_plan(batch_path, grid_mm=2.54,
                                                         edge_margin_mm=2, footprint_clearance_mm=0.5)
                auto_checked = review_footprint_autoplace_plan(auto_path)
                with self.assertRaisesRegex(ValueError, "旋转候选"):
                    new_footprint_autoplace_plan(batch_path, rotations_deg=(45,))
            batch = read_json(batch_path)
            auto = read_json(auto_path)
            self.assertEqual(checked["valid"], True)
            self.assertEqual([item["placement"]["reference"] for item in checked["placements"]], ["R1", "R2"])
            self.assertTrue(all(len(item["plan_sha256"]) == 64 for item in batch["entries"]))
            self.assertTrue(auto_checked["valid"])
            self.assertEqual(auto_checked["batch_plan_sha256"], checked["plan_sha256"])
            self.assertEqual(auto["options"]["grid_mm"], 2.54)
            self.assertEqual(len(auto["options"]["rotations_deg"]), 4)

            plans[0].write_text('{"id":"tampered"}', encoding="utf-8")
            with patch("easyeda_assist.kicad_footprint_candidates.review_footprint_plan",
                       side_effect=lambda path: reviews[Path(path).resolve()]):
                with self.assertRaisesRegex(ValueError, "单器件计划已变化"):
                    review_footprint_batch_plan(batch_path)

    def test_footprint_batch_rejects_duplicate_references_or_different_sources(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "data")}):
            root = Path(folder)
            paths = []
            reviews = {}
            for index in range(2):
                path = root / f"{index}.json"
                path.write_text(json.dumps({"id": index}), encoding="utf-8")
                paths.append(path)
                reviews[path.resolve()] = {"target": {"snapshot_sha256": "a" * 64},
                                           "placement": {"reference": "R1"}, "library": {}}
            with patch("easyeda_assist.kicad_footprint_candidates.review_footprint_plan",
                       side_effect=lambda path: reviews[Path(path).resolve()]):
                with self.assertRaisesRegex(ValueError, "重复"):
                    new_footprint_batch_plan(paths)
                reviews[paths[1].resolve()]["target"] = {"snapshot_sha256": "c" * 64}
                reviews[paths[1].resolve()]["placement"]["reference"] = "R2"
                with self.assertRaisesRegex(ValueError, "相同"):
                    new_footprint_batch_plan(paths)

    def test_candidate_cli_summary_omits_full_drc_payload_but_keeps_counts_and_manifest(self):
        report = {"kind": "kicad-footprint-batch-candidate", "status": "candidate_batch_placed_no_new_drc_errors",
                  "plan_sha256": "a" * 64, "candidate_board": "candidate.kicad_pcb",
                  "candidate_board_sha256": "b" * 64, "manifest_path": "manifest.json",
                  "manifest_sha256": "c" * 64, "writes_original": False, "writes_editor": False,
                  "readbacks": [{"reference": "D1", "position_mm": {"x": 1, "y": 2}, "rotation_deg": 0,
                                  "pad_nets": {"1": "A", "2": "B"}},
                                {"reference": "D2", "position_mm": {"x": 3, "y": 4}, "rotation_deg": 90,
                                 "pad_nets": {"1": "C", "2": "D"}}],
                  "drc": {"before": {"violations": [{"severity": "error"}, {"severity": "warning"}],
                                     "unconnected_items": [{"id": 1}], "schematic_parity": []},
                          "after": {"violations": [{"severity": "error"}],
                                    "unconnected_items": [], "schematic_parity": []},
                          "difference": {"added": {"violations": [{"finding": {"severity": "warning"}, "count": 1}],
                                                  "unconnected_items": []},
                                         "removed": {"unconnected_items": [{"count": 1}]}}},
                  "errors_added": []}
        summary = _candidate_summary(report)
        self.assertEqual(summary["placed_references"], ["D1", "D2"])
        self.assertEqual(summary["placed_components"], [
            {"reference": "D1", "position_mm": {"x": 1, "y": 2}, "rotation_deg": 0},
            {"reference": "D2", "position_mm": {"x": 3, "y": 4}, "rotation_deg": 90},
        ])
        self.assertEqual(summary["drc"]["before"], {"errors": 1, "warnings": 1,
                                                     "unconnected": 1, "schematic_parity": 0})
        self.assertEqual(summary["drc"]["added_warnings"], 1)
        self.assertEqual(summary["drc"]["removed_unconnected"], 1)
        self.assertEqual(summary["manifest_path"], "manifest.json")
        self.assertNotIn("difference", summary["drc"])
        self.assertNotIn("readbacks", summary)
        report["routing"] = {"scope": "selected-nets", "selected_nets": [f"N{i}" for i in range(100)]}
        report["selected_nets_routed"] = [f"N{i}" for i in range(100)]
        report["unselected_track_nets_checked"] = [f"U{i}" for i in range(10000)]
        report["autoplace"] = {"algorithm": "deterministic-net-anchor-grid-search", "placement_count": 2,
                               "options": {"grid_mm": 2.54}}
        bounded = _candidate_summary(report)
        self.assertEqual(bounded["routing"]["selected_net_count"], 100)
        self.assertEqual(len(bounded["routing"]["selected_nets_preview"]), 10)
        self.assertEqual(len(bounded["selected_nets_routed"]), 10)
        self.assertEqual(bounded["unselected_track_net_count"], 10000)
        self.assertEqual(bounded["autoplace"]["placement_count"], 2)
        self.assertNotIn("unselected_track_nets_checked", bounded)

    def test_specctra_filter_keeps_only_requested_net_definitions_and_other_sections(self):
        dsn = '''(pcb "C:\\Users\\fixture (board).dsn"
          (parser (string_quote ") (host_cad "test"))
          (network
            (net "Net-(J1-Pad1)" (pins J1-1 J2-1))
            (net "Net-(J1-Pad2)" (pins J1-2 J2-2)))
          (wiring (wire (path F.Cu 100 0 0 1 1))))
        '''
        filtered, report = filter_dsn_networks(dsn, ["Net-(J1-Pad2)"])
        self.assertIn('(net "Net-(J1-Pad2)"', filtered)
        self.assertNotIn('(net "Net-(J1-Pad1)"', filtered)
        self.assertIn('(wiring (wire', filtered)
        self.assertEqual(report["network_definitions_before"], 2)
        self.assertEqual(report["network_definitions_after"], 1)
        self.assertEqual(report["network_definitions_removed"], 1)
        with self.assertRaisesRegex(ValueError, "不在 KiCad 导出"):
            filter_dsn_networks(dsn, ["UNKNOWN"])

    def test_unconnected_net_names_requires_each_drc_item_to_resolve_one_network(self):
        report = {"unconnected_items": [{"items": [
            {"description": "J1 pad [N1]"}, {"description": "J2 pad [N1]"}]}]}
        self.assertEqual(_unconnected_net_names(report), {"N1"})
        with self.assertRaisesRegex(ValueError, "唯一识别"):
            _unconnected_net_names({"unconnected_items": [{"items": [{"description": "missing name"}]}]})


if __name__ == "__main__":
    unittest.main()
