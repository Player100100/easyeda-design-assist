"""KiCad pcbnew child: place a fixed batch of schematic-backed footprints."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import pcbnew


def _bbox_tuple(box):
    return int(box.GetLeft()), int(box.GetTop()), int(box.GetRight()), int(box.GetBottom())


def _track_anchors(board):
    anchors = {}
    for footprint in board.GetFootprints():
        for pad in footprint.Pads():
            net = str(pad.GetNetname() or "")
            if net:
                point = pad.GetPosition()
                anchors.setdefault(net, []).append((int(point.x), int(point.y)))
    for item in board.GetTracks():
        net = str(item.GetNetname() or "")
        if net:
            for point in (item.GetStart(), item.GetEnd()):
                anchors.setdefault(net, []).append((int(point.x), int(point.y)))
    return anchors


def _overlap(left, right, clearance):
    return (left[0] < right[2] + clearance and right[0] < left[2] + clearance and
            left[1] < right[3] + clearance and right[1] < left[3] + clearance)


def _auto_place(board, items, options):
    bounds = _bbox_tuple(board.GetBoardEdgesBoundingBox())
    grid_iu = int(pcbnew.FromMM(float(options["grid_mm"])))
    margin_iu = int(pcbnew.FromMM(float(options["edge_margin_mm"])))
    clearance_iu = int(pcbnew.FromMM(float(options["footprint_clearance_mm"])))
    if grid_iu <= 0 or margin_iu < 0 or clearance_iu < 0:
        raise ValueError("KiCad autoplace 参数范围无效")
    fixed_boxes = [_bbox_tuple(item.GetBoundingBox(False, False)) for item in board.GetFootprints()]
    anchors = _track_anchors(board)
    # Place larger footprints first so small parts cannot consume their only feasible region.
    items = sorted(items, key=lambda item: (-item["bbox_area_iu"], item["reference"]))
    placed_boxes = list(fixed_boxes)
    results = []
    for item in items:
        footprint = item["footprint"]
        best = None
        for angle in options["rotations_deg"]:
            footprint.SetPosition(pcbnew.VECTOR2I(0, 0))
            footprint.SetOrientationDegrees(float(angle))
            template = _bbox_tuple(footprint.GetBoundingBox(False, False))
            template_cx = (template[0] + template[2]) / 2
            template_cy = (template[1] + template[3]) / 2
            min_cx = bounds[0] + margin_iu + (template_cx - template[0])
            max_cx = bounds[2] - margin_iu - (template[2] - template_cx)
            min_cy = bounds[1] + margin_iu + (template_cy - template[1])
            max_cy = bounds[3] - margin_iu - (template[3] - template_cy)
            origins = {(round(center_x - template_cx), round(center_y - template_cy))
                       for center_x in range(int(min_cx), int(max_cx) + 1, grid_iu)
                       for center_y in range(int(min_cy), int(max_cy) + 1, grid_iu)}
            # Add exact pad-to-anchor alignments; a regular grid can leave every
            # pad slightly off its existing track endpoint and create new airwires.
            for pad in footprint.Pads():
                net = item["pad_nets"].get(str(pad.GetNumber()))
                if not net or not anchors.get(net):
                    continue
                local = pad.GetPosition()
                for anchor_x, anchor_y in anchors[net]:
                    origins.add((int(anchor_x - local.x), int(anchor_y - local.y)))
            for origin_x, origin_y in sorted(origins):
                origin = pcbnew.VECTOR2I(origin_x, origin_y)
                footprint.SetPosition(origin)
                box = _bbox_tuple(footprint.GetBoundingBox(False, False))
                if (box[0] < bounds[0] + margin_iu or box[1] < bounds[1] + margin_iu or
                        box[2] > bounds[2] - margin_iu or box[3] > bounds[3] - margin_iu):
                    continue
                if any(_overlap(box, other, clearance_iu) for other in placed_boxes):
                    continue
                net_points = []
                for pad in footprint.Pads():
                    net = item["pad_nets"].get(str(pad.GetNumber()))
                    if net and anchors.get(net):
                        point = pad.GetPosition()
                        nearest = min(math.hypot(point.x - x, point.y - y) for x, y in anchors[net])
                        net_points.append(nearest)
                if not net_points:
                    raise ValueError(f"{item['reference']} 没有可用于布局的已连接网锚点")
                score = sum(net_points)
                candidate = (score, int(angle), int(origin.x), int(origin.y), box)
                if best is None or candidate[:4] < best[:4]:
                    best = candidate
        if best is None:
            raise ValueError(f"{item['reference']} 在板框包围盒内找不到无重叠布局位置")
        score, angle, x, y, box = best
        footprint.SetOrientationDegrees(float(angle))
        footprint.SetPosition(pcbnew.VECTOR2I(x, y))
        item["placement"]["position_mm"] = {"x": pcbnew.ToMM(x), "y": pcbnew.ToMM(y)}
        item["placement"]["rotation_deg"] = float(angle)
        item["placement"]["placement_method"] = "deterministic-net-anchor-grid-search"
        item["placement"]["layout_cost_iu"] = score
        placed_boxes.append(box)
        results.append({"reference": item["reference"], "position_mm": item["placement"]["position_mm"],
                        "rotation_deg": float(angle), "layout_cost_iu": score,
                        "bbox_mm": [pcbnew.ToMM(value) for value in box]})
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--board", required=True, type=Path)
    parser.add_argument("--placements", required=True, type=Path)
    parser.add_argument("--summary", required=True, type=Path)
    parser.add_argument("--placement-options", type=Path,
                        help="generate positions using a deterministic, net-anchor-aware grid search")
    parser.add_argument("--auto-place-summary", type=Path)
    args = parser.parse_args()

    placements = json.loads(args.placements.read_text(encoding="utf-8"))
    if not isinstance(placements, list) or len(placements) < 2:
        raise ValueError("footprint batch 至少需要两个固定放置项")
    references = [item.get("placement", {}).get("reference") for item in placements
                  if isinstance(item, dict)]
    if len(references) != len(placements) or any(not isinstance(ref, str) or not ref for ref in references):
        raise ValueError("footprint batch 位号无效")
    if len(set(references)) != len(references):
        raise ValueError("footprint batch 位号重复")

    board = pcbnew.LoadBoard(str(args.board))
    if board is None:
        raise ValueError("pcbnew 无法读取目标 candidate board")
    existing = {str(item.GetReference()) for item in board.GetFootprints()}
    if existing.intersection(references):
        raise ValueError("footprint batch 中有位号已经在 PCB 中")
    auto_options = json.loads(args.placement_options.read_text(encoding="utf-8")) if args.placement_options else None
    if auto_options is not None:
        if not isinstance(auto_options, dict) or set(auto_options) != {
                "grid_mm", "edge_margin_mm", "footprint_clearance_mm", "rotations_deg"}:
            raise ValueError("KiCad autoplace options schema 无效")
        rotations = auto_options["rotations_deg"]
        if (not isinstance(rotations, list) or not rotations or
                any(type(angle) not in (int, float) or angle < 0 or angle >= 360 for angle in rotations) or
                len(rotations) != len(set(rotations))):
            raise ValueError("KiCad autoplace rotations 无效")
    bounds = board.GetBoardEdgesBoundingBox()
    items = []
    for entry in placements:
        library, plan = entry.get("library"), entry.get("placement")
        if not isinstance(library, dict) or not isinstance(plan, dict):
            raise ValueError("footprint batch 缺少 library/placement")
        nickname, name, library_path = library.get("nickname"), library.get("footprint_name"), library.get("path")
        ref, value, symbol_uuid = plan.get("reference"), plan.get("value"), plan.get("symbol_uuid")
        point, rotation = plan.get("position_mm"), plan.get("rotation_deg")
        pad_nets = plan.get("board_pad_nets", plan.get("pad_nets"))
        if not all(isinstance(item, str) and item for item in (nickname, name, library_path, ref, symbol_uuid)):
            raise ValueError("footprint batch identity fields 无效")
        if not isinstance(value, str) or not isinstance(point, dict) or set(point) != {"x", "y"}:
            raise ValueError(f"{ref} 的 value/position 无效")
        if not isinstance(pad_nets, dict) or not pad_nets:
            raise ValueError(f"{ref} 没有显式 pad→net 映射")
        x, y, angle = float(point["x"]), float(point["y"]), float(rotation)
        footprint = pcbnew.FootprintLoad(library_path, name)
        if footprint is None:
            raise ValueError(f"pcbnew 无法加载 {nickname}:{name}")
        pads = list(footprint.Pads())
        pad_numbers = [str(item.GetNumber()) for item in pads]
        if len(set(pad_numbers)) != len(pad_numbers) or set(pad_numbers) != set(pad_nets):
            raise ValueError(f"{ref} footprint pads 与原理图引脚映射不完全匹配")
        if auto_options is None:
            position = pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))
            if not bounds.GetLeft() <= position.x <= bounds.GetRight() or not bounds.GetTop() <= position.y <= bounds.GetBottom():
                raise ValueError(f"{ref} 封装原点超出板框包围盒")
        else:
            footprint.SetPosition(pcbnew.VECTOR2I(0, 0))
            footprint.SetOrientationDegrees(0)
        footprint.SetFPID(pcbnew.LIB_ID(nickname, name))
        footprint.SetReference(ref)
        footprint.SetValue(value)
        if auto_options is None:
            footprint.SetPosition(position)
            footprint.SetOrientationDegrees(angle)
        path = pcbnew.KIID_PATH()
        path.push_back(pcbnew.KIID(symbol_uuid))
        footprint.SetPath(path)
        for pad in pads:
            net_name = pad_nets[str(pad.GetNumber())]
            if net_name is None:
                pad.SetNetCode(0)
            else:
                net = board.FindNet(net_name)
                if net is None:
                    raise ValueError(f"{ref} 的目标板中不存在网络 {net_name!r}；需先同步网表")
                pad.SetNet(net)
        item = {"footprint": footprint, "entry": entry, "placement": plan,
                "reference": ref, "pad_nets": pad_nets,
                "bbox_area_iu": footprint.GetBoundingBox(False, False).GetWidth() *
                                footprint.GetBoundingBox(False, False).GetHeight()}
        items.append(item)

    auto_results = _auto_place(board, items, auto_options) if auto_options is not None else []
    staged = [(item["footprint"], item["entry"],
               float(item["placement"]["position_mm"]["x"]),
               float(item["placement"]["position_mm"]["y"]),
               float(item["placement"]["rotation_deg"])) for item in items]

    for footprint, _, _, _, _ in staged:
        board.Add(footprint)
    if not board.BuildConnectivity():
        raise ValueError("pcbnew 重建 batch connectivity 失败")
    zones_refilled = bool(list(board.Zones()))
    if zones_refilled and not pcbnew.ZONE_FILLER(board).Fill(board.Zones()):
        raise ValueError("批量新增封装后全板铜区重填失败")
    if not pcbnew.SaveBoard(str(args.board), board):
        raise ValueError("pcbnew 保存隔离 batch candidate 板失败")

    reloaded = pcbnew.LoadBoard(str(args.board))
    observed = []
    for _, entry, x, y, angle in staged:
        library, plan = entry["library"], entry["placement"]
        ref = plan["reference"]
        matches = [item for item in reloaded.GetFootprints() if str(item.GetReference()) == ref]
        if len(matches) != 1:
            raise ValueError(f"候选保存后不能唯一回读新增封装 {ref}")
        placed = matches[0]
        pad_nets = {str(pad.GetNumber()): (pad.GetNetname() or None) for pad in placed.Pads()}
        actual = {
            "reference": str(placed.GetReference()), "value": str(placed.GetValue()),
            "footprint_id": str(placed.GetFPIDAsString()), "path": str(placed.GetPath().AsString()),
            "position_mm": {"x": pcbnew.ToMM(placed.GetPosition().x), "y": pcbnew.ToMM(placed.GetPosition().y)},
            "rotation_deg": float(placed.GetOrientationDegrees()), "pad_nets": pad_nets,
            "zones_refilled": zones_refilled,
        }
        expected_id = f"{library['nickname']}:{library['footprint_name']}"
        if (actual["value"] != plan["value"] or actual["footprint_id"] != expected_id or
                actual["path"] != "/" + plan["symbol_uuid"] or pad_nets != plan.get("board_pad_nets", plan["pad_nets"])):
            raise ValueError(f"{ref} 写后回读的值/库/原理图身份/pad-net 不一致")
        if abs(actual["position_mm"]["x"] - x) > 0.000001 or abs(actual["position_mm"]["y"] - y) > 0.000001:
            raise ValueError(f"{ref} 写后回读坐标不一致")
        delta = (actual["rotation_deg"] - angle + 180.0) % 360.0 - 180.0
        if abs(delta) > 0.000001:
            raise ValueError(f"{ref} 写后回读角度不一致")
        observed.append(actual)
    args.summary.write_text(json.dumps(observed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.auto_place_summary is not None:
        args.auto_place_summary.write_text(json.dumps({
            "algorithm": "deterministic-net-anchor-grid-search",
            "options": auto_options,
            "placements": auto_results,
            "fixed_footprints": len(existing),
            "placement_count": len(auto_results),
            "limitations": ["使用板框包围盒和 footprint bounding boxes 做粗约束；实际轮廓、电气间距和制造规则由后续 DRC 差分复核。",
                            "目标函数最小化新增引脚到同网络现有焊盘/轨迹端点的最近距离，并约束封装包围盒不重叠。",
                            "布局结果是隔离 candidate 建议，不会写源工程或编辑器。"]},
            ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
