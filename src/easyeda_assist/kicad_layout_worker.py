"""KiCad Python child: optimize existing unrouted footprints in a candidate copy."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import pcbnew

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from easyeda_assist.kicad_layout_solver import solve


def _record(footprint):
    return {
        "kiid": footprint.m_Uuid.AsString(), "reference": str(footprint.GetReference()),
        "value": str(footprint.GetValue()), "library_id": str(footprint.GetFPIDAsString()),
        "symbol_path": str(footprint.GetPath().AsString()), "locked": footprint.IsLocked(),
        "layer": int(footprint.GetLayer()),
        "position_nm": [int(footprint.GetPosition().x), int(footprint.GetPosition().y)],
        "angle_deg": float(footprint.GetOrientationDegrees()) % 360,
        "pads": sorted([{"kiid": pad.m_Uuid.AsString(), "number": str(pad.GetNumber()),
                         "net": str(pad.GetNetname()), "position_nm": [int(pad.GetPosition().x), int(pad.GetPosition().y)]}
                        for pad in footprint.Pads()], key=lambda pad: pad["kiid"]),
    }


def _identity(record):
    return {key: ([{k: v for k, v in pad.items() if k != "position_nm"} for pad in value]
                  if key == "pads" else value)
            for key, value in record.items() if key not in {"position_nm", "angle_deg"}}


def _bounds(footprint):
    boxes = [footprint.GetBoundingBox(False, False)]
    for drawing in footprint.GraphicalItems():
        if drawing.GetLayer() in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
            boxes.append(drawing.GetBoundingBox())
    for text in (footprint.Reference(), footprint.Value()):
        if text.IsVisible():
            boxes.append(text.GetBoundingBox())
    return [min(box.GetLeft() for box in boxes), min(box.GetTop() for box in boxes),
            max(box.GetRight() for box in boxes), max(box.GetBottom() for box in boxes)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--board", type=Path, required=True)
    parser.add_argument("--options", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    options = json.loads(args.options.read_text(encoding="utf-8"))
    board = pcbnew.LoadBoard(str(args.board))
    if board is None or list(board.GetTracks()) or list(board.Zones()):
        raise ValueError("已有封装整板布局只处理没有走线/过孔/铜区的板")
    footprints = list(board.GetFootprints())
    before = {str(fp.GetReference()): _record(fp) for fp in footprints}
    if len(before) != len(footprints) or any(not ref for ref in before):
        raise ValueError("布局板存在重复/空位号")
    fixed = set(options["fixed_references"])
    if not fixed <= set(before):
        raise ValueError("指定的固定器件不在 PCB 中")
    parts = []
    bounds = board.GetBoardEdgesBoundingBox()
    for footprint in footprints:
        ref = str(footprint.GetReference())
        record = before[ref]
        locked = footprint.IsLocked() or ref in fixed
        if not locked and int(footprint.GetLayer()) != pcbnew.F_Cu:
            raise ValueError(f"{ref} 在背面，当前整板优化只能移动 F.Cu，需将其明确固定")
        angle = record["angle_deg"]
        if not locked and angle not in options["rotations_deg"]:
            raise ValueError(f"{ref} 当前角度不是计划开放的正交旋转；请明确固定")
        variants = {}
        for rotation in ([angle] if locked else options["rotations_deg"]):
            variant = pcbnew.FOOTPRINT(footprint)
            variant.SetOrientationDegrees(rotation)
            variant.SetPosition(pcbnew.VECTOR2I(0, 0))
            variants[str(rotation)] = {"box": [int(value) for value in _bounds(variant)],
                                       "pads": [{"kiid": pad.m_Uuid.AsString(), "number": str(pad.GetNumber()),
                                                 "net": str(pad.GetNetname()),
                                                 "x": int(pad.GetPosition().x),
                                                 "y": int(pad.GetPosition().y)} for pad in variant.Pads()]}
        # Fixed angles may be floats, so use the exact key stored in the variant table.
        initial_angle = angle if locked else int(angle)
        parts.append({"reference": ref, "fixed": locked, "variants": variants,
                      "initial": {"angle": initial_angle, "x": record["position_nm"][0], "y": record["position_nm"][1]}})
    model = {"bounds": [int(bounds.GetLeft()), int(bounds.GetTop()), int(bounds.GetRight()), int(bounds.GetBottom())],
             "parts": parts}
    route_intents = options.get("route_intents", [])
    layers = {str(board.GetLayerName(layer)) for layer in board.GetEnabledLayers().Seq()}
    for intent in route_intents:
        if intent["layer"] not in layers:
            raise ValueError(f"route intent 指定的铜层不在该板启用层中：{intent['layer']}")
        for endpoint in (intent["source"], intent["target"]):
            footprint = next((item for item in footprints if str(item.GetReference()) == endpoint["reference"]), None)
            if footprint is None:
                raise ValueError(f"route intent 引用了不存在的器件：{endpoint['reference']}")
            pad = next((item for item in footprint.Pads()
                        if item.m_Uuid.AsString() == endpoint["pad_kiid"]), None)
            if pad is None or str(pad.GetNumber()) != endpoint["pad"]:
                raise ValueError(f"route intent 焊盘身份不匹配：{endpoint['reference']}.{endpoint['pad']}")
            if str(pad.GetNetname()) != intent["net"]:
                raise ValueError(f"route intent 网络与焊盘网络不一致：{endpoint['reference']}.{endpoint['pad']}")
    layout = solve(model, options)
    for footprint in footprints:
        ref = str(footprint.GetReference())
        if ref in layout["fixed_references"]:
            continue
        placement = layout["placements"][ref]
        footprint.SetOrientationDegrees(placement["angle"])
        footprint.SetPosition(pcbnew.VECTOR2I(placement["x"], placement["y"]))
    for footprint in footprints:
        part = next(part for part in parts if part["reference"] == str(footprint.GetReference()))
        placement = layout["placements"][part["reference"]]
        predicted = part["variants"][str(placement["angle"])]["box"]
        predicted = [value + placement["x" if index % 2 == 0 else "y"] for index, value in enumerate(predicted)]
        if _bounds(footprint) != predicted:
            raise ValueError(f"{part['reference']} 布局模型与实际封装/文字包围盒不符")
    expected = {str(fp.GetReference()): _record(fp) for fp in footprints}
    if not board.BuildConnectivity() or not pcbnew.SaveBoard(str(args.board), board):
        raise ValueError("无法保存已有封装布局 candidate")
    reloaded = pcbnew.LoadBoard(str(args.board))
    after = {str(fp.GetReference()): _record(fp) for fp in reloaded.GetFootprints()}
    if set(before) != set(after) or expected != after:
        raise ValueError("已有封装布局候选保存后完整身份/位置/pad 几何回读不符")
    if any(_identity(before[ref]) != _identity(after[ref]) for ref in before):
        raise ValueError("已有封装布局改变了 UUID/reference/library/pad-net 身份")
    if any(before[ref] != after[ref] for ref in layout["fixed_references"]):
        raise ValueError("已有封装布局改变了固定/锁定器件")
    result = {"schema_version": 1, **layout, "before": before, "after": after,
              "all_footprint_identities_and_pad_nets_preserved": True,
              "fixed_footprints_preserved": True, "board_has_tracks_or_zones": False}
    args.summary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
