"""Read-only pcbnew validation of an isolated board-outline/zone candidate."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

import pcbnew

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from easyeda_assist.kicad_layout_worker import _record
from easyeda_assist.kicad_specctra_worker import _track_geometry_by_net
from easyeda_assist.kicad_board_edit import _zones, _outline, _net_name, _nm, _id, _locked
from easyeda_assist.kicad_sexpr import parse


def protected(board):
    return {"footprints": sorted((_record(item) for item in board.GetFootprints()), key=lambda item: item["kiid"]),
            "track_geometry": _track_geometry_by_net(board),
            "track_ids": sorted(item.m_Uuid.AsString() for item in board.GetTracks()),
            "nets": sorted((str(name), int(net.GetNetCode())) for name, net in board.GetNetsByName().items())}


def ring(points):
    vertices = [tuple(point) for point in points]
    if vertices and vertices[-1] == vertices[0]:
        vertices.pop()
    return min(tuple(seq[index:] + seq[:index]) for seq in (vertices, list(reversed(vertices)))
               for index in range(len(vertices)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    before, after = pcbnew.LoadBoard(str(args.before)), pcbnew.LoadBoard(str(args.after))
    if before is None or after is None:
        raise ValueError("pcbnew 无法载入板框/铜区 candidate")
    expected, observed = protected(before), protected(after)
    if expected != observed:
        raise ValueError("板框/铜区 candidate 改变了 footprint/pad/track/net 完整身份或几何")
    source = args.after.read_bytes().decode("utf-8")
    root = parse(source)
    source_zones = _zones(root)
    if {item.m_Uuid.AsString() for item in after.Zones()} != set(source_zones):
        raise ValueError("KiCad zone UUID 清单回读不符")
    zones = []
    for item in after.Zones():
        identifier = item.m_Uuid.AsString()
        expected_zone = source_zones[identifier]
        poly = item.Outline()
        if len(expected_zone.children("polygon")) == 1:
            expected_points = _outline(expected_zone)
            points = [poly.Outline(0).CPoint(index) for index in range(poly.Outline(0).PointCount())]
            if ring([[p.x, p.y] for p in points]) != ring([[p["x_nm"], p["y_nm"]] for p in expected_points]):
                raise ValueError("KiCad zone 轮廓回读不符")
        expected_layers = ([expected_zone.one("layer").value()] if expected_zone.children("layer") else
                           [atom.value for atom in expected_zone.one("layers").items[1:]])
        layers = [str(after.GetLayerName(layer)) for layer in item.GetLayerSet().Seq()]
        if set(layers) != set(expected_layers) or str(item.GetNetname()) != _net_name(expected_zone):
            raise ValueError("KiCad zone 网络/层回读不符")
        thickness = expected_zone.children("min_thickness")
        if thickness and item.GetMinThickness() != _nm(thickness[0].value()):
            raise ValueError("KiCad zone 最小厚度回读不符")
        expected_name = expected_zone.children("name")
        if str(item.GetZoneName()) != (expected_name[0].value() if expected_name else ""):
            raise ValueError("KiCad zone 名称回读不符")
        if bool(item.IsLocked()) != _locked(expected_zone) or bool(item.GetIsRuleArea()) != bool(expected_zone.children("keepout")):
            raise ValueError("KiCad zone 锁定/keepout 状态回读不符")
        connections = expected_zone.children("connect_pads")
        clearance = connections[0].children("clearance") if connections else []
        if clearance and int(item.GetLocalClearance()) != _nm(clearance[0].value()):
            raise ValueError("KiCad zone clearance 回读不符")
        fills = expected_zone.children("fill")
        if fills:
            for name, reader in (("thermal_gap", item.GetThermalReliefGap), ("thermal_bridge_width", item.GetThermalReliefSpokeWidth)):
                values = fills[0].children(name)
                if values and int(reader()) != _nm(values[0].value()):
                    raise ValueError(f"KiCad zone {name} 回读不符")
        zones.append({"kiid": identifier, "name": str(item.GetZoneName()), "net": str(item.GetNetname()),
                      "layers": layers, "filled": item.IsFilled(),
                      "clearance_nm": int(item.GetLocalClearance()), "min_thickness_nm": int(item.GetMinThickness()),
                      "thermal_gap_nm": int(item.GetThermalReliefGap()),
                      "thermal_bridge_width_nm": int(item.GetThermalReliefSpokeWidth()),
                      "filled_polygons": sum(item.GetFilledPolysList(layer).OutlineCount() for layer in item.GetLayerSet().Seq())})
    edge_drawings = {item.m_Uuid.AsString(): item for item in after.GetDrawings() if item.GetLayer() == pcbnew.Edge_Cuts}
    for node in root.children("gr_line"):
        if any(layer.value() == "Edge.Cuts" for layer in node.children("layer")):
            item = edge_drawings.get(_id(node))
            start, end = node.one("start"), node.one("end")
            if item is None or (item.GetStart().x, item.GetStart().y, item.GetEnd().x, item.GetEnd().y) != \
                    (_nm(start.value()), _nm(start.value(2)), _nm(end.value()), _nm(end.value(2))) or \
                    item.GetWidth() != _nm(node.one("stroke").one("width").value() if node.children("stroke") else node.one("width").value()):
                raise ValueError("KiCad Edge.Cuts 端点/线宽/UUID 回读不符")
    result = {"footprints_pads_tracks_preserved": True,
              "protected_sha256": hashlib.sha256(json.dumps(observed, sort_keys=True).encode("utf-8")).hexdigest(),
              "footprint_count": len(observed["footprints"]), "track_via_count": len(observed["track_ids"]), "zones": zones,
              "edge_cuts_count": sum(item.GetLayer() == pcbnew.Edge_Cuts for item in after.GetDrawings())}
    args.summary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
