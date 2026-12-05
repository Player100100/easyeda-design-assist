"""Read a selected live KiCad PCB through the official IPC client."""
from __future__ import annotations

import hashlib
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from .kicad_capture import _sha256, make_snapshot_source
from .storage import external, initialize, new_id, write_new

MAX_LIVE_BOARD_SOURCE_BYTES = 50 * 1024 * 1024

def _connect(socket_path=None):
    try:
        from kipy import KiCad
    except ImportError as exc:
        raise ValueError(
            "实时 KiCad IPC 需要安装可选依赖 kicad-python；运行 pip install 'kicad-python>=0.9,<0.10'"
        ) from exc
    return KiCad(socket_path=socket_path, timeout_ms=5000)


def _position(point):
    return {"x_nm": point.x, "y_nm": point.y}


def _footprint_identity(footprint, board):
    library = footprint.definition.id
    return {
        "kiid": footprint.id.value,
        "reference": str(footprint.reference_field.text.value),
        "value": str(footprint.value_field.text.value),
        "library_id": f"{library.library}:{library.name}",
        "datasheet": str(footprint.datasheet_field.text.value),
        "description": str(footprint.description_field.text.value),
        "position_nm": _position(footprint.position),
        "orientation_deg": footprint.orientation.degrees,
        "layer": board.get_layer_name(footprint.layer),
        "locked": footprint.locked,
        "pads": sorted([
            {"kiid": pad.id.value, "number": str(pad.number), "net": pad.net.name,
             "position_nm": _position(pad.position)}
            for pad in footprint.definition.pads
        ], key=lambda pad: pad["kiid"]),
    }


def capture_live_board(*, socket_path=None, project_path=None, board_path=None, client=None,
                       document_type=None):
    """Capture live PCB data, preserving its unsaved state and binding the document identity."""
    if document_type is None:
        try:
            from kipy.proto.common.types import DocumentType
        except ImportError as exc:
            raise ValueError(
                "实时 KiCad IPC 需要安装可选依赖 kicad-python；运行 pip install 'kicad-python>=0.9,<0.10'"
            ) from exc
        document_type = DocumentType.DOCTYPE_PCB

    project = Path(project_path).expanduser().resolve(strict=True) if project_path else None
    board_file = Path(board_path).expanduser().resolve(strict=True) if board_path else None
    if project is None and board_file is None:
        raise ValueError("实时 IPC 快照必须指定 --project 或 --board 绑定目标工程身份")
    if project is not None and not project.is_file():
        raise ValueError("KiCad project_path 必须是工程文件")
    if board_file is not None and not board_file.is_file():
        raise ValueError("KiCad board_path 必须是 PCB 文件")
    if project is not None and project.suffix.lower() != ".kicad_pro":
        raise ValueError("project_path 必须指向 .kicad_pro 文件")
    if board_file is not None and board_file.suffix.lower() != ".kicad_pcb":
        raise ValueError("board_path 必须指向 .kicad_pcb 文件")

    client = client if client is not None else _connect(socket_path)
    version = str(client.get_version())
    documents = list(client.get_open_documents(document_type))
    if not documents:
        raise ValueError("当前 IPC 实例没有打开的 PCB 文档")

    def matches(document):
        if board_file is not None and Path(document.board_filename).name.casefold() != board_file.name.casefold():
            return False
        if project is not None:
            opened_project = Path(document.project.path) / document.project.name
            if opened_project.suffix.lower() != ".kicad_pro":
                opened_project = opened_project.with_suffix(".kicad_pro")
            if opened_project.resolve() != project:
                return False
        return True

    selected = [document for document in documents if matches(document)]
    if len(selected) != 1:
        if len(documents) > 1:
            raise ValueError("IPC 实例包含多个 PCB 或目标身份不匹配；请指定 project_path/board_path")
        raise ValueError("IPC 当前 PCB 与指定工程/板文件身份不匹配")

    document = selected[0]
    board = client.get_board()
    modified_reader = getattr(board, "is_document_modified", None)
    unsaved_edits = bool(modified_reader()) if callable(modified_reader) else None
    opened_project_file = Path(document.project.path) / document.project.name
    if opened_project_file.suffix.casefold() != ".kicad_pro":
        opened_project_file = opened_project_file.with_suffix(".kicad_pro")
    opened_project_file = opened_project_file.resolve(strict=True)
    opened_board_file = (Path(document.project.path) / document.board_filename).resolve(strict=True)
    if project is not None and project != opened_project_file:
        raise ValueError("KiCad IPC 活动工程文件与 --project 实际路径不匹配")
    if board_file is not None and board_file != opened_board_file:
        raise ValueError("KiCad IPC 活动 PCB 文件与 --board 实际路径不匹配")
    project = opened_project_file
    board_file = opened_board_file
    identity = {
        "board_filename": document.board_filename,
        "project_name": document.project.name,
        "project_path": document.project.path,
        "project_file": str(project),
        "board_file": str(board_file),
    }
    before_project_hash = _sha256(project)
    before_file_hash = _sha256(board_file)
    project_inventory_before = [
        {"path": path.relative_to(project.parent).as_posix(), "sha256": _sha256(path)}
        for path in _project_files(project.parent)
    ]
    board_source = board.get_as_string()
    if not isinstance(board_source, str) or not board_source:
        raise ValueError("KiCad IPC 未返回完整 PCB 文档源")
    if len(board_source.encode("utf-8")) > MAX_LIVE_BOARD_SOURCE_BYTES:
        raise ValueError("实时 KiCad PCB 源超过 50 MiB 快照上限")

    footprints = []
    for footprint in board.get_footprints():
        reference = str(footprint.reference_field.text.value)
        if not reference:
            raise ValueError("PCB 存在缺少位号的封装，拒绝生成可用于写入的快照")
        footprints.append(_footprint_identity(footprint, board))
    footprints.sort(key=lambda item: item["reference"])

    tracks = []
    for track in board.get_tracks():
        record = {
            "kiid": track.id.value,
            "kind": type(track).__name__,
            "net": track.net.name,
            "layer": board.get_layer_name(track.layer),
            "width_nm": track.width,
            "locked": track.locked,
        }
        for key in ("start", "mid", "end"):
            if hasattr(track, key):
                record[key + "_nm"] = _position(getattr(track, key))
        tracks.append(record)
    vias = [
        {
            "kiid": via.id.value,
            "net": via.net.name,
            "position_nm": _position(via.position),
            "diameter_nm": via.diameter,
            "drill_nm": via.drill_diameter,
            "locked": via.locked,
        }
        for via in board.get_vias()
    ]
    zones = [
        {
            "kiid": zone.id.value,
            "name": zone.name,
            "net": zone.net.name if zone.net is not None else None,
            "layers": [board.get_layer_name(layer) for layer in zone.layers],
            "clearance_nm": zone.clearance,
            "min_thickness_nm": zone.min_thickness,
            "filled_layers": [board.get_layer_name(layer) for layer in zone.filled_polygons],
            "locked": zone.locked,
        }
        for zone in board.get_zones()
    ]
    nets = sorted(net.name for net in board.get_nets())
    net_classes = [
        {
            "name": item.name,
            "clearance_nm": item.clearance,
            "track_width_nm": item.track_width,
            "via_diameter_nm": item.via_diameter,
            "via_drill_nm": item.via_drill,
        }
        for item in board.get_project().get_net_classes()
    ]
    stackup = [
        {
            "layer": board.get_layer_name(item.layer),
            "enabled": item.enabled,
            "thickness_nm": item.thickness,
            "material": item.material_name,
        }
        for item in board.get_stackup().layers
    ]
    selection = [
        {"kiid": item.id.value, "kind": type(item).__name__}
        for item in board.get_selection()
        if hasattr(item, "id")
    ]
    after_file_hash = _sha256(board_file)
    after_project_hash = _sha256(project)
    project_inventory_after = [
        {"path": path.relative_to(project.parent).as_posix(), "sha256": _sha256(path)}
        for path in _project_files(project.parent)
    ]
    if (before_file_hash != after_file_hash or before_project_hash != after_project_hash or
            project_inventory_before != project_inventory_after):
        raise ValueError("KiCad PCB、工程或工程库文件在 IPC 采集期间发生变化")
    final_documents = list(client.get_open_documents(document_type))
    final_matches = [item for item in final_documents if matches(item)]
    if len(final_matches) != 1 or board.get_as_string() != board_source:
        raise ValueError("采集期间 KiCad 文档身份或完整 PCB 源发生变化")

    snapshot = {
        "schema_version": 1,
        "backend": "kicad",
        "capture_state": "live_ipc",
        "capture_method": "kicad-python-official-ipc",
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "kicad_version": version,
        "identity": identity,
        "inputs": {
            "project": {"file": project.name, "disk_sha256": before_project_hash},
            "project_inventory": project_inventory_before,
            "board": {
                "file": document.board_filename,
                "disk_sha256": before_file_hash,
                "contains_unsaved_edits": unsaved_edits,
                "unsaved_state": "reported-by-api" if unsaved_edits is not None else "unknown",
            },
        },
        "live_document": {
            "board_source": board_source,
            "board_source_sha256": hashlib.sha256(board_source.encode("utf-8")).hexdigest(),
        },
        "board": {
            "counts": {
                "footprints": len(footprints),
                "tracks": len(tracks),
                "vias": len(vias),
                "zones": len(zones),
                "nets": len(nets),
            },
            "footprints": footprints,
            "tracks": tracks,
            "vias": vias,
            "zones": zones,
            "selection": selection,
            "nets": nets,
            "net_classes": net_classes,
            "stackup": stackup,
        },
        "artifacts": [],
        "limitations": [
            "这是指定 KiCad PCB 编辑器的实时 IPC 快照，包含未保存编辑的当前画布源。",
            "KiCad 10 的 PCB IPC 未暴露文档脏状态；contains_unsaved_edits=null 表示无法判断是否有未保存编辑。",
            "该快照未运行实时 DRC；kicad-cli DRC 只能检查磁盘版本，二者不能混为同一状态。",
            "快照记录的 kicad-python 0.9.x API 读取能力不能替代电气或制造验收。",
        ],
    }
    output_dir = external(initialize() / "kicad-live-captures" / new_id("kicad-live"))
    snapshot_path = write_new(output_dir / "snapshot.json", snapshot)
    return {
        "snapshot_path": str(snapshot_path),
        "snapshot_sha256": _sha256(snapshot_path),
        "capture_state": snapshot["capture_state"],
        "kicad_version": version,
        "identity": identity,
        "contains_unsaved_edits": unsaved_edits,
        "board": {
            **snapshot["board"]["counts"],
            "net_classes": len(net_classes),
            "stackup_layers": len(stackup),
        },
        "source_sha256": snapshot["live_document"]["board_source_sha256"],
        "limitations": snapshot["limitations"],
    }


def _project_files(source_dir: Path) -> list[Path]:
    candidates = []
    for path in source_dir.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(source_dir)
        if path.suffix.casefold() in {".kicad_dru", ".kicad_pcb", ".kicad_pro", ".kicad_sch",
                                      ".kicad_sym", ".kicad_wks"}:
            candidates.append(path)
        elif relative.parent == Path(".") and path.name in {"fp-lib-table", "sym-lib-table"}:
            candidates.append(path)
        elif any(part.casefold().endswith(".pretty") for part in relative.parts[:-1]):
            candidates.append(path)
    return sorted(candidates, key=lambda item: item.relative_to(source_dir).as_posix().casefold())


def audit_live_board(snapshot_file, kicad_cli, *, socket_path=None, client=None, document_type=None) -> dict:
    """Run KiCad CLI DRC on an isolated project copy containing the current IPC board source."""
    if document_type is None:
        try:
            from kipy.proto.common.types import DocumentType
        except ImportError as exc:
            raise ValueError(
                "实时 KiCad IPC 需要安装可选依赖 kicad-python；运行 pip install 'kicad-python>=0.9,<0.10'"
            ) from exc
        document_type = DocumentType.DOCTYPE_PCB

    snapshot_path = external(Path(snapshot_file).expanduser().resolve(strict=True))
    source = make_snapshot_source(snapshot_path)
    if source["capture_state"] != "live_ipc":
        raise ValueError("实时 PCB DRC 必须绑定 live_ipc 快照")
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    if snapshot.get("archived_handoff"):
        raise ValueError("handoff 历史快照不代表当前 editor；请重新采集 live DRC 基线")
    identity = snapshot["identity"]
    project_file = identity.get("project_file")
    if not isinstance(project_file, str) or not project_file:
        raise ValueError("实时 DRC 需要采集时绑定的 --project .kicad_pro 路径")
    project_path = Path(project_file).expanduser().resolve(strict=True)
    if not project_path.is_file() or project_path.suffix.casefold() != ".kicad_pro":
        raise ValueError("KiCad live snapshot 引用的 project 文件无效")
    board_path = project_path.parent / identity["board_filename"]
    if not board_path.is_file():
        raise ValueError("KiCad project 目录中找不到绑定的 PCB 磁盘文件")
    tool = Path(kicad_cli).expanduser().resolve(strict=True)
    if not tool.is_file():
        raise ValueError(f"找不到 kicad-cli: {tool}")

    client = client if client is not None else _connect(socket_path)
    documents = list(client.get_open_documents(document_type))
    target = identity
    matching = [item for item in documents if item.board_filename == target["board_filename"] and
                item.project.name == target["project_name"] and
                Path(item.project.path).resolve() == Path(target["project_path"]).resolve()]
    if len(matching) != 1:
        raise ValueError("运行实时 DRC 前，KiCad IPC 目标工程/板身份不再唯一或不匹配")
    board = client.get_board()
    board_source = board.get_as_string()
    source_hash = hashlib.sha256(board_source.encode("utf-8")).hexdigest()
    if source_hash != snapshot["live_document"]["board_source_sha256"]:
        raise ValueError("KiCad PCB 在快照后已经变化；请重新采集再运行实时 DRC")
    disk_hashes = {path: _sha256(path) for path in _project_files(project_path.parent)}

    run_dir = external(initialize() / "kicad-live-audits" / new_id("kicad-live-drc"))
    run_dir.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="easyeda-assist-kicad-live-drc-") as temporary:
        work = Path(temporary)
        for source_file in _project_files(project_path.parent):
            relative = source_file.relative_to(project_path.parent)
            destination = work / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, destination)
        live_board_path = work / identity["board_filename"]
        live_board_path.write_text(board_source, encoding="utf-8", newline="\n")
        drc_path = run_dir / "drc.json"
        command = [str(tool), "pcb", "drc", "--format", "json", "--severity-all",
                   "--schematic-parity", "--output", str(drc_path), str(live_board_path)]
        completed = subprocess.run(command, cwd=work, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=300, check=False)
        (run_dir / "kicad-cli.stdout.txt").write_text(completed.stdout, encoding="utf-8")
        (run_dir / "kicad-cli.stderr.txt").write_text(completed.stderr, encoding="utf-8")
        if completed.returncode != 0:
            raise ValueError(f"KiCad 实时 DRC 执行失败（退出码 {completed.returncode}）；证据保留在 {run_dir}")
        final_documents = list(client.get_open_documents(document_type))
        final_target = [item for item in final_documents if item.board_filename == target["board_filename"] and
                        item.project.name == target["project_name"] and
                        Path(item.project.path).resolve() == Path(target["project_path"]).resolve()]
        if len(final_target) != 1 or board.get_as_string() != board_source:
            raise ValueError(f"运行 DRC 期间 IPC PCB 文档发生变化；证据保留在 {run_dir}")
    if disk_hashes != {path: _sha256(path) for path in _project_files(project_path.parent)}:
        raise ValueError("运行 DRC 期间磁盘工程或支持库发生变化")
    report = json.loads(drc_path.read_text(encoding="utf-8"))
    cli_version = report.get("kicad_version")
    expected_major_minor_patch = str(snapshot.get("kicad_version", "")).split(" ", 1)[0]
    if cli_version != expected_major_minor_patch:
        raise ValueError(
            f"KiCad CLI 版本 {cli_version!r} 与 live IPC 编辑器版本 {expected_major_minor_patch!r} 不一致；"
            f"审计证据保留在 {run_dir}"
        )
    violations = report.get("violations", [])
    parity = report.get("schematic_parity", [])
    unconnected = report.get("unconnected_items", [])
    counts = Counter(item.get("severity", "unknown") for item in violations)
    inventory_records = [
        {"path": path.relative_to(project_path.parent).as_posix(), "sha256": value}
        for path, value in disk_hashes.items()
    ]
    schematic_path = project_path.with_suffix(".kicad_sch")
    schematic_sha256 = _sha256(schematic_path) if schematic_path.is_file() else None
    summary = {
        "schema_version": 1,
        "kind": "kicad-live-board-drc",
        "capture_state": "derived_from_live_ipc_board_source",
        "snapshot_path": str(snapshot_path),
        "snapshot_sha256": hashlib.sha256(snapshot_path.read_bytes()).hexdigest(),
        "board_source_sha256": source_hash,
        "identity": identity,
        "source_inputs": {
            "project_sha256": _sha256(project_path),
            "board_disk_sha256": _sha256(board_path),
            "schematic_file": schematic_path.name if schematic_path.is_file() else None,
            "schematic_sha256": schematic_sha256,
            "project_inventory": inventory_records,
        },
        "kicad_version": report.get("kicad_version"),
        "kicad_cli_path": str(tool),
        "drc": {
            "violations": len(violations),
            "by_severity": {key: counts[key] for key in ("error", "warning", "exclusion") if counts[key]},
            "unconnected_items": len(unconnected),
            "schematic_parity_issues": len(parity),
            "by_type": [{"type": key, "count": value} for key, value in Counter(
                item.get("type", "unknown") for item in violations
            ).most_common()],
        },
        "artifacts": [
            {"file": path.name, "sha256": _sha256(path), "size_bytes": path.stat().st_size}
            for path in (drc_path, run_dir / "kicad-cli.stdout.txt", run_dir / "kicad-cli.stderr.txt")
        ],
        "limitations": [
            "DRC 使用实时 IPC 获取的当前 PCB 原始源写入临时副本执行；原理图/ERC 仍来自磁盘工程。",
            "此过程不保存当前 PCB 编辑器文档；KiCad 10 不提供文档脏状态，实际运行状态保持 unknown。",
            "DRC 报告是规则检查结果，不构成电气功能、热、阻抗、EMC、制造或实板验收。",
        ],
    }
    summary_path = write_new(run_dir / "summary.json", summary)
    return {"audit_directory": str(run_dir), "summary_path": str(summary_path),
            "summary_sha256": _sha256(summary_path), **summary["drc"],
            "snapshot_sha256": summary["snapshot_sha256"], "board_source_sha256": source_hash,
            "limitations": summary["limitations"]}


def compare_live_drc(before_summary_path, after_summary_path) -> dict:
    """Compare two live-board DRC result archives against one identity and disk schematic baseline."""
    before_path = external(Path(before_summary_path).expanduser().resolve(strict=True))
    after_path = external(Path(after_summary_path).expanduser().resolve(strict=True))
    before = json.loads(before_path.read_text(encoding="utf-8"))
    after = json.loads(after_path.read_text(encoding="utf-8"))
    for label, record in (("before", before), ("after", after)):
        if record.get("schema_version") != 1 or record.get("kind") != "kicad-live-board-drc":
            raise ValueError(f"{label} 不是受支持的 live PCB DRC summary")
    if before.get("identity") != after.get("identity"):
        raise ValueError("live DRC 快照不是同一工程和 PCB editor 文档")
    if before.get("kicad_version") != after.get("kicad_version"):
        raise ValueError("live DRC 的 KiCad 版本不同")
    left_inputs, right_inputs = before.get("source_inputs"), after.get("source_inputs")
    if not isinstance(left_inputs, dict) or not isinstance(right_inputs, dict):
        raise ValueError("live DRC summary 缺少磁盘 schematic/source identity")
    for key in ("project_sha256", "schematic_file", "schematic_sha256", "project_inventory"):
        if left_inputs.get(key) != right_inputs.get(key):
            raise ValueError(f"live DRC 比较期间 {key} 发生变化")

    def raw_report(summary_path, summary):
        directory = summary_path.parent
        expected = next((item for item in summary.get("artifacts", []) if item.get("file") == "drc.json"), None)
        if not isinstance(expected, dict):
            raise ValueError("live DRC summary 缺少原始 drc.json SHA256")
        path = directory / expected["file"]
        if not path.is_file() or _sha256(path) != expected.get("sha256"):
            raise ValueError("live DRC 原始报告缺失或 SHA256 已变化")
        return json.loads(path.read_text(encoding="utf-8"))

    left_report, right_report = raw_report(before_path, before), raw_report(after_path, after)

    def differences(left_items, right_items):
        left_counts = Counter(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                              for item in left_items)
        right_counts = Counter(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                               for item in right_items)
        added, removed = [], []
        for key in sorted(set(left_counts) | set(right_counts)):
            delta = right_counts[key] - left_counts[key]
            if delta > 0:
                added.append({"count": delta, "finding": json.loads(key)})
            elif delta < 0:
                removed.append({"count": -delta, "finding": json.loads(key)})
        return added, removed

    violations_added, violations_removed = differences(
        left_report.get("violations", []), right_report.get("violations", []))
    unconnected_added, unconnected_removed = differences(
        left_report.get("unconnected_items", []), right_report.get("unconnected_items", []))
    parity_added, parity_removed = differences(
        left_report.get("schematic_parity", []), right_report.get("schematic_parity", []))
    result = {
        "schema_version": 1,
        "kind": "kicad-live-drc-difference",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "identity": before["identity"],
        "kicad_version": before["kicad_version"],
        "before_summary": {"path": str(before_path), "sha256": _sha256(before_path),
                           "snapshot_sha256": before.get("snapshot_sha256"),
                           "board_source_sha256": before.get("board_source_sha256")},
        "after_summary": {"path": str(after_path), "sha256": _sha256(after_path),
                          "snapshot_sha256": after.get("snapshot_sha256"),
                          "board_source_sha256": after.get("board_source_sha256")},
        "drc_changes": {"added": violations_added, "removed": violations_removed,
                        "net_added_items": sum(item["count"] for item in violations_added) -
                                           sum(item["count"] for item in violations_removed)},
        "unconnected_changes": {"added": unconnected_added, "removed": unconnected_removed},
        "schematic_parity_changes": {"added": parity_added, "removed": parity_removed},
        "same_disk_schematic_and_project_baseline": True,
        "engineering_validation": "not-established-by-drc-difference",
    }
    output_directory = external(initialize() / "kicad-live-drc-diffs" / new_id("kicad-live-drc-diff"))
    result_path = write_new(output_directory / "difference.json", result)
    return {"difference_path": str(result_path), "difference_sha256": _sha256(result_path),
            "drc_added": sum(item["count"] for item in violations_added),
            "drc_removed": sum(item["count"] for item in violations_removed),
            "unconnected_added": sum(item["count"] for item in unconnected_added),
            "parity_added": sum(item["count"] for item in parity_added),
            "engineering_validation": result["engineering_validation"]}
