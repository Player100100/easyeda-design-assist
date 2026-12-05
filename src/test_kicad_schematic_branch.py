from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from easyeda_assist.cli import main
from easyeda_assist.kicad_schematic import _apply, new_plan, review_plan
from easyeda_assist.kicad_schematic_branch import (apply_branch, context, pin_positions,
                                                  readback, wire_points)
from easyeda_assist.kicad_sexpr import parse
from easyeda_assist.storage import digest, read_json


SOURCE = '''(kicad_sch (version 20211123) (uuid root) (paper "A4")
 (lib_symbols (symbol "Device:R"
  (property "Reference" "R" (at 0 0 0) (effects (font (size 1 1))))
  (property "Value" "R" (at 0 0 0) (effects (font (size 1 1))))
  (symbol "R_1_1"
   (pin passive line (at 0 2.54 270) (length 1.27) (name "~") (number "1"))
   (pin passive line (at 0 -2.54 90) (length 1.27) (name "~") (number "2")))))
 (symbol (lib_id "Device:R") (at 10 20 90) (unit 1) (uuid old-symbol)
  (property "Reference" "R1" (at 10 18 0) (effects (font (size 1 1))))
  (property "Value" "47" (at 10 22 0) (effects (font (size 1 1))))
  (pin "1" (uuid old-pin-1)) (pin "2" (uuid old-pin-2)))
 (wire (pts (xy 3 20) (xy 7.46 20)) (stroke (width 0) (type default)) (uuid left-wire))
 (wire (pts (xy 12.54 20) (xy 18 20)) (stroke (width 0) (type default)) (uuid right-wire))
 (symbol_instances (path "/old-symbol" (reference "R1") (unit 1) (value "47") (footprint ""))))'''


def pt(x, y):
    return {"x_mm": x, "y_mm": y}


def clone():
    return {"id": "new", "operation": "clone_symbol", "rationale": "fixture branch",
            "parameters": {"reference": "R1", "uuid": "old-symbol", "new_reference": "R2",
                           "at": pt(10, 10), "value": "100"}}


def branch(source=SOURCE, *, pin="1"):
    identity, position, target = ("left-wire", pt(5, 20), pt(7.46, 10)) if pin == "1" else (
        "right-wire", pt(15, 20), pt(12.54, 10))
    node = next(wire for wire in parse(source).children("wire") if wire.one("uuid").value() == identity)
    return {"id": "branch-" + pin, "operation": "add_branch_wire", "rationale": "fixture exact anchor",
            "parameters": {"anchor": {"wire_uuid": identity,
                                      "wire_sha256": hashlib.sha256(source[node.start:node.end].encode()).hexdigest(),
                                      "at": position, "pin": {"reference": "R1", "uuid": "old-symbol",
                                                               "number": pin, "net": "A" if pin == "1" else "B"}},
                           "reference": "R2", "pin": pin,
                           "points": [position, pt(position["x_mm"], 10), target]}}


class KiCadSchematicBranchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        environment = patch.dict("os.environ", {"EASYEDA_ASSIST_DATA_DIR": str(self.root / "data")})
        environment.start()
        self.addCleanup(environment.stop)
        project_dir = self.root / "project"
        project_dir.mkdir()
        self.project = project_dir / "Fixture.kicad_pro"
        self.schematic = project_dir / "Fixture.kicad_sch"
        self.project.write_bytes(b"{}")
        self.schematic.write_bytes(SOURCE.replace("\n", "\r\n").encode())
        capture = self.root / "capture"
        capture.mkdir()
        (capture / "netlist.xml").write_text('<export><components><comp ref="R1"><value>47</value></comp></components>'
            '<nets><net name="A"><node ref="R1" pin="1"/></net>'
            '<net name="B"><node ref="R1" pin="2"/></net></nets></export>', encoding="utf-8")
        for name in ("erc.json", "drc.json"):
            (capture / name).write_bytes(b"{}")
        self.snapshot = capture / "snapshot.json"
        self.snapshot.write_text(json.dumps({"schema_version": 1, "backend": "kicad", "capture_state": "disk_files",
            "inputs": {"project": {"file": self.project.name, "sha256": digest(self.project)},
                       "schematic": {"file": self.schematic.name, "sha256": digest(self.schematic)}},
            "artifacts": [{"file": name, "sha256": digest(capture / name)}
                          for name in ("netlist.xml", "erc.json", "drc.json")]}), encoding="utf-8")

    def _plan(self):
        path = new_plan(self.project, self.schematic, "parallel branch fixture", connectivity_snapshot=self.snapshot)
        plan = read_json(path)
        source = self.schematic.read_bytes().decode()
        plan["operations"] = [clone(), branch(source), branch(source, pin="2")]
        plan["expected_pin_net_changes"] = {"R2.1": {"before": None, "after": "A"},
                                             "R2.2": {"before": None, "after": "B"}}
        path.write_text(json.dumps(plan), encoding="utf-8")
        return path

    def test_context_binds_cli_net_and_preserves_crlf_hash(self):
        result = context(self.snapshot, self.schematic)
        self.assertEqual(result["schematic_sha256"], digest(self.schematic))
        self.assertEqual({item["pin"]["net"] for item in result["anchors"]}, {"A", "B"})
        self.assertEqual(len(result["anchors"]), 2)

    def test_pin_positions_follow_kicad_library_y_axis_and_orthogonal_rotation(self):
        cases = [(0, (Decimal('10'), Decimal('17.46'))), (90, (Decimal('7.46'), Decimal('20'))),
                 (180, (Decimal('10'), Decimal('22.54'))), (270, (Decimal('12.54'), Decimal('20')))]
        for angle, expected in cases:
            source = SOURCE.replace('(at 10 20 90)', f'(at 10 20 {angle})', 1)
            with self.subTest(angle=angle):
                self.assertEqual(pin_positions(parse(source))["R1"]["pins"]["1"], expected)

    def test_complete_branch_preserves_old_records_and_exact_declared_geometry(self):
        path = self._plan()
        self.assertTrue(review_plan(path)["valid"])
        plan = read_json(path)
        before = self.schematic.read_bytes().decode()
        after = before
        for operation in plan["operations"]:
            after = _apply(after, operation)
        result = readback(plan, before, after)
        self.assertTrue(result["unrelated_old_uuid_records_preserved"])
        self.assertEqual(result["branches"], 2)
        self.assertEqual(len(parse(after).children("wire")), 8)
        self.assertEqual(len(parse(after).children("junction")), 2)
        self.assertEqual(self.schematic.read_bytes().decode(), before)

    def test_stale_wire_hash_wrong_witness_and_off_wire_anchor_are_rejected(self):
        source = _apply(SOURCE, clone())
        cases = [lambda value: value["anchor"].update(wire_sha256="0" * 64),
                 lambda value: value["anchor"]["pin"].update(uuid="other-symbol"),
                 lambda value: value["anchor"].update(at=pt(5, 21))]
        for mutate in cases:
            params = branch()["parameters"]
            mutate(params)
            with self.subTest(params=params), self.assertRaises(ValueError):
                apply_branch(source, params)

    def test_collision_crossing_other_wire_or_touching_label_blocks_preflight(self):
        for extra in ('(wire (pts (xy 4 15) (xy 6 15)) (stroke (width 0) (type default)) (uuid obstacle))',
                      '(label "OTHER" (at 5 15 0) (uuid obstacle))'):
            source = _apply(SOURCE, clone())
            root = parse(source)
            source = source[:root.end - 1] + extra + source[root.end - 1:]
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "未授权旧线|已有标号"):
                apply_branch(source, branch()["parameters"])

    def test_network_lie_old_pin_change_and_missing_new_pin_declaration_are_rejected(self):
        path = self._plan()
        original = read_json(path)
        for change in ("net", "old", "missing"):
            plan = deepcopy(original)
            if change == "net":
                plan["operations"][1]["parameters"]["anchor"]["pin"]["net"] = "wrong-net"
            elif change == "old":
                plan["expected_pin_net_changes"]["R1.1"] = {"before": "A", "after": "B"}
            else:
                del plan["expected_pin_net_changes"]["R2.2"]
            path.write_text(json.dumps(plan), encoding="utf-8")
            with self.subTest(change=change), self.assertRaises(ValueError):
                review_plan(path)

    def test_branch_readback_rejects_modified_unrelated_symbol_and_extra_wire(self):
        plan = read_json(self._plan())
        source = self.schematic.read_bytes().decode()
        after = source
        for operation in plan["operations"]:
            after = _apply(after, operation)
        tampered = after.replace('(property "Value" "47"', '(property "Value" "48"', 1)
        with self.assertRaisesRegex(ValueError, "范围外旧对象"):
            readback(plan, source, tampered)
        tampered = _apply(after, {"operation": "add_wire", "parameters": {"start": pt(50, 50), "end": pt(55, 50)}})
        with self.assertRaisesRegex(ValueError, "边多重集"):
            readback(plan, source, tampered)
        tampered = after.replace('(stroke (width 0) (type default))', '(stroke (width 0.5) (type default))', 1)
        with self.assertRaisesRegex(ValueError, "边多重集"):
            readback(plan, source, tampered)

    def test_bus_diagonal_path_and_retrace_are_rejected_before_candidate(self):
        source = _apply(SOURCE, clone())
        root = parse(source)
        bus = source[:root.end - 1] + '(bus (pts (xy 30 0) (xy 30 20)) (uuid bus))' + source[root.end - 1:]
        with self.assertRaisesRegex(ValueError, "bus"):
            apply_branch(bus, branch()["parameters"])
        for points in ([pt(5, 20), pt(7.46, 10)],
                       [pt(5, 20), pt(5, 10), pt(5, 15), pt(7.46, 15), pt(7.46, 10)]):
            params = branch()["parameters"]
            params["points"] = points
            with self.subTest(points=points), self.assertRaisesRegex(ValueError, "正交|重叠"):
                apply_branch(source, params)

    def test_branch_cli_is_readonly_and_plan_accepts_snapshot_binding(self):
        output = io.StringIO()
        with patch("easyeda_assist.cli.discover", side_effect=AssertionError("EasyEDA access")), redirect_stdout(output):
            self.assertEqual(main(["kicad-schematic-branch-context", str(self.snapshot),
                                   "--schematic", str(self.schematic)]), 0)
        self.assertEqual(len(json.loads(output.getvalue())["anchors"]), 2)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["new-kicad-schematic-plan", "--project", str(self.project),
                "--schematic", str(self.schematic), "--request", "fixture",
                "--connectivity-snapshot", str(self.snapshot)]), 0)
        plan = read_json(Path(json.loads(output.getvalue())["plan_path"]))
        self.assertEqual(plan["connectivity_baseline"]["snapshot_sha256"], digest(self.snapshot))


if __name__ == "__main__":
    unittest.main()
