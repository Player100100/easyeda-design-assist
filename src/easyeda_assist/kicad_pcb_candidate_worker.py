"""KiCad 10 pcbnew child: add one schematic-backed footprint to a candidate board."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pcbnew


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--board", required=True, type=Path)
    parser.add_argument("--library", required=True, type=Path)
    parser.add_argument("--nickname", required=True)
    parser.add_argument("--footprint", required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--value", required=True)
    parser.add_argument("--symbol-uuid", required=True)
    parser.add_argument("--x-mm", required=True, type=float)
    parser.add_argument("--y-mm", required=True, type=float)
    parser.add_argument("--rotation", required=True, type=float)
    parser.add_argument("--pad-nets", required=True, type=Path)
    parser.add_argument("--summary", required=True, type=Path)
    args = parser.parse_args()

    board = pcbnew.LoadBoard(str(args.board))
    if board is None:
        raise ValueError("pcbnew 无法读取目标 candidate board")
    if any(str(item.GetReference()) == args.reference for item in board.GetFootprints()):
        raise ValueError("目标位号已经在 PCB 中，拒绝重复放置")
    bounds = board.GetBoardEdgesBoundingBox()
    position = pcbnew.VECTOR2I(pcbnew.FromMM(args.x_mm), pcbnew.FromMM(args.y_mm))
    if not bounds.GetLeft() <= position.x <= bounds.GetRight() or not bounds.GetTop() <= position.y <= bounds.GetBottom():
        raise ValueError("封装原点超出板框包围盒")

    pad_nets = json.loads(args.pad_nets.read_text(encoding="utf-8"))
    if not isinstance(pad_nets, dict) or not pad_nets:
        raise ValueError("原理图网表没有该器件的连接焊盘")
    footprint = pcbnew.FootprintLoad(str(args.library), args.footprint)
    if footprint is None:
        raise ValueError("KiCad pcbnew 无法从指定 .pretty 库加载 footprint")
    pads = list(footprint.Pads())
    pad_numbers = [str(item.GetNumber()) for item in pads]
    if len(set(pad_numbers)) != len(pad_numbers) or set(pad_numbers) != set(pad_nets):
        raise ValueError(f"footprint pads {sorted(pad_numbers)} 与原理图引脚 {sorted(pad_nets)} 不完全匹配")

    footprint.SetFPID(pcbnew.LIB_ID(args.nickname, args.footprint))
    footprint.SetReference(args.reference)
    footprint.SetValue(args.value)
    footprint.SetPosition(position)
    footprint.SetOrientationDegrees(args.rotation)
    path = pcbnew.KIID_PATH()
    path.push_back(pcbnew.KIID(args.symbol_uuid))
    footprint.SetPath(path)
    for pad in pads:
        net_name = pad_nets[str(pad.GetNumber())]
        if net_name is None:
            pad.SetNetCode(0)
        else:
            net = board.FindNet(net_name)
            if net is None:
                raise ValueError(f"板中不存在原理图要求的网络 {net_name!r}；需先同步网表")
            pad.SetNet(net)
    board.Add(footprint)
    if not board.BuildConnectivity():
        raise ValueError("pcbnew 重建 connectivity 失败")
    zones_refilled = bool(list(board.Zones()))
    if zones_refilled and not pcbnew.ZONE_FILLER(board).Fill(board.Zones()):
        raise ValueError("新增封装后全板铜区重填失败")
    if not pcbnew.SaveBoard(str(args.board), board):
        raise ValueError("pcbnew 保存隔离候选板失败")

    reloaded = pcbnew.LoadBoard(str(args.board))
    matches = [item for item in reloaded.GetFootprints() if str(item.GetReference()) == args.reference]
    if len(matches) != 1:
        raise ValueError("候选保存后不能唯一回读新增封装")
    placed = matches[0]
    observed = {str(pad.GetNumber()): (pad.GetNetname() or None) for pad in placed.Pads()}
    expected = {str(key): value for key, value in pad_nets.items()}
    actual = {
        "reference": str(placed.GetReference()),
        "value": str(placed.GetValue()),
        "footprint_id": str(placed.GetFPIDAsString()),
        "path": str(placed.GetPath().AsString()),
        "position_mm": {"x": pcbnew.ToMM(placed.GetPosition().x), "y": pcbnew.ToMM(placed.GetPosition().y)},
        "rotation_deg": float(placed.GetOrientationDegrees()),
        "pad_nets": observed,
        "zones_refilled": zones_refilled,
    }
    intended_id = f"{args.nickname}:{args.footprint}"
    if actual["reference"] != args.reference or actual["value"] != args.value:
        raise ValueError("新封装的位号/值写后回读不一致")
    if actual["footprint_id"] != intended_id or actual["path"] != "/" + args.symbol_uuid:
        raise ValueError("封装库身份或原理图符号 UUID 路径写后回读不一致")
    if observed != expected:
        raise ValueError(f"新增焊盘网络回读不一致：预期 {expected}，实际 {observed}")
    if abs(actual["position_mm"]["x"] - args.x_mm) > 0.000001 or \
            abs(actual["position_mm"]["y"] - args.y_mm) > 0.000001:
        raise ValueError("新增封装坐标写后回读不一致")
    args.summary.write_text(json.dumps(actual, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
