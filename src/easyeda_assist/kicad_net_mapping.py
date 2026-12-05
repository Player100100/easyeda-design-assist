"""Resolve renamed KiCad nets from complete, UUID-bound existing pad groups."""
from __future__ import annotations

from .kicad_sexpr import Atom, parse


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _identity(node):
    ids = node.children("uuid") + node.children("tstamp")
    return ids[0].value() if len(ids) == 1 else None


def resolve_board_pad_nets(board_source, schematic_source, components, pad_nets):
    """Never infer aliases by name. Every old pad in a matched group must agree."""
    from .kicad_schematic import _symbols

    board, schematic = parse(board_source), parse(schematic_source)
    _need(board.kind == "kicad_pcb", "网络映射需要完整 KiCad PCB")
    symbols = _symbols(schematic)
    table = {item.value(1): item.value(2) for item in board.children("net")
             if len(item.items) == 3 and isinstance(item.items[1], Atom) and item.value(1).isdigit()}

    def name(node):
        entries = node.children("net")
        if not entries:
            return None
        _need(len(entries) == 1, "PCB 对象含重复 net 字段")
        net = entries[0]
        if len(net.items) == 3 and isinstance(net.items[1], Atom) and net.items[1].value.isdigit():
            return net.value(2) or None
        value = net.value()
        return table.get(value, net.value(1) if len(net.items) > 1 and isinstance(net.items[1], Atom) else value) or None

    groups = {}
    seen_references = set()
    for footprint in board.children("footprint"):
        reference = next((item.value(2) for item in footprint.children("property") if item.value() == "Reference"), None)
        if reference is None:
            reference = next((item.value(2) for item in footprint.children("fp_text") if item.value() == "reference"), None)
        _need(reference not in seen_references or reference is None, "PCB 位号重复，无法建立唯一网络映射")
        seen_references.add(reference)
        symbol = symbols.get(reference)
        path = footprint.children("path")
        symbol_uuid = symbol.one("uuid").value() if symbol is not None else None
        matched = (len(path) == 1 and symbol_uuid is not None and
                   path[0].value().rstrip("/").split("/")[-1] == symbol_uuid)
        for pad in footprint.children("pad"):
            board_net = name(pad)
            if not board_net:
                continue
            schematic_net = components.get(reference, {}).get("pins", {}).get(pad.value())
            valid = matched and bool(schematic_net) and _identity(footprint) and _identity(pad)
            witness = {"reference": reference, "symbol_uuid": symbol_uuid,
                       "footprint_uuid": _identity(footprint), "pad_uuid": _identity(pad),
                       "number": pad.value(), "schematic_net": schematic_net, "board_net": board_net}
            groups.setdefault(board_net, []).append((bool(valid), witness))
    board_names = set(table.values()) | set(groups)
    missing = {net for net in pad_nets.values() if net is not None and net not in board_names}
    if not missing:
        return dict(pad_nets), None

    aliases, witnesses = {}, []
    for net in sorted(missing):
        candidates = [(board_net, rows) for board_net, rows in groups.items()
                      if all(valid and row["schematic_net"] == net for valid, row in rows)]
        _need(len(candidates) == 1,
              f"原理图网络 {net!r} 在 PCB 中缺少唯一、完整且 UUID 绑定的旧焊盘网络映射；须先同步或修复工程")
        board_net, rows = candidates[0]
        _need(all(other == board_net for other, members in groups.items()
                  for _, member in members if member["schematic_net"] == net),
              f"原理图网络 {net!r} 在 PCB 中被分成多条网络；拒绝推断自动映射")
        aliases[net] = board_net
        witnesses.extend(row for _, row in rows)
    requested = {net for net in pad_nets.values() if net is not None}
    _need(len({aliases.get(net, net) for net in requested}) == len(requested),
          "两个原理图网络映射到同一 PCB 网络，拒绝合网")
    witnesses.sort(key=lambda row: (row["board_net"], row["reference"], row["number"], row["pad_uuid"]))
    return {number: aliases.get(net, net) for number, net in pad_nets.items()}, {
        "method": "complete-existing-pad-groups-and-symbol-uuid", "schematic_to_board": aliases, "witnesses": witnesses,
    }
