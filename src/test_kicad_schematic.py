from __future__ import annotations

import json
import unittest

from easyeda_assist.kicad_sexpr import parse
from easyeda_assist.kicad_schematic import (_apply, _symbols, inspect_schematic, new_plan, review_plan)
from easyeda_assist.kicad_schematic_readability import analyze, compare_reports, policy
from easyeda_assist.storage import read_json


FIXTURE = '''(kicad_sch (version 20211123) (uuid "root") (paper "A4")
 (lib_symbols (symbol "Device:R" (property "Reference" "R" (id 0) (at 12 20 90) (effects (font (size 1 1))))
  (property "Value" "R" (id 1) (at 10 20 90) (effects (font (size 1 1))))
  (property "Footprint" "" (id 2) (at 9 20 90) (effects (font (size 1 1))) )
  (property "Datasheet" "~" (id 3) (at 10 20 0) (effects (font (size 1 1))))
  (symbol "R_1_1" (pin passive line (at 0 2.54 270) (length 1.27) (name "~") (number "1")))))
 (symbol (lib_id "Device:R") (at 10 20 90) (unit 1) (uuid "symbol-1")
  (property "Reference" "R1" (id 0) (at 12 20 0) (effects (font (size 1 1))))
  (property "Value" "47" (id 1) (at 10 20 0) (effects (font (size 1 1))))
  (property "Footprint" "THT:R" (id 2) (at 9 20 0) (effects (font (size 1 1))))
  (property "Datasheet" "~" (id 3) (at 10 20 0) (effects (font (size 1 1))))
  (pin "1" (uuid "pin-1")))
 (sheet_instances (path "/" (page "1")))
 (symbol_instances (path "/symbol-1" (reference "R1") (unit 1) (value "47") (footprint "THT:R"))))'''


def operation(kind, params):
    return {"operation": kind, "parameters": params}


class KiCadSchematicTests(unittest.TestCase):
    def test_readability_report_detects_small_text_missing_blocks_and_is_explicitly_advisory(self):
        source = _apply(FIXTURE, operation("clone_symbol", {
            "reference": "R1", "uuid": "symbol-1", "new_reference": "R2", "value": "10k",
            "at": {"x_mm": 30, "y_mm": 40}
        }))
        result = analyze(source)
        self.assertEqual(result["page"]["size"], "A4")
        self.assertEqual(result["metrics"]["symbols"], 2)
        self.assertEqual(result["coverage"], "estimated")
        self.assertEqual(result["visual_review"], "pending")
        self.assertIn("functional_blocks_unspecified", result["counts_by_code"])
        self.assertFalse(result["engineering_verified"])

    def test_readability_policy_rejects_invalid_grid_blocks_and_unknown_fields(self):
        for value in ({"grid_mm": 0}, {"preferred_max_paper": "letter"}, {"extra": True},
                      {"blocks": [{"id": "power", "title": "Power", "bounds_mm": [0, 1, 0, 2],
                                   "references": ["R9"]}]}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                policy(value)

    def test_strict_readability_delta_blocks_new_overlaps_and_incomplete_checks(self):
        from copy import deepcopy
        before = analyze(FIXTURE, {"mode": "strict"})
        self.assertFalse(before["policy_passed"])  # existing defects remain visible
        self.assertTrue(compare_reports(before, before)["policy_passed"])
        source = _apply(FIXTURE, operation("add_text", {
            "at": {"x_mm": 10, "y_mm": 20}, "text": "OVERLAP"
        }))
        after = analyze(source, {"mode": "strict"})
        diff = compare_reports(before, after)
        self.assertFalse(diff["policy_passed"])
        self.assertTrue(diff["introduced_findings"])
        incomplete = deepcopy(before)
        incomplete["findings_truncated"] = True
        self.assertFalse(compare_reports(incomplete, incomplete)["policy_passed"])

    def test_explicit_functional_blocks_titles_reserves_and_portrait_page(self):
        source = _apply(FIXTURE, operation("add_functional_block", {
            "start": {"x_mm": 1, "y_mm": 1}, "end": {"x_mm": 40, "y_mm": 40}, "title": "Power"
        }))
        settings = {"blocks": [{"id": "power", "title": "Power", "bounds_mm": [1, 1, 40, 40],
                                "references": ["R1"]}], "reserved_rectangles_mm": [[9, 18, 14, 23]]}
        result = analyze(source.replace('(paper "A4")', '(paper "A4" portrait)'), settings)
        self.assertEqual((result["page"]["width_mm"], result["page"]["height_mm"]), (210, 297))
        self.assertIn("reserved_area", result["counts_by_code"])
        self.assertNotIn("functional_block_annotation", result["counts_by_code"])
        settings["blocks"][0]["bounds_mm"] = [2, 2, 250, 200]
        self.assertIn("functional_block_reserved_area", analyze(source, settings)["counts_by_code"])
        settings["blocks"][0]["references"] = ["R9"]
        settings["blocks"][0]["bounds_mm"] = [1, 1, 40, 40]
        with self.assertRaisesRegex(ValueError, "位号不存在"):
            analyze(source, settings)
        analyze(source, settings, baseline=True)  # a planned new symbol may be absent from before

    def test_cli_readability_is_read_only_and_routes_through_kicad_provider(self):
        import io
        from contextlib import redirect_stdout
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from easyeda_assist.cli import main
        with TemporaryDirectory() as folder:
            path = Path(folder) / "Board.kicad_sch"
            path.write_bytes(FIXTURE.encode("utf-8"))
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["review-kicad-schematic-readability", str(path)]), 0)
            self.assertEqual(path.read_bytes(), FIXTURE.encode("utf-8"))
            self.assertFalse(json.loads(output.getvalue())["writes_original"])

    def test_candidate_keeps_visual_and_electrical_gates_independent(self):
        import os
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from easyeda_assist.kicad_schematic import prepare_candidate
        with TemporaryDirectory() as folder:
            base = Path(folder)
            inputs = base / "inputs"
            inputs.mkdir()
            project, schematic, tool = inputs / "Board.kicad_pro", inputs / "Board.kicad_sch", base / "cli.exe"
            project.write_text("{}", encoding="utf-8")
            schematic.write_bytes(FIXTURE.encode("utf-8"))
            tool.touch()
            for mode, changed_net, expected in (("strict", False, "needs_review"),
                                                 ("advisory", False, "electrical_checks_passed_visual_review_pending"),
                                                 ("advisory", True, "needs_review")):
                def reports(_tool, _schematic, output):
                    output.mkdir(parents=True)
                    net = "BROKEN" if changed_net and output.name == "after" else "NET"
                    (output / "netlist.xml").write_text(
                        '<export><components><comp ref="R1"><value>47</value><footprint>THT:R</footprint>'
                        '<datasheet>~</datasheet></comp></components><nets><net name="' + net +
                        '"><node ref="R1" pin="1"/></net></nets></export>', encoding="utf-8")
                    (output / "erc.json").write_text('{"sheets":[]}', encoding="utf-8")
                with self.subTest(mode=mode, changed_net=changed_net), \
                        patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(base / "data")}), \
                        patch("easyeda_assist.kicad_schematic._reports", side_effect=reports):
                    plan_path = new_plan(project, schematic, "title candidate test", layout_only=True,
                                         readability_policy={"mode": mode})
                    plan = read_json(plan_path)
                    plan["operations"] = [{"id": "title", "operation": "add_text", "rationale": "visibility test",
                                           "parameters": {"at": {"x_mm": 10, "y_mm": 20}, "text": "OVERLAP"}}]
                    plan_path.write_text(json.dumps(plan), encoding="utf-8")
                    result = prepare_candidate(plan_path, tool)
                    self.assertEqual(result["status"], expected, result.get("failure"))
                    self.assertEqual(result["comparison"]["pin_nets_match_declared_changes"], not changed_net)
                    manifest = Path(result["manifest_path"])
                    files = {a["file"] for a in read_json(manifest)["artifacts"]}
                    self.assertTrue({"before/readability.json", "after/readability.json"} <= files)
                    self.assertEqual(schematic.read_bytes(), FIXTURE.encode("utf-8"))

    def test_layout_helpers_edit_only_page_frame_and_symbol_field_geometry(self):
        framed = _apply(FIXTURE, operation("add_functional_block", {
            "start": {"x_mm": 1, "y_mm": 1}, "end": {"x_mm": 40, "y_mm": 40}, "title": "Power"
        }))
        self.assertEqual(len(parse(framed).children("rectangle")), 1)
        self.assertEqual(parse(framed).children("text")[0].value(), "Power")
        paper = _apply(FIXTURE, operation("set_paper", {
            "before": {"size": "A4", "portrait": False}, "after": {"size": "A3", "portrait": False}
        }))
        self.assertEqual(parse(paper).one("paper").value(), "A3")
        positioned = _apply(FIXTURE, operation("set_symbol_field_position", {
            "reference": "R1", "uuid": "symbol-1", "field": "Value",
            "before": {"x_mm": 10, "y_mm": 20, "rotation_deg": 0},
            "after": {"x_mm": 15, "y_mm": 17, "rotation_deg": 90}
        }))
        node = _symbols(parse(positioned))["R1"]
        value_prop = next(p for p in node.children("property") if p.value() == "Value")
        self.assertEqual([value_prop.one("at").value(i) for i in (1, 2, 3)], ["15", "17", "90"])

    def test_layout_only_intent_does_not_allow_connectivity_edits(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            project = Path(folder) / "Board.kicad_pro"
            schematic = Path(folder) / "Board.kicad_sch"
            project.write_text("{}", encoding="utf-8")
            schematic.write_text(FIXTURE, encoding="utf-8")
            plan_path = new_plan(project, schematic, "rearrange title and paper", layout_only=True)
            plan = read_json(plan_path)
            plan["operations"] = [operation("add_text", {
                "at": {"x_mm": 1.27, "y_mm": 1.27}, "text": "Functional view"
            })]
            plan["operations"][0].update(id="title", rationale="improve page navigation")
            plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            self.assertTrue(review_plan(plan_path)["valid"])
            plan["expected_pin_net_changes"]["R1.1"] = {"before": None, "after": "NET"}
            plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "layout_only"):
                review_plan(plan_path)
        with self.assertRaisesRegex(ValueError, "正交"):
            _apply(FIXTURE, operation("add_text", {
                "at": {"x_mm": 10, "y_mm": 20}, "text": "Title", "rotation_deg": 45
            }))

    def test_context_reads_existing_symbols_without_guessing_connectivity(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            path = Path(folder) / "Board.kicad_sch"
            path.write_text(FIXTURE, encoding="utf-8")
            result = inspect_schematic(path)
        self.assertEqual(result["capture_state"], "disk_files")
        self.assertEqual(result["symbols"][0]["properties"]["Value"], "47")
        self.assertIn("不从坐标推断网络", result["limitations"][0])

    def test_property_edit_keeps_symbol_instance_net_metadata_consistent(self):
        source = _apply(FIXTURE, operation("set_symbol_property", {
            "reference": "R1", "uuid": "symbol-1", "field": "Value", "before": "47", "after": "1k\" test"
        }))
        root = parse(source)
        symbol = _symbols(root)["R1"]
        self.assertEqual(next(x for x in symbol.children("property") if x.value() == "Value").value(2), '1k" test')
        self.assertEqual(root.one("symbol_instances").one("path").one("value").value(), '1k" test')

    def test_move_and_rotate_preserve_property_offsets_and_unique_identity(self):
        moved = _apply(FIXTURE, operation("move_symbol", {
            "reference": "R1", "uuid": "symbol-1", "before": {"x_mm": 10, "y_mm": 20},
            "after": {"x_mm": 11, "y_mm": 22}
        }))
        node = _symbols(parse(moved))["R1"]
        self.assertEqual([node.one("at").value(i) for i in (1, 2)], ["11", "22"])
        reference = next(item for item in node.children("property") if item.value() == "Reference")
        self.assertEqual([reference.one("at").value(i) for i in (1, 2)], ["13", "22"])
        rotated = _apply(FIXTURE, operation("rotate_symbol", {
            "reference": "R1", "uuid": "symbol-1", "before": 90, "after": 270
        }))
        self.assertEqual(_symbols(parse(rotated))["R1"].one("at").value(3), "270")

    def test_clone_adds_unique_reference_and_stable_netlist_identity(self):
        cloned = _apply(FIXTURE, operation("clone_symbol", {
            "reference": "R1", "uuid": "symbol-1", "new_reference": "R2",
            "value": "10k", "at": {"x_mm": 30, "y_mm": 40}
        }))
        root = parse(cloned)
        self.assertEqual(set(_symbols(root)), {"R1", "R2"})
        self.assertNotEqual(_symbols(root)["R1"].one("uuid").value(), _symbols(root)["R2"].one("uuid").value())
        instances = root.one("symbol_instances").children("path")
        self.assertEqual(len(instances), 2)
        self.assertEqual({item.one("reference").value() for item in instances}, {"R1", "R2"})

    def test_add_wire_label_junction_text_and_rectangle_generates_unique_ids(self):
        cases = [
            operation("add_wire", {"start": {"x_mm": 10, "y_mm": 20}, "end": {"x_mm": 10, "y_mm": 25}}),
            operation("add_label", {"at": {"x_mm": 10, "y_mm": 20}, "text": "NET_A"}),
            operation("add_junction", {"at": {"x_mm": 10, "y_mm": 20}}),
            operation("add_text", {"at": {"x_mm": 10, "y_mm": 20}, "text": "Note"}),
            operation("add_rectangle", {"start": {"x_mm": 1, "y_mm": 1}, "end": {"x_mm": 3, "y_mm": 4}}),
        ]
        source = FIXTURE
        for item in cases:
            source = _apply(source, item)
        root = parse(source)
        self.assertEqual(len(root.children("wire")), 1)
        self.assertEqual(len(root.children("label")), 1)
        self.assertEqual(len(root.children("junction")), 1)
        self.assertEqual(len(root.children("text")), 1)
        self.assertEqual(len(root.children("rectangle")), 1)
        self.assertEqual(len({node.one("uuid").value() for kind in ("wire", "label", "junction", "rectangle")
                             for node in root.children(kind)}), 4)

    def test_scope_refuses_out_of_scope_operations_and_baseline_mismatch(self):
        with self.assertRaisesRegex(ValueError, "before"):
            _apply(FIXTURE, operation("set_symbol_property", {
                "reference": "R1", "uuid": "symbol-1", "field": "Value", "before": "wrong", "after": "new"
            }))
        with self.assertRaisesRegex(ValueError, "镜像"):
            _apply(FIXTURE.replace('(symbol (lib_id', '(symbol (mirror x) (lib_id', 1), operation("clone_symbol", {
                "reference": "R1", "uuid": "symbol-1", "new_reference": "R2", "value": "10k",
                "at": {"x_mm": 30, "y_mm": 40}
            }))
        with self.assertRaisesRegex(ValueError, "正交"):
            _apply(FIXTURE, operation("add_wire", {
                "start": {"x_mm": 1, "y_mm": 2}, "end": {"x_mm": 3, "y_mm": 4}
            }))

    def test_add_library_symbol_binds_definition_pin_uuids_and_global_nets(self):
        from hashlib import sha256
        from pathlib import Path
        from tempfile import TemporaryDirectory

        library_text = '''(kicad_symbol_lib (version 20211123)
 (symbol "Cap" (pin_numbers hide) (pin_names (offset 0)) (in_bom yes) (on_board yes)
  (property "Reference" "C" (id 0) (at 0 1 0) (effects (font (size 1 1))))
  (property "Value" "C" (id 1) (at 0 -1 0) (effects (font (size 1 1))))
  (property "Footprint" "" (id 2) (at 0 0 0) (effects (font (size 1 1)) hide))
  (property "Datasheet" "" (id 3) (at 0 0 0) (effects (font (size 1 1)) hide))
  (symbol "Cap_0_1" (polyline (pts (xy -1 0) (xy 1 0)) (stroke (width 0.2) (type default)) (fill (type none))))
  (symbol "Cap_1_1"
   (pin passive line (at 0 2.54 270) (length 1.27) (name "") (number "1"))
   (pin passive line (at 0 -2.54 90) (length 1.27) (name "") (number "2")))))'''
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project_dir = root / "project"
            project_dir.mkdir()
            project = project_dir / "Board.kicad_pro"
            schematic = project_dir / "Board.kicad_sch"
            library = root / "Device.kicad_sym"
            project.write_text("{}", encoding="utf-8")
            schematic.write_text(FIXTURE, encoding="utf-8")
            library.write_text(library_text, encoding="utf-8")
            data = root / "data"
            plan_path = new_plan(project, schematic, "add a capacitor", symbol_libraries=[
                {"nickname": "Device", "path": str(library)}
            ])
            plan = read_json(plan_path)
            plan["operations"] = [
                {"id": "cap", "operation": "add_library_symbol", "rationale": "fixture library placement",
                 "parameters": {"library_nickname": "Device", "symbol_name": "Cap", "reference": "C1",
                                "value": "1uF", "footprint": "Capacitor_SMD:C_0603_1608Metric",
                                "datasheet": "", "at": {"x_mm": 30, "y_mm": 40}, "rotation_deg": 0,
                                "in_bom": True, "on_board": True}},
                {"id": "power", "operation": "add_global_label", "rationale": "connect pin 1",
                 "parameters": {"at": {"x_mm": 30, "y_mm": 37.46}, "text": "NET_A"}},
            ]
            plan["expected_pin_net_changes"] = {
                "C1.1": {"before": None, "after": "NET_A"},
                "C1.2": {"before": None, "after": None},
            }
            plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            review = review_plan(plan_path)
            self.assertTrue(review["valid"])
            transformed = _apply(FIXTURE, plan["operations"][0], plan["symbol_libraries"])
            transformed = _apply(transformed, plan["operations"][1], plan["symbol_libraries"])
            document = parse(transformed)
            self.assertIn("C1", _symbols(document))
            cached = {node.value() for node in document.one("lib_symbols").children("symbol")}
            self.assertIn("Device:Cap", cached)
            self.assertEqual(len(_symbols(document)["C1"].children("pin")), 2)
            self.assertEqual(document.children("global_label")[0].value(), "NET_A")
            self.assertEqual(plan["symbol_libraries"][0]["sha256"], sha256(library.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
