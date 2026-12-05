"""Deterministic bounded grid placement for an unrouted KiCad board model."""
from __future__ import annotations

import math
import heapq


def _box(part, placement):
    variant = part["variants"][str(placement["angle"])]
    x, y = placement["x"], placement["y"]
    left, top, right, bottom = variant["box"]
    return left + x, top + y, right + x, bottom + y


def _overlap(a, b, clearance):
    return (a[0] < b[2] + clearance and b[0] < a[2] + clearance and
            a[1] < b[3] + clearance and b[1] < a[3] + clearance)


def _cost(parts, state):
    nets = {}
    for part in parts:
        position = state.get(part["reference"])
        if position is None:
            continue
        variant = part["variants"][str(position["angle"])]
        for pad in variant["pads"]:
            if pad["net"]:
                nets.setdefault(pad["net"], []).append((position["x"] + pad["x"], position["y"] + pad["y"]))
    return sum(max(x for x, _ in points) - min(x for x, _ in points) +
               max(y for _, y in points) - min(y for _, y in points)
               for points in nets.values() if len(points) > 1)


def _pad_position(by_ref, state, endpoint):
    reference = endpoint["reference"]
    position = state[reference]
    variant = by_ref[reference]["variants"][str(position["angle"])]
    pad = next((item for item in variant["pads"] if item["kiid"] == endpoint["pad_kiid"]), None)
    if pad is None:
        raise ValueError(f"布局 route intent 找不到焊盘：{reference}.{endpoint['pad']}")
    return position["x"] + pad["x"], position["y"] + pad["y"]


def _segments(path):
    return list(zip(path, path[1:]))


def _segment_conflict(first, second):
    (ax, ay), (bx, by) = first
    (cx, cy), (dx, dy) = second
    first_horizontal = ay == by
    second_horizontal = cy == dy
    if first_horizontal and second_horizontal:
        if ay != cy or max(min(ax, bx), min(cx, dx)) > min(max(ax, bx), max(cx, dx)):
            return False, False
        overlap = max(min(ax, bx), min(cx, dx)) < min(max(ax, bx), max(cx, dx))
        return False, overlap
    if not first_horizontal and not second_horizontal:
        if ax != cx or max(min(ay, by), min(cy, dy)) > min(max(ay, by), max(cy, dy)):
            return False, False
        overlap = max(min(ay, by), min(cy, dy)) < min(max(ay, by), max(cy, dy))
        return False, overlap
    if first_horizontal:
        crossing = min(ax, bx) < cx < max(ax, bx) and min(cy, dy) < ay < max(cy, dy)
        return crossing, False
    crossing = min(cx, dx) < ax < max(cx, dx) and min(ay, by) < cy < max(ay, by)
    return crossing, False


def _segment_obstacle_length(segment, boxes, clearance):
    (x1, y1), (x2, y2) = segment
    if y1 == y2:
        left, right = sorted((x1, x2))
        return sum(max(0, min(right, box[2] + clearance) - max(left, box[0] - clearance))
                   for box in boxes if box[1] - clearance <= y1 <= box[3] + clearance)
    top, bottom = sorted((y1, y2))
    return sum(max(0, min(bottom, box[3] + clearance) - max(top, box[1] - clearance))
               for box in boxes if box[0] - clearance <= x1 <= box[2] + clearance)


def _route_obstruction_score(reference, box, state, by_ref, route_intents, clearance):
    score = 0
    for intent in route_intents:
        if reference in {intent["source"]["reference"], intent["target"]["reference"]}:
            continue
        start = _pad_position(by_ref, state, intent["source"])
        end = _pad_position(by_ref, state, intent["target"])
        paths = [((start[0], start[1]), (end[0], start[1]), (end[0], end[1])),
                 ((start[0], start[1]), (start[0], end[1]), (end[0], end[1]))]
        path_obstructions = []
        for path in paths:
            compact = tuple(point for index, point in enumerate(path)
                            if index == 0 or point != path[index - 1])
            path_obstructions.append(sum(_segment_obstacle_length(segment, [box], clearance)
                                         for segment in _segments(compact)))
        score += intent["priority"] * min(path_obstructions)
    return score


def _route_metrics(parts, state, route_intents, clearance):
    """Score explicit two-pad route intents with a bounded orthogonal-path proxy."""
    if not route_intents:
        return {"route_intents": 0, "route_length_nm": 0, "weighted_route_length_nm": 0,
                "crossings": 0, "overlaps": 0, "bundle_inversions": 0,
                "obstructed_routes": 0, "routes": []}
    by_ref = {part["reference"]: part for part in parts}
    ordered = sorted(route_intents, key=lambda item: (-item["priority"], item.get("bundle", ""),
                                                       item.get("source_order", -1), item["net"]))
    routed = []
    route_length = 0
    weighted_route_length = 0
    crossing_count = 0
    overlap_count = 0
    obstructed_count = 0
    bundles = {}
    for intent in ordered:
        if "bundle" in intent:
            key = (intent["bundle"], intent["layer"], intent["source"]["reference"],
                   intent["target"]["reference"])
            bundles.setdefault(key, []).append(intent)
    bundle_inversions = sum(
        left["source_order"] < right["source_order"] and left["target_order"] > right["target_order"] or
        left["source_order"] > right["source_order"] and left["target_order"] < right["target_order"]
        for intents in bundles.values()
        for index, left in enumerate(intents) for right in intents[index + 1:])
    for intent in ordered:
        start = _pad_position(by_ref, state, intent["source"])
        end = _pad_position(by_ref, state, intent["target"])
        candidates = [((start[0], start[1]), (end[0], start[1]), (end[0], end[1])),
                      ((start[0], start[1]), (start[0], end[1]), (end[0], end[1]))]
        unique_candidates = []
        for candidate in candidates:
            compact = tuple(point for index, point in enumerate(candidate)
                            if index == 0 or point != candidate[index - 1])
            if compact not in unique_candidates:
                unique_candidates.append(compact)
        endpoint_refs = {intent["source"]["reference"], intent["target"]["reference"]}
        boxes = [_box(part, state[part["reference"]]) for part in parts
                 if part["reference"] not in endpoint_refs]
        options = []
        for path_index, path in enumerate(unique_candidates):
            segments = _segments(path)
            conflicts = [_segment_conflict(segment, old_segment)
                         for previous in routed if previous["layer"] == intent["layer"] and
                         previous["net"] != intent["net"]
                         for segment in segments for old_segment in previous["segments"]]
            crossings = sum(crossing for crossing, _ in conflicts)
            overlaps = sum(overlap for _, overlap in conflicts)
            obstruction_length = sum(_segment_obstacle_length(segment, boxes, clearance)
                                     for segment in segments)
            length = sum(abs(end_x - start_x) + abs(end_y - start_y)
                         for (start_x, start_y), (end_x, end_y) in segments)
            options.append(((crossings + overlaps, obstruction_length, length, path_index),
                            path, segments, obstruction_length, length, crossings, overlaps))
        _, path, segments, obstruction_length, length, crossings, overlaps = min(options, key=lambda item: item[0])
        route = {"net": intent["net"], "layer": intent["layer"], "path_nm": [list(point) for point in path],
                 "crossings": crossings, "overlaps": overlaps, "obstruction_length_nm": obstruction_length,
                 "length_nm": length}
        routed.append({"net": intent["net"], "layer": intent["layer"], "segments": segments})
        route_length += length
        weighted_route_length += length * intent["priority"]
        crossing_count += crossings
        overlap_count += overlaps
        obstructed_count += obstruction_length > 0
        route["blocked"] = obstruction_length > 0
        route["bundle"] = intent.get("bundle")
        route["source_order"] = intent.get("source_order")
        route["target_order"] = intent.get("target_order")
        routed[-1]["report"] = route
    return {"route_intents": len(route_intents), "route_length_nm": route_length,
            "weighted_route_length_nm": weighted_route_length, "crossings": crossing_count,
            "overlaps": overlap_count, "bundle_inversions": bundle_inversions,
            "obstructed_routes": obstructed_count,
            "routes": [item["report"] for item in routed]}


def _placement_key(parts, state, route_intents, clearance):
    hpwl = _cost(parts, state)
    routes = _route_metrics(parts, state, route_intents, clearance)
    return (routes["crossings"] + routes["overlaps"] + routes["bundle_inversions"],
            routes["obstructed_routes"], hpwl + routes["weighted_route_length_nm"], hpwl)


def solve(model, options):
    """Pack largest-first, then refine HPWL and explicit route-intent proxies."""
    parts, bounds = model["parts"], model["bounds"]
    by_ref = {part["reference"]: part for part in parts}
    if not parts or len(by_ref) != len(parts):
        raise ValueError("布局模型的器件位号为空或重复")
    grid, margin, clearance = (round(options[key] * 1_000_000)
                               for key in ("grid_mm", "edge_margin_mm", "footprint_clearance_mm"))
    if grid < 500_000 or margin < 0 or clearance < 0:
        raise ValueError("布局网格或净距无效")
    initial = {part["reference"]: dict(part["initial"]) for part in parts}
    route_intents = options.get("route_intents", [])
    route_intents_by_reference = {}
    for intent in route_intents:
        for reference in {intent["source"]["reference"], intent["target"]["reference"]}:
            route_intents_by_reference.setdefault(reference, []).append(intent)
    state = {part["reference"]: dict(part["initial"]) for part in parts if part["fixed"]}
    movable = sorted((part for part in parts if not part["fixed"]),
                     key=lambda part: (-max((v["box"][2] - v["box"][0]) * (v["box"][3] - v["box"][1])
                                             for v in part["variants"].values()), part["reference"]))
    if not movable:
        raise ValueError("没有可移动的已有封装；固定/锁定器件保持不变")
    candidate_evaluations = 0
    route_candidate_evaluations = 0

    def candidates(part):
        points = []
        for angle in options["rotations_deg"]:
            left, top, right, bottom = part["variants"][str(angle)]["box"]
            xmin, xmax = math.ceil(bounds[0] + margin - left), math.floor(bounds[2] - margin - right)
            ymin, ymax = math.ceil(bounds[1] + margin - top), math.floor(bounds[3] - margin - bottom)
            if xmin > xmax or ymin > ymax:
                continue
            size = ((xmax - xmin) // grid + 1) * ((ymax - ymin) // grid + 1)
            if len(points) + size > 100_000:
                raise ValueError("单封装布局候选超过 100000；请增大网格或缩小板框")
            points.extend({"angle": angle, "x": x, "y": y}
                          for x in range(xmin, xmax + 1, grid) for y in range(ymin, ymax + 1, grid))
        original = part["initial"]
        if original not in points:
            points.append(dict(original))
        return points

    positions = {part["reference"]: candidates(part) for part in movable}

    def choose(part, stage, current=None):
        nonlocal candidate_evaluations, route_candidate_evaluations
        boxes = [_box(by_ref[ref], position) for ref, position in stage.items() if ref != part["reference"]]
        best, best_key = None, None
        hpwl_candidates = []
        route_candidates = []
        corridor_candidates = []
        current_entry = None
        for placement in positions[part["reference"]]:
            candidate_evaluations += 1
            if candidate_evaluations > 2_000_000:
                raise ValueError("布局搜索超过 2000000 次；请增大网格或减少优化轮数")
            box = _box(part, placement)
            if (box[0] < bounds[0] + margin or box[1] < bounds[1] + margin or
                    box[2] > bounds[2] - margin or box[3] > bounds[3] - margin or
                    any(_overlap(box, other, clearance) for other in boxes)):
                continue
            trial = {**stage, part["reference"]: placement}
            # Count all parts while packing, using their previous positions for unplaced peers.
            complete = {**initial, **trial}
            score = _cost(parts, complete)
            distance = abs(placement["x"] - part["initial"]["x"]) + abs(placement["y"] - part["initial"]["y"])
            key = (score, 0 if placement == current else 1, distance, placement["angle"], placement["x"], placement["y"])
            if route_intents:
                hpwl_key = (-score, -(0 if placement == current else 1), -distance,
                            -placement["angle"], -placement["x"], -placement["y"], candidate_evaluations)
                route_distance = 0
                for intent in route_intents_by_reference.get(part["reference"], []):
                    start = _pad_position(by_ref, complete, intent["source"])
                    end = _pad_position(by_ref, complete, intent["target"])
                    route_distance += intent["priority"] * (abs(start[0] - end[0]) + abs(start[1] - end[1]))
                route_key = (-route_distance, -(0 if placement == current else 1), -distance,
                             -placement["angle"], -placement["x"], -placement["y"], candidate_evaluations)
                entry = (hpwl_key, dict(placement), complete)
                if placement == current:
                    current_entry = entry
                if len(hpwl_candidates) < 16:
                    heapq.heappush(hpwl_candidates, entry)
                elif hpwl_key > hpwl_candidates[0][0]:
                    heapq.heapreplace(hpwl_candidates, entry)
                route_entry = (route_key, dict(placement), complete)
                if len(route_candidates) < 16:
                    heapq.heappush(route_candidates, route_entry)
                elif route_key > route_candidates[0][0]:
                    heapq.heapreplace(route_candidates, route_entry)
                route_candidate_evaluations += 1
                if route_candidate_evaluations > 20_000:
                    raise ValueError("带 route intent 的布局评分超过 20000 次；请增大网格或减少优化轮数")
                obstruction_score = _route_obstruction_score(
                    part["reference"], box, complete, by_ref, route_intents, clearance)
                corridor_key = (-obstruction_score, -(0 if placement == current else 1), -distance,
                                -placement["angle"], -placement["x"], -placement["y"], candidate_evaluations)
                corridor_entry = (corridor_key, dict(placement), complete)
                if len(corridor_candidates) < 16:
                    heapq.heappush(corridor_candidates, corridor_entry)
                elif corridor_key > corridor_candidates[0][0]:
                    heapq.heapreplace(corridor_candidates, corridor_entry)
            elif best_key is None or key < best_key:
                best, best_key = dict(placement), key
        if route_intents:
            selected_candidates = {tuple(sorted(item[1].items())): item for item in hpwl_candidates}
            selected_candidates.update({tuple(sorted(item[1].items())): item for item in route_candidates})
            selected_candidates.update({tuple(sorted(item[1].items())): item for item in corridor_candidates})
            if current_entry is not None:
                selected_candidates[tuple(sorted(current_entry[1].items()))] = current_entry
            for _, placement, complete in selected_candidates.values():
                routes = _route_metrics(parts, complete, route_intents, clearance)
                hpwl = _cost(parts, complete)
                distance = abs(placement["x"] - part["initial"]["x"]) + abs(placement["y"] - part["initial"]["y"])
                crossing_risks = routes["crossings"] + routes["overlaps"] + routes["bundle_inversions"]
                key = (crossing_risks, routes["obstructed_routes"], hpwl + routes["weighted_route_length_nm"],
                       hpwl, 0 if placement == current else 1, distance,
                       placement["angle"], placement["x"], placement["y"])
                if best_key is None or key < best_key:
                    best, best_key = dict(placement), key
        if best is None:
            raise ValueError(f"{part['reference']} 找不到满足板框/封装包围盒净距的位置")
        return best

    for part in movable:
        state[part["reference"]] = choose(part, state)
    packed_cost = _cost(parts, state)
    packed_route_metrics = _route_metrics(parts, state, route_intents, clearance)
    packed_objective = _placement_key(parts, state, route_intents, clearance)
    passes = 0
    for _ in range(options["max_passes"]):
        changed = False
        for part in movable:
            previous = state[part["reference"]]
            state[part["reference"]] = choose(part, state, previous)
            changed |= previous != state[part["reference"]]
        passes += 1
        if not changed:
            break
    final_cost = _cost(parts, state)
    final_route_metrics = _route_metrics(parts, state, route_intents, clearance)
    if route_intents and _placement_key(parts, state, route_intents, clearance) > packed_objective:
        raise ValueError("布局 refinement 增加了路由优先级目标，拒绝结果")
    if final_cost > packed_cost and not route_intents:
        raise ValueError("布局 refinement 增加了 wirelength 目标，拒绝结果")
    return {"placements": state, "initial_hpwl_nm": _cost(parts, initial),
            "packed_hpwl_nm": packed_cost, "final_hpwl_nm": final_cost,
            "initial_route_metrics": _route_metrics(parts, initial, route_intents, clearance),
            "packed_route_metrics": packed_route_metrics, "final_route_metrics": final_route_metrics,
            "refinement_passes": passes, "candidate_evaluations": candidate_evaluations,
            "fixed_references": sorted(part["reference"] for part in parts if part["fixed"]),
            "moved_references": sorted(ref for ref, placement in state.items() if placement != initial[ref]),
            "algorithm": ("largest-first-grid-and-route-aware-hpwl-coordinate-descent" if route_intents else
                          "largest-first-grid-and-global-net-hpwl-coordinate-descent")}
