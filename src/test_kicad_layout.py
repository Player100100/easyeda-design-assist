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

from easyeda_assist.cli import main, _candidate_summary
from easyeda_assist.kicad_layout import new_plan, review_plan
from easyeda_assist.kicad_layout_solver import solve, _box, _overlap, _route_metrics, _segment_conflict
from easyeda_assist.storage import digest, read_json


def part(reference, x, y, *, fixed=False, size=1):
    half = round(size * 500_000)
    variants = {str(angle): {"box": [-half, -half, half, half], "pads": [{"net": "N", "x": 0, "y": 0}]}
                for angle in (0, 90, 180, 270)}
    for variant in variants.values():
        for index, pad in enumerate(variant["pads"]):
            pad["number"] = str(index + 1)
            pad["kiid"] = f"{reference}-pad-{index + 1}"
    return {"reference": reference, "fixed": fixed, "variants": variants,
            "initial": {"x": round(x * 1_000_000), "y": round(y * 1_000_000), "angle": 0}}


OPTIONS = {"grid_mm": 1, "edge_margin_mm": 1, "footprint_clearance_mm": 0.5,
           "rotations_deg": [0, 90, 180, 270], "max_passes": 2, "fixed_references": ["J1"]}


class KiCadLayoutSolverTests(unittest.TestCase):
    def test_layout_reduces_wirelength_and_keeps_all_parts_inside_without_overlap(self):
        model = {"bounds": [0, 0, 20_000_000, 20_000_000],
                 "parts": [part("J1", 2, 2, fixed=True), part("R1", 18, 18), part("R2", 17, 17)]}
        original = deepcopy(model)
        first = solve(model, OPTIONS)
        self.assertEqual(first, solve(model, OPTIONS))
        self.assertEqual(model, original)
        self.assertEqual(first["placements"]["J1"], model["parts"][0]["initial"])
        self.assertLess(first["final_hpwl_nm"], first["initial_hpwl_nm"])
        self.assertLessEqual(first["final_hpwl_nm"], first["packed_hpwl_nm"])
        boxes = [_box(item, first["placements"][item["reference"]]) for item in model["parts"]]
        for index, box in enumerate(boxes):
            self.assertTrue(all(1_000_000 <= value <= 19_000_000 for value in box))
            self.assertFalse(any(_overlap(box, other, 500_000) for other in boxes[index + 1:]))
        self.assertEqual(set(first["moved_references"]), {"R1", "R2"})

    def test_impossible_packing_stops_instead_of_returning_overlapping_placement(self):
        model = {"bounds": [0, 0, 5_000_000, 5_000_000],
                 "parts": [part("J1", 2.5, 2.5, fixed=True, size=5), part("U1", 2, 2, size=2)]}
        with self.assertRaisesRegex(ValueError, "找不到满足"):
            solve(model, OPTIONS)

    def test_huge_grid_search_is_bounded_before_allocating_unlimited_candidates(self):
        model = {"bounds": [0, 0, 2_000_000_000, 2_000_000_000],
                 "parts": [part("J1", 2, 2, fixed=True), part("U1", 20, 20)]}
        with self.assertRaisesRegex(ValueError, "100000"):
            solve(model, OPTIONS)

    def test_all_fixed_board_does_not_claim_layout_optimization(self):
        model = {"bounds": [0, 0, 10_000_000, 10_000_000], "parts": [part("J1", 2, 2, fixed=True)]}
        with self.assertRaisesRegex(ValueError, "没有可移动"):
            solve(model, OPTIONS)

    def test_route_intents_measure_same_layer_crossings_and_bundle_order(self):
        left = part("J1", 2, 5, fixed=True)
        right = part("J2", 8, 5, fixed=True)
        left["variants"]["0"]["pads"] = [
            {"number": "1", "kiid": "j1-1", "net": "A", "x": 0, "y": -1_000_000},
            {"number": "2", "kiid": "j1-2", "net": "B", "x": 0, "y": 1_000_000},
        ]
        right["variants"]["0"]["pads"] = [
            {"number": "1", "kiid": "j2-1", "net": "A", "x": 0, "y": 1_000_000},
            {"number": "2", "kiid": "j2-2", "net": "B", "x": 0, "y": -1_000_000},
        ]
        state = {"J1": left["initial"], "J2": right["initial"]}
        intents = [
            {"net": "A", "source": {"reference": "J1", "pad": "1", "pad_kiid": "j1-1"},
             "target": {"reference": "J2", "pad": "1", "pad_kiid": "j2-1"},
             "priority": 100, "layer": "F.Cu", "bundle": "DATA", "source_order": 0, "target_order": 1},
            {"net": "B", "source": {"reference": "J1", "pad": "2", "pad_kiid": "j1-2"},
             "target": {"reference": "J2", "pad": "2", "pad_kiid": "j2-2"},
             "priority": 100, "layer": "F.Cu", "bundle": "DATA", "source_order": 1, "target_order": 0},
        ]
        metrics = _route_metrics([left, right], state, intents, 0)
        self.assertEqual(metrics["bundle_inversions"], 1)
        self.assertEqual(metrics["crossings"], 0)
        self.assertGreater(metrics["overlaps"], 0)
        self.assertEqual(_segment_conflict(((0, 0), (10, 0)), ((5, -5), (5, 5))), (True, False))

    def test_route_intents_count_encroachment_and_obstacle_length(self):
        source = part("J1", 2, 5, fixed=True)
        target = part("J2", 8, 5, fixed=True)
        obstacle = part("U1", 5, 5, size=1)
        intent = {"net": "N", "source": {"reference": "J1", "pad": "1", "pad_kiid": "J1-pad-1"},
                  "target": {"reference": "J2", "pad": "1", "pad_kiid": "J2-pad-1"},
                  "priority": 10, "layer": "F.Cu"}
        metrics = _route_metrics([source, target, obstacle],
                                 {item["reference"]: item["initial"] for item in (source, target, obstacle)},
                                 [intent], 0)
        self.assertEqual(metrics["obstructed_routes"], 1)
        self.assertGreater(metrics["routes"][0]["obstruction_length_nm"], 0)

    def test_route_aware_layout_moves_a_non_endpoint_footprint_out_of_the_route(self):
        source = part("J1", 2, 10, fixed=True)
        target = part("J2", 18, 10, fixed=True)
        obstacle = part("U1", 10, 10, size=1)
        source["variants"]["0"]["pads"][0]["kiid"] = "J1-A"
        source["variants"]["0"]["pads"][0]["number"] = "1"
        source["variants"]["0"]["pads"][0]["net"] = "A"
        target["variants"]["0"]["pads"][0]["kiid"] = "J2-A"
        target["variants"]["0"]["pads"][0]["number"] = "1"
        target["variants"]["0"]["pads"][0]["net"] = "A"
        intent = {"net": "A", "source": {"reference": "J1", "pad": "1", "pad_kiid": "J1-A"},
                  "target": {"reference": "J2", "pad": "1", "pad_kiid": "J2-A"},
                  "priority": 100, "layer": "F.Cu"}
        options = {**OPTIONS, "route_intents": [intent]}
        model = {"bounds": [0, 0, 20_000_000, 20_000_000], "parts": [source, target, obstacle]}
        result = solve(model, options)
        self.assertNotEqual(result["placements"]["U1"], obstacle["initial"])
        self.assertEqual(result["final_route_metrics"]["obstructed_routes"], 0)


class KiCadLayoutPlanTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        environment = patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(self.root / "data")})
        environment.start()
        self.addCleanup(environment.stop)
        self.project_dir = self.root / "board"
        self.project_dir.mkdir()
        self.roles = {}
        for role, suffix in (("project", "kicad_pro"), ("schematic", "kicad_sch"), ("board", "kicad_pcb")):
            path = self.project_dir / ("Fixture." + suffix)
            path.write_bytes(role.encode())
            self.roles[role] = path
        self.roles["board"].write_bytes(b'(kicad_pcb (net 1 "N") '
                                        b'(footprint "Test" (property "Reference" "J1") '
                                        b'(pad "1" smd rect (net 1 "N") (uuid "j1-pad"))) '
                                        b'(footprint "Test" (property "Reference" "R1") '
                                        b'(pad "1" smd rect (net 1 "N") (uuid "r1-pad"))))')
        self.capture = self.root / "snapshot"
        self.capture.mkdir()
        artifacts = []
        for name in ("netlist.xml", "erc.json", "drc.json"):
            path = self.capture / name
            path.write_bytes(b"{}")
            artifacts.append({"file": name, "sha256": digest(path)})
        self.snapshot = self.capture / "snapshot.json"
        self.snapshot.write_text(json.dumps({"schema_version": 1, "backend": "kicad", "capture_state": "disk_files",
            "inputs": {role: {"file": path.name, "sha256": digest(path)} for role, path in self.roles.items()},
            "board": {"counts": {"tracks": 0, "vias": 0, "zones": 0, "footprints": 2},
                      "footprints": [{"reference": "J1"}, {"reference": "R1"}], "net_names": ["N"]},
            "artifacts": artifacts}), encoding="utf-8")

    def _new(self, **options):
        return new_plan(self.snapshot, **self.roles, fixed_references=["J1"], **options)

    def test_plan_binds_source_inventory_and_fixed_reference_before_generating_candidate(self):
        path = self._new()
        reviewed = review_plan(path)
        self.assertTrue(reviewed["valid"])
        self.assertEqual(reviewed["options"]["fixed_references"], ["J1"])
        self.assertEqual(reviewed["footprint_count"], 2)
        (self.project_dir / "extra.kicad_sch").write_bytes(b"new child")
        with self.assertRaisesRegex(ValueError, "inventory 已变化"):
            review_plan(path)

    def test_layout_rejects_existing_tracks_vias_or_zones(self):
        original = read_json(self.snapshot)
        for kind in ("tracks", "vias", "zones"):
            snapshot = deepcopy(original)
            snapshot["board"]["counts"][kind] = 1
            self.snapshot.write_text(json.dumps(snapshot), encoding="utf-8")
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "已布线/铺铜"):
                self._new()

    def test_layout_rejects_unknown_fixed_refs_invalid_grid_and_unbounded_passes(self):
        with self.assertRaisesRegex(ValueError, "固定位号"):
            new_plan(self.snapshot, **self.roles, fixed_references=["MISSING"])
        for options in ({"grid_mm": float("nan")}, {"grid_mm": 0.01}, {"max_passes": 100}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self._new(**options)

    def test_route_intent_is_bound_to_exact_net_and_pad_kiid_shape(self):
        intent = {"net": "N", "source": {"reference": "J1", "pad": "1", "pad_kiid": "j1-pad"},
                  "target": {"reference": "R1", "pad": "1", "pad_kiid": "r1-pad"},
                  "priority": 100, "layer": "F.Cu"}
        path = self._new(route_intents=[intent])
        self.assertEqual(review_plan(path)["options"]["route_intents"], [intent])
        with self.assertRaisesRegex(ValueError, "不在绑定快照"):
            self._new(route_intents=[{**intent, "net": "GUESSED_NET"}])
        with self.assertRaisesRegex(ValueError, "焊盘 KIID"):
            self._new(route_intents=[{**intent, "target": {"reference": "R1", "pad": "1"}}])
        with self.assertRaisesRegex(ValueError, "绑定快照中的网络"):
            self._new(route_intents=[{**intent, "net": "OTHER"}])

    def test_cli_layout_plan_and_summary_are_bounded_and_do_not_touch_easyeda(self):
        arguments = ["new-kicad-layout-plan", str(self.snapshot), "--fixed-reference", "J1"]
        for role, path in self.roles.items():
            arguments.extend(["--" + role, str(path)])
        route_intents_path = self.root / "route-intents.json"
        route_intents = [{"net": "N", "source": {"reference": "J1", "pad": "1", "pad_kiid": "j1-pad"},
                          "target": {"reference": "R1", "pad": "1", "pad_kiid": "r1-pad"},
                          "priority": 90, "layer": "F.Cu"}]
        route_intents_path.write_text(json.dumps(route_intents), encoding="utf-8")
        arguments.extend(["--route-intents", str(route_intents_path)])
        output = io.StringIO()
        with patch("easyeda_assist.cli.discover", side_effect=AssertionError("must not connect EasyEDA")), redirect_stdout(output):
            self.assertEqual(main(arguments), 0)
        result = json.loads(output.getvalue())
        self.assertTrue(Path(result["plan_path"]).is_file())
        self.assertEqual(review_plan(result["plan_path"])["options"]["route_intents"], route_intents)
        summary = _candidate_summary({"layout": {"algorithm": "hpwl", "placements": {"large": "secret"},
                                                   "fixed_references": [f"J{x}" for x in range(200)],
                                                    "initial_hpwl_nm": 100, "final_hpwl_nm": 80},
                                      "routeability": {"proxy_only": True, "requires_detailed_routing": True,
                                                       "route_intents_sha256": "abc",
                                                       "metrics": {"route_intents": 1, "routes": [{"net": "N",
                                                           "path_nm": [[0, 0], [1, 0]]}]}}})
        self.assertEqual(summary["layout"]["final_hpwl_nm"], 80)
        self.assertNotIn("placements", summary["layout"])
        self.assertEqual(summary["layout"]["fixed_references_count"], 200)
        self.assertEqual(len(summary["layout"]["fixed_references"]), 50)
        self.assertEqual(summary["routeability"]["route_intents"], 1)
        self.assertNotIn("path_nm", summary["routeability"]["route_preview"][0])


if __name__ == "__main__":
    unittest.main()
