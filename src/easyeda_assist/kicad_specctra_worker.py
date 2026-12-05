"""Fixed KiCad 10 pcbnew child for Specctra DSN export / SES import."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pcbnew


def board_summary(board):
    footprints = {}
    for footprint in board.GetFootprints():
        ref = str(footprint.GetReference())
        footprints[ref] = {str(pad.GetNumber()): (str(pad.GetNetname()) or None)
                           for pad in footprint.Pads()}
    tracks = list(board.GetTracks())
    return {
        "footprints": footprints,
        "track_count": sum(isinstance(item, pcbnew.PCB_TRACK) for item in tracks),
        "via_count": sum(isinstance(item, pcbnew.PCB_VIA) for item in tracks),
        "zone_count": len(list(board.Zones())),
        "net_count": len(board.GetNetsByName()),
    }


def _track_geometry_by_net(board):
    result = {}
    for item in board.GetTracks():
        net = str(item.GetNetname() or "")
        start, end = item.GetStart(), item.GetEnd()
        points = sorted(((int(start.x), int(start.y)), (int(end.x), int(end.y))))
        layers = tuple(sorted(str(layer) for layer in item.GetLayerSet().Seq()))
        geometry = {"kind": "via" if isinstance(item, pcbnew.PCB_VIA) else
                    "arc" if isinstance(item, pcbnew.PCB_ARC) else "track",
                    "points": points, "layers": layers,
                    "width_iu": int(item.GetWidth(item.TopLayer()) if isinstance(item, pcbnew.PCB_VIA)
                                    else item.GetWidth())}
        if isinstance(item, pcbnew.PCB_VIA):
            geometry.update(drill_iu=int(item.GetDrillValue()), top_layer=str(item.TopLayer()),
                            bottom_layer=str(item.BottomLayer()))
        elif isinstance(item, pcbnew.PCB_ARC):
            center = item.GetCenter()
            geometry["center"] = (int(center.x), int(center.y))
        result.setdefault(net, []).append(json.dumps(geometry, sort_keys=True, separators=(",", ":")))
    return {name: sorted(items) for name, items in result.items()}


def _fill_save(board, path):
    if not board.BuildConnectivity():
        raise ValueError("SES 导入后 pcbnew connectivity 构建失败")
    filler = pcbnew.ZONE_FILLER(board)
    if not filler.Fill(board.Zones()):
        raise ValueError("SES 导入后 KiCad 全板铜区重填失败")
    if not pcbnew.SaveBoard(str(path), board):
        raise ValueError("SES candidate 保存失败")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("export", "import"))
    parser.add_argument("--board", required=True, type=Path)
    parser.add_argument("--dsn", type=Path)
    parser.add_argument("--ses", type=Path)
    parser.add_argument("--merge-nets", type=Path,
                        help="import mode only: merge SES track geometry for these nets; keep every other net unchanged")
    parser.add_argument("--summary", required=True, type=Path)
    args = parser.parse_args()
    board = pcbnew.LoadBoard(str(args.board))
    if board is None:
        raise ValueError("pcbnew 无法读取指定 candidate board")
    before = board_summary(board)
    if args.mode == "export":
        if args.dsn is None or not pcbnew.ExportSpecctraDSN(board, str(args.dsn)):
            raise ValueError("KiCad Specctra DSN export 失败")
        result = {"mode": "export", **before, "dsn_size_bytes": args.dsn.stat().st_size}
    else:
        merge_nets = set(json.loads(args.merge_nets.read_text(encoding="utf-8"))) if args.merge_nets else set()
        before_geometry = _track_geometry_by_net(board) if args.merge_nets else {}
        if args.ses is None:
            raise ValueError("KiCad Specctra SES 文件缺失")
        if merge_nets:
            staging_path = args.board.with_name(args.board.stem + ".ses-staging.kicad_pcb")
            if not pcbnew.SaveBoard(str(staging_path), board):
                raise ValueError("无法创建隔离 SES 导入 staging 板")
            staging = pcbnew.LoadBoard(str(staging_path))
            if staging is None or not pcbnew.ImportSpecctraSES(staging, str(args.ses)):
                raise ValueError("KiCad Specctra SES 导入 staging 失败")
            _fill_save(staging, staging_path)
            routed = pcbnew.LoadBoard(str(staging_path))
            if routed is None:
                raise ValueError("KiCad SES staging 保存后无法回读")
            original_selected = [item for item in list(board.GetTracks()) if str(item.GetNetname()) in merge_nets]
            for item in original_selected:
                board.Remove(item)
            imported_selected = [item for item in routed.GetTracks() if str(item.GetNetname()) in merge_nets]
            for item in imported_selected:
                board.Add(item.Duplicate())
            if not imported_selected and merge_nets:
                raise ValueError("SES staging 没有提供任何选定网络走线")
        else:
            if not pcbnew.ImportSpecctraSES(board, str(args.ses)):
                raise ValueError("KiCad Specctra SES import 失败")
        _fill_save(board, args.board)
        reloaded = pcbnew.LoadBoard(str(args.board))
        if reloaded is None:
            raise ValueError("SES candidate 保存后无法重新加载")
        after = board_summary(reloaded)
        preserved = True
        if args.merge_nets:
            after_geometry = _track_geometry_by_net(reloaded)
            untouched = (set(before_geometry) | set(after_geometry)) - merge_nets
            changed = [name for name in sorted(untouched)
                       if before_geometry.get(name, []) != after_geometry.get(name, [])]
            if changed:
                raise ValueError("SES 导入改变了未选网络的既有走线几何：" + ", ".join(changed[:20]))
            preserved = True
        if after["footprints"] != before["footprints"]:
            raise ValueError("SES 不应修改封装或焊盘网络图；发现 pad→net 变化")
        result = {"mode": "import", "before": before, "after": after,
                  "zones_refilled": True, "all_pad_nets_preserved": True,
                  "unselected_track_geometry_preserved": preserved,
                  "preserved_net_names": sorted((set(before_geometry) | set(_track_geometry_by_net(reloaded))) - merge_nets)
                  if args.merge_nets else [],
                  "merged_net_names": sorted(merge_nets)}
    args.summary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
