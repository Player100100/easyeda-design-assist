"""Advisory, source-based schematic layout checks; never infer connectivity.

Text extents and library graphics are approximations, not KiCad's renderer.
Reports deliberately keep a separate pending SVG review even with no findings.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import hashlib
import math
from pathlib import Path
import re

from .kicad_sexpr import Atom, Node, parse
from .storage import read_json

PAPERS = {"A5": (210, 148), "A4": (297, 210), "A3": (420, 297),
          "A2": (594, 420), "A1": (841, 594), "A0": (1189, 841)}
DEFAULT_POLICY = {
    "mode": "advisory", "grid_mm": 1.27, "min_text_height_mm": 1.27,
    "margin_mm": 10, "max_wire_length_mm": 50, "preferred_max_paper": "A3",
    "reserved_rectangles_mm": [], "blocks": [],
}
MAX_FINDINGS = 2000
MAX_PAIR_CHECKS = 1000000


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _finite(value, minimum=0, maximum=10000):
    return type(value) in (int, float) and math.isfinite(value) and minimum <= value <= maximum


def _bounds(value):
    return (isinstance(value, list) and len(value) == 4 and
            all(_finite(v, -10000) for v in value) and value[0] < value[2] and value[1] < value[3])


def policy(value=None):
    _need(value is None or isinstance(value, dict), "readability 必须为对象")
    result = deepcopy(DEFAULT_POLICY)
    if value is not None:
        _need(set(value) <= set(result), "readability 含未知字段")
        result.update(deepcopy(value))
    _need(result["mode"] in ("advisory", "strict"), "readability mode 无效")
    for key in ("grid_mm", "min_text_height_mm", "max_wire_length_mm"):
        _need(_finite(result[key], 0.1, 1000), f"readability {key} 无效")
    _need(_finite(result["margin_mm"], 0, 100), "readability margin_mm 无效")
    _need(isinstance(result["preferred_max_paper"], str) and result["preferred_max_paper"] in PAPERS,
          "readability preferred_max_paper 无效")
    reserved = result["reserved_rectangles_mm"]
    _need(isinstance(reserved, list) and len(reserved) <= 50 and all(_bounds(v) for v in reserved),
          "readability 保留区须为 [left,top,right,bottom] mm")
    blocks = result["blocks"]
    _need(isinstance(blocks, list) and len(blocks) <= 100, "readability blocks 无效")
    ids, references = set(), set()
    for block in blocks:
        _need(isinstance(block, dict) and set(block) == {"id", "title", "bounds_mm", "references"},
              "功能块须声明 id/title/bounds_mm/references")
        for key in ("id", "title"):
            _need(isinstance(block[key], str) and block[key].strip() and len(block[key]) <= 200,
                  f"功能块 {key} 无效")
        _need(block["id"] not in ids and _bounds(block["bounds_mm"]), "功能块 ID 重复或边界无效")
        ids.add(block["id"])
        refs = block["references"]
        _need(isinstance(refs, list) and refs and all(isinstance(r, str) and r for r in refs),
              "功能块 references 必须为非空位号列表")
        _need(len(refs) == len(set(refs)) and not references.intersection(refs), "功能块位号重复分配")
        references.update(refs)
    return result


def page(root):
    entry = root.one("paper")
    name = entry.value()
    portrait = any(isinstance(v, Atom) and v.value == "portrait" for v in entry.items[2:])
    size = PAPERS.get(name)
    if name == "User":
        size = float(entry.value(2)), float(entry.value(3))
        _need(all(_finite(v, 1) for v in size), "KiCad 自定义图纸尺寸无效")
    if size and portrait:
        size = size[1], size[0]
    return {"size": name, "portrait": portrait, "width_mm": size[0] if size else None,
            "height_mm": size[1] if size else None}


def _xy(node):
    return float(node.value()), float(node.value(2))


def _box(points):
    return [min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points)]


def _overlap(a, b):
    return min(a[2], b[2]) - max(a[0], b[0]) > 0.01 and min(a[3], b[3]) - max(a[1], b[1]) > 0.01


def _inside(a, b):
    return all((a[0] >= b[0] - 0.01, a[1] >= b[1] - 0.01,
                a[2] <= b[2] + 0.01, a[3] <= b[3] + 0.01))


def _hidden(node):
    return any(isinstance(v, Atom) and v.value == "hide" or
               isinstance(v, Node) and v.kind == "hide" and v.value() == "yes" for v in node.items)


def _hidden_text(node):
    return _hidden(node) or any(_hidden(effects) for effects in node.children("effects"))


def _text(node, identity, kind, reference=None):
    try:
        effects = node.one("effects")
        at = node.one("at")
        font = effects.one("font")
        size = font.one("size")
    except ValueError:
        return None
    if _hidden_text(node):
        return None
    x, y = _xy(at)
    angle = float(at.value(3))
    width, height = _xy(size)
    # Schematic stroke font widths vary, especially for CJK and formatting.
    # Keep the estimate explicit and use the real exported SVG for acceptance.
    content = node.value(2) if kind == "property" else node.value()
    lines = content.split("\n")
    extent = max(sum(1 if ord(c) > 127 else 0.7 for c in line) for line in lines) * width
    extent = max(extent, width * 0.5)
    total_height = height * (1 + (len(lines) - 1) * 1.5)
    justify = effects.children("justify")
    values = {v.value for v in justify[0].items if isinstance(v, Atom)} if justify else set()
    left = 0 if "left" in values else -extent if "right" in values else -extent / 2
    top = 0 if "top" in values else -total_height if "bottom" in values else -total_height / 2
    radians = math.radians(-angle)
    c, s = math.cos(radians), math.sin(radians)
    points = [(x + a * c - b * s, y + a * s + b * c)
              for a in (left, left + extent) for b in (top, top + total_height)]
    return {"id": identity, "kind": kind, "reference": reference, "bounds_mm": _box(points),
            "text": content, "height_mm": height}


def _symbol_body(definition, instance):
    if definition is None or definition.children("extends") or instance.children("mirror"):
        return None
    # Only complete, single-unit cached symbols are covered here.
    if instance.one("unit").value() != "1":
        return None
    if any(re.search(r"_[2-9][0-9]*_[0-9]+$", part.value()) for part in definition.children("symbol")):
        return None
    at = instance.one("at")
    angle = float(at.value(3))
    if angle not in (0, 90, 180, 270):
        return None
    points = []
    for part in definition.children("symbol"):
        for drawing in part.items[1:]:
            if not isinstance(drawing, Node):
                continue
            if drawing.kind == "rectangle":
                points.extend((_xy(drawing.one("start")), _xy(drawing.one("end"))))
            elif drawing.kind == "polyline":
                points.extend(_xy(p) for p in drawing.one("pts").children("xy"))
            elif drawing.kind == "circle":
                x, y = _xy(drawing.one("center"))
                r = float(drawing.one("radius").value())
                points.extend(((x - r, y - r), (x + r, y + r)))
            elif drawing.kind == "pin":
                points.append(_xy(drawing.one("at")))
            else:
                return None  # arcs, text and unknown graphics need renderer review
    if not points:
        return None
    # Library Y increases upwards; sheet Y increases downwards.
    x, y = _xy(at)
    c, s = round(math.cos(math.radians(angle))), round(math.sin(math.radians(angle)))
    return _box([(x + a * c - b * s, y - a * s - b * c) for a, b in points])


def analyze(source, requested_policy=None, *, baseline=False):
    settings = policy(requested_policy)
    root = parse(source)
    _need(root.kind == "kicad_sch", "输入不是 KiCad 原理图")
    paper = page(root)
    findings, counts, unsupported = [], Counter(), []

    def finding(code, objects, message, bounds=None):
        counts[code] += 1
        if len(findings) < MAX_FINDINGS:
            findings.append({"code": code, "objects": objects, "message": message, "bounds_mm": bounds})

    objects, texts, bodies, wires, anchors, refs = [], [], [], [], [], {}
    definitions = root.children("lib_symbols")
    definitions = {d.value(): d for d in definitions[0].children("symbol")} if definitions else {}
    for index, node in enumerate(root.items):
        if not isinstance(node, Node):
            continue
        kind = node.kind
        identity = node.one("uuid").value() if node.children("uuid") else f"{kind}:{index}"
        if kind == "symbol":
            properties = {p.value(): p for p in node.children("property")}
            ref = properties["Reference"].value(2)
            _need(ref not in refs, "可读性检查暂不支持重复位号/多单元符号")
            refs[ref] = node
            anchors.append((ref, _xy(node.one("at"))))
            box = _symbol_body(definitions.get(node.one("lib_id").value()), node)
            if box:
                body = {"id": ref, "kind": "symbol", "reference": ref, "bounds_mm": box}
                objects.append(body)
                bodies.append(body)
            else:
                unsupported.append({"object": ref, "reason": "符号图形/镜像/朝向尚未估算"})
            for name, prop in properties.items():
                item = _text(prop, f"{ref}.{name}", "property", ref)
                if item and item["text"]:
                    texts.append(item)
                elif not _hidden_text(prop) and prop.value(2):
                    unsupported.append({"object": f"{ref}.{name}", "reason": "字段缺少可估算的可见 effects/at/font"})
        elif kind in {"text", "label", "global_label", "hierarchical_label"}:
            item = _text(node, identity, kind)
            if item:
                texts.append(item)
            elif not _hidden_text(node) and node.value():
                unsupported.append({"object": identity, "reason": "文字缺少可估算的可见 effects/at/font"})
            if kind != "text":
                anchors.append((identity, _xy(node.one("at"))))
        elif kind == "wire":
            points = [_xy(p) for p in node.one("pts").children("xy")]
            _need(len(points) == 2, "可读性检查仅支持双端点导线")
            box = _box(points)
            wire = {"id": identity, "kind": kind, "bounds_mm": box}
            objects.append(wire)
            wires.append(wire)
            anchors.extend((identity, point) for point in points)
            if box[0] != box[2] and box[1] != box[3]:
                unsupported.append({"object": identity, "reason": "斜线遮挡检查尚未覆盖"})
            if math.dist(*points) > settings["max_wire_length_mm"]:
                finding("long_wire", [identity], "长导线：复核局部路径与跨块标签的取舍。", box)
        elif kind == "rectangle":
            objects.append({"id": identity, "kind": kind,
                            "bounds_mm": _box([_xy(node.one("start")), _xy(node.one("end"))])})
        elif kind in {"junction", "no_connect"}:
            point = _xy(node.one("at"))
            anchors.append((identity, point))
            objects.append({"id": identity, "kind": kind, "bounds_mm": [*point, *point]})
        elif kind in {"sheet", "bus", "bus_entry", "text_box", "image", "polyline", "circle", "arc"}:
            unsupported.append({"object": identity, "reason": f"{kind} 尚未做净距估算"})
    objects.extend(texts)
    for item in texts:
        if item["height_mm"] < settings["min_text_height_mm"] - 0.001:
            finding("small_text", [item["id"]], "文字低于计划最小字高。", item["bounds_mm"])
    for identity, (x, y) in anchors:
        grid = settings["grid_mm"]
        if any(abs(v / grid - round(v / grid)) > 1e-5 for v in (x, y)):
            finding("off_grid", [identity], "连接锚点偏离计划网格；用 ERC/网表验证，勿自动吸附。", [x, y, x, y])
    if paper["width_mm"] is None:
        unsupported.append({"object": "paper", "reason": "图纸格式不在当前 ISO/User 范围内"})
    else:
        width, height, margin = paper["width_mm"], paper["height_mm"], settings["margin_mm"]
        safe = [margin, margin, width - margin, height - margin]
        for item in objects:
            if not _inside(item["bounds_mm"], safe):
                finding("page_margin", [item["id"]], "对象超出图纸或进入页边保留区。", item["bounds_mm"])
            for reserved in settings["reserved_rectangles_mm"]:
                # Degenerate wire boxes still need to respect reserved areas.
                box = item["bounds_mm"]
                inflated = [box[0] - 0.01, box[1] - 0.01, box[2] + 0.01, box[3] + 0.01]
                if _overlap(inflated, reserved):
                    finding("reserved_area", [item["id"]], "对象进入显式标题栏/保留区。", box)
        preferred = PAPERS[settings["preferred_max_paper"]]
        if width * height > preferred[0] * preferred[1]:
            finding("large_paper", ["paper"], "图纸大于计划推荐尺寸；复核打印字高、留白及人工分页方案。")
    # Bound pair work on imported drawings; incomplete coverage is reported.
    pairs = 0
    pair_limit_reached = False
    colliders = texts + bodies
    for i, first in enumerate(colliders):
        for second in colliders[i + 1:]:
            pairs += 1
            if pairs > MAX_PAIR_CHECKS:
                pair_limit_reached = True
                break
            if first["kind"] == second["kind"] == "symbol":
                code = "symbol_overlap"
            elif first["kind"] == "symbol" or second["kind"] == "symbol":
                # Pin extents inflate body boxes; this is only a suspicion.
                code = "text_symbol_overlap"
            else:
                code = "text_overlap"
            if _overlap(first["bounds_mm"], second["bounds_mm"]):
                finding(code, [first["id"], second["id"]], "估算包围盒重叠，需查看 SVG。", first["bounds_mm"])
        if pair_limit_reached:
            break
    for text in texts:
        for wire in wires:
            pairs += 1
            if pairs > MAX_PAIR_CHECKS:
                pair_limit_reached = True
                break
            box = wire["bounds_mm"]
            if (box[0] == box[2] or box[1] == box[3]) and _overlap(
                    text["bounds_mm"], [box[0] - 0.05, box[1] - 0.05, box[2] + 0.05, box[3] + 0.05]):
                # Labels intentionally touch their anchor wire along the baseline.
                if text["kind"] in {"label", "global_label", "hierarchical_label"}:
                    continue
                finding("wire_text_overlap", [wire["id"], text["id"]], "导线可能穿过文字，需查看 SVG。", text["bounds_mm"])
        if pair_limit_reached:
            break
    if pair_limit_reached:
        unsupported.append({"object": "pair_checks", "reason": f"达到 {MAX_PAIR_CHECKS} 对上限，部分遮挡尚未检查"})
    assigned = set()
    if paper["width_mm"] is not None:
        safe_block_area = [settings["margin_mm"], settings["margin_mm"],
                           paper["width_mm"] - settings["margin_mm"],
                           paper["height_mm"] - settings["margin_mm"]]
        for block in settings["blocks"]:
            if not _inside(block["bounds_mm"], safe_block_area):
                finding("functional_block_page_margin", [block["id"]],
                        "功能区越过图纸安全边距。", block["bounds_mm"])
            for reserved in settings["reserved_rectangles_mm"]:
                if _overlap(block["bounds_mm"], reserved):
                    finding("functional_block_reserved_area", [block["id"]],
                            "功能区进入显式标题栏/保留区。", block["bounds_mm"])
    for block in settings["blocks"]:
        missing = set(block["references"]) - set(refs)
        _need(baseline or not missing, f"功能块 {block['id']} 位号不存在: {sorted(missing)}")
        assigned.update(block["references"])
        for item in objects:
            if item.get("reference") in block["references"] and not _inside(item["bounds_mm"], block["bounds_mm"]):
                finding("outside_functional_block", [block["id"], item["id"]], "符号/字段未完整位于所属功能区。", item["bounds_mm"])
        labels = [t for t in texts if t["kind"] in {"label", "global_label"} and _inside(t["bounds_mm"], block["bounds_mm"])]
        if len(labels) >= max(6, 2 * len(block["references"])):
            finding("label_heavy_block", [block["id"]], "本块依赖较多标签，复核是否应将局部关系改为可见短线。")
        frames = [o for o in objects if o["kind"] == "rectangle" and
                  all(abs(a - b) < 0.01 for a, b in zip(o["bounds_mm"], block["bounds_mm"]))]
        titles = [t for t in texts if t["kind"] == "text" and t["text"] == block["title"] and
                  _inside(t["bounds_mm"], block["bounds_mm"])]
        if not frames or not titles:
            finding("functional_block_annotation", [block["id"]], "功能区缺少匹配的图框/可见标题。", block["bounds_mm"])
    ordinary = {ref for ref in refs if not ref.startswith("#")}
    if len(ordinary) > 1 and not settings["blocks"]:
        finding("functional_blocks_unspecified", [], "尚未声明功能块归属、边界及阅读顺序。")
    elif settings["blocks"] and ordinary - assigned:
        finding("unassigned_symbols", sorted(ordinary - assigned), "器件尚未分配到功能区。")
    for i, block in enumerate(settings["blocks"]):
        for other in settings["blocks"][i + 1:]:
            if _overlap(block["bounds_mm"], other["bounds_mm"]):
                finding("functional_blocks_overlap", [block["id"], other["id"]], "功能区边界重叠。")
    return {"schema_version": 1, "kind": "kicad-schematic-readability", "policy": settings,
            "schematic_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(), "page": paper,
            "metrics": {"symbols": len(refs), "visible_texts": len(texts), "wires": len(wires),
                        "labels": sum(t["kind"] in {"label", "global_label", "hierarchical_label"} for t in texts)},
            "finding_count": sum(counts.values()), "counts_by_code": dict(sorted(counts.items())),
            "findings": findings, "findings_truncated": sum(counts.values()) > len(findings),
            "unsupported": unsupported, "coverage": "partial" if unsupported else "estimated",
            "policy_passed": settings["mode"] == "advisory" or not (counts or unsupported),
            "visual_review": "pending", "engineering_verified": False,
            "manual_checks": ["查看同源整页及各功能块 SVG，复核实际字形、引脚名与间距。",
                              "按电路核对输入→处理→输出、电源/地、反馈及去耦的阅读路径。",
                              "核对自定义图框/标题栏；检查器不解析 worksheet，应显式声明保留区。",
                              "完整引脚网表与 ERC 单独核验；本报告不判断连接关系。"]}


def summary(report):
    return {key: report[key] for key in ("finding_count", "counts_by_code", "coverage", "policy_passed", "visual_review")}


def compare_reports(before, after):
    """Keep old defects visible, and fail closed when strict diff is incomplete."""
    def keys(report):
        return Counter((item["code"], tuple(item["objects"]), tuple(item["bounds_mm"] or []))
                       for item in report["findings"])

    def unsupported(report):
        return Counter((item.get("object"), item.get("reason")) for item in report["unsupported"])

    introduced = [{"code": code, "objects": list(objects), "bounds_mm": list(bounds), "count": count}
                  for (code, objects, bounds), count in (keys(after) - keys(before)).items()]
    introduced_unsupported = [{"object": obj, "reason": reason, "count": count}
                              for (obj, reason), count in (unsupported(after) - unsupported(before)).items()]
    complete = not (before["findings_truncated"] or after["findings_truncated"] or
                    any(item["object"] == "pair_checks" for item in before["unsupported"] + after["unsupported"]))
    return {"introduced_findings": introduced, "introduced_unsupported": introduced_unsupported,
            "comparison_complete": complete,
            "policy_passed": after["policy"]["mode"] == "advisory" or
                             complete and not introduced and not introduced_unsupported}


def review_readability(schematic, policy_path=None):
    path = Path(schematic).resolve(strict=True)
    _need(path.is_file() and path.suffix == ".kicad_sch", "需要 KiCad 原理图文件")
    settings = read_json(Path(policy_path)) if policy_path else None
    report = analyze(path.read_bytes().decode("utf-8"), settings)
    return {**report, "schematic": str(path), "writes_original": False, "writes_editor": False}
