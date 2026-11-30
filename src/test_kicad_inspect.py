from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from easyeda_assist.cli import main
from easyeda_assist.kicad_inspect import inspect


def write_capture(root: Path) -> Path:
    netlist = root / "netlist.xml"
    netlist.write_text(
        '''<?xml version="1.0"?>
<export version="E">
  <components>
    <comp ref="U1"><value>IC</value><footprint>Package_SO:SOIC-8</footprint><fields><field name="MPN">part-1</field></fields></comp>
    <comp ref="R1"><value>10k</value><footprint>Resistor_SMD:R_0603</footprint></comp>
    <comp ref="R2"><value>1k</value><footprint>Resistor_SMD:R_0603</footprint></comp>
    <comp ref="R3"><value>47k</value><footprint>Resistor_SMD:R_0603</footprint></comp>
  </components>
  <nets>
    <net code="1" name="VCC" class="Default"><node ref="U1" pin="1" pintype="power_in"/><node ref="R1" pin="1" pintype="passive"/></net>
    <net code="2" name="SIG" class="Default"><node ref="U1" pin="2"/><node ref="R1" pin="2"/><node ref="R2" pin="1"/></net>
    <net code="3" name="" class="Default"><node ref="U1" pin="3"/><node ref="R3" pin="1"/></net>
  </nets>
</export>''',
        encoding="utf-8",
    )
    snapshot = root / "snapshot.json"
    snapshot.write_text(json.dumps({
        "schema_version": 1,
        "backend": "kicad",
        "capture_state": "disk_files",
        "inputs": {"board": {"file": "fixture.kicad_pcb", "sha256": "a" * 64}},
        "artifacts": [{
            "file": "netlist.xml",
            "sha256": hashlib.sha256(netlist.read_bytes()).hexdigest(),
        }],
        "limitations": ["disk fixture"],
    }), encoding="utf-8")
    return snapshot


class KiCadInspectTests(unittest.TestCase):
    def test_designator_query_follows_named_nets_and_preserves_pin_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            snapshot = write_capture(Path(temp))
            result = inspect(snapshot, designator="U1", depth=1)
        self.assertEqual(set(result["components"]), {"U1", "R1", "R2"})
        self.assertEqual({net["name"] for net in result["nets"]}, {"VCC", "SIG"})
        self.assertEqual(result["components"]["U1"]["fields"]["MPN"], "part-1")
        self.assertEqual(result["capture_state"], "disk_files")
        self.assertTrue(any("空名" in item for item in result["limitations"]))

    def test_empty_name_network_does_not_expand_to_other_components(self):
        with tempfile.TemporaryDirectory() as temp:
            snapshot = write_capture(Path(temp))
            result = inspect(snapshot, designator="U1", depth=1, limit=10)
        self.assertNotIn("R3", result["components"])
        self.assertNotIn("", {net["name"] for net in result["nets"]})

    def test_exact_net_query_and_bounds(self):
        with tempfile.TemporaryDirectory() as temp:
            snapshot = write_capture(Path(temp))
            result = inspect(snapshot, net="SIG", limit=1)
            self.assertEqual(set(result["components"]), {"R1"})
            self.assertTrue(result["truncated"])
            with self.assertRaisesRegex(ValueError, "精确匹配"):
                inspect(snapshot, net="sig")
            with self.assertRaises(ValueError):
                inspect(snapshot, designator="U1", depth=4)

    def test_hash_tampering_and_artifact_path_escape_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            snapshot = write_capture(root)
            (root / "netlist.xml").write_text("tampered", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "哈希"):
                inspect(snapshot, designator="U1")

            body = json.loads(snapshot.read_text(encoding="utf-8"))
            body["artifacts"][0]["file"] = "..\\outside.xml"
            snapshot.write_text(json.dumps(body), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "必须且只能引用一个"):
                inspect(snapshot, designator="U1")

    def test_cli_inspection_does_not_discover_easyeda(self):
        with tempfile.TemporaryDirectory() as temp:
            snapshot = write_capture(Path(temp))
            output = io.StringIO()
            with patch("easyeda_assist.cli.discover", side_effect=AssertionError("must stay offline")), \
                 redirect_stdout(output):
                self.assertEqual(main(["kicad-inspect", str(snapshot), "--designator", "U1"]), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["query"]["designator"], "U1")
        self.assertEqual(result["capture_state"], "disk_files")

    def test_cli_can_archive_query_result_outside_source_repository(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            snapshot = write_capture(root)
            data = root / "external-data"
            output = io.StringIO()
            with patch.dict("os.environ", {"EASYEDA_ASSIST_DATA_DIR": str(data)}), \
                 patch("easyeda_assist.cli.discover", side_effect=AssertionError("must stay offline")), \
                 redirect_stdout(output):
                self.assertEqual(main([
                    "kicad-inspect", str(snapshot), "--designator", "U1", "--save"
                ]), 0)
            result = json.loads(output.getvalue())
            query_path = Path(result["query_path"])
            self.assertTrue(query_path.is_file())
            self.assertEqual(query_path.parent, data.resolve() / "kicad-queries")
            archived = json.loads(query_path.read_text(encoding="utf-8"))
            self.assertEqual(archived["snapshot_sha256"], result["snapshot_sha256"])


if __name__ == "__main__":
    unittest.main()
