from __future__ import annotations

import unittest

from easyeda_assist.kicad_net_mapping import resolve_board_pad_nets


SCHEMATIC = '''(kicad_sch (symbol (uuid sym-r1) (property "Reference" "R1"))
                            (symbol (uuid sym-r2) (property "Reference" "R2")))'''


def board(*, second_net="legacy-a", second_path="/sym-r2", modern=False):
    if modern:
        return '''(kicad_pcb (version 20260206)
 (footprint "Device:R" (uuid fp-r1) (property "Reference" "R1") (path "/sym-r1")
  (pad "1" smd rect (uuid pad-r1-1) (net "legacy-a" (uuid net-a)))
  (pad "2" smd rect (uuid pad-r1-2) (net "B" (uuid net-b))))
 (footprint "Device:R" (uuid fp-r2) (property "Reference" "R2") (path "/sym-r2")
  (pad "1" smd rect (uuid pad-r2-1) (net "''' + second_net + '''" (uuid net-x)))))'''
    return '''(kicad_pcb (version 20211014) (net 0 "") (net 1 "legacy-a") (net 2 "B")
 (footprint "Device:R" (tstamp fp-r1) (property "Reference" "R1") (path "/sym-r1")
  (pad "1" smd rect (tstamp pad-r1-1) (net 1 "legacy-a"))
  (pad "2" smd rect (tstamp pad-r1-2) (net 2 "B")))
 (footprint "Device:R" (tstamp fp-r2) (property "Reference" "R2") (path "''' + second_path + '''")
  (pad "1" smd rect (tstamp pad-r2-1) (net 1 "''' + second_net + '''"))))'''


COMPONENTS = {"R1": {"pins": {"1": "A", "2": "B"}},
              "R2": {"pins": {"1": "A"}}}


class KiCadNetMappingTests(unittest.TestCase):
    def test_old_board_renamed_net_alias_requires_complete_uuid_bound_pad_group(self):
        source_pads = {"1": "A", "2": "B"}
        mapped, evidence = resolve_board_pad_nets(board(), SCHEMATIC, COMPONENTS, source_pads)
        self.assertEqual(mapped, {"1": "legacy-a", "2": "B"})
        self.assertEqual(evidence["schematic_to_board"], {"A": "legacy-a"})
        self.assertEqual({item["reference"] for item in evidence["witnesses"]}, {"R1", "R2"})
        self.assertEqual(resolve_board_pad_nets(board(modern=True), SCHEMATIC, COMPONENTS, source_pads)[0], mapped)

    def test_alias_fails_when_symbol_uuid_missing_or_board_net_mixes_schematic_nets(self):
        with self.assertRaisesRegex(ValueError, "唯一、完整且 UUID 绑定"):
            resolve_board_pad_nets(board(second_path="/wrong-symbol"), SCHEMATIC, COMPONENTS, {"1": "A"})
        # A second pad claiming the same physical PCB net but a different
        # schematic net invalidates the alias even if one old pad matches.
        changed_components = {**COMPONENTS, "R2": {"pins": {"1": "OTHER"}}}
        with self.assertRaisesRegex(ValueError, "唯一、完整且 UUID 绑定"):
            resolve_board_pad_nets(board(), SCHEMATIC, changed_components, {"1": "A"})

    def test_net_alias_merge_and_ambiguous_multi_target_resolution_are_refused(self):
        ambiguous = board(second_net="legacy-b")
        with self.assertRaisesRegex(ValueError, "唯一、完整且 UUID 绑定"):
            resolve_board_pad_nets(ambiguous, SCHEMATIC, COMPONENTS, {"1": "A"})

    def test_matching_names_need_no_alias_and_unwitnessed_new_nets_are_refused(self):
        mapped, evidence = resolve_board_pad_nets(board(), SCHEMATIC, COMPONENTS, {"1": "B", "2": None})
        self.assertEqual(mapped, {"1": "B", "2": None})
        self.assertIsNone(evidence)
        with self.assertRaisesRegex(ValueError, "唯一、完整且 UUID 绑定"):
            resolve_board_pad_nets(board(), SCHEMATIC, COMPONENTS, {"1": "NEW_UNRELATED_NET"})


if __name__ == "__main__":
    unittest.main()
