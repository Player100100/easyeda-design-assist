"""KiCad-Python child process for explicit disk-file read-only capture."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

import pcbnew


PROJECT_SUFFIXES = {".kicad_dru", ".kicad_pcb", ".kicad_pro", ".kicad_sch", ".kicad_sym", ".kicad_wks"}
PROJECT_TABLES = {"fp-lib-table", "sym-lib-table"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def selected_project_files(source_dir: Path) -> list[Path]:
    files = set()
    for entry in source_dir.rglob("*"):
        if not entry.is_file():
            continue
        relative = entry.relative_to(source_dir)
        suffix = entry.suffix.lower()
        if (suffix in PROJECT_SUFFIXES and
                (suffix != ".kicad_pro" or relative.parent == Path("."))):
            files.add(entry)
        elif relative.parent == Path(".") and entry.name in PROJECT_TABLES:
            files.add(entry)
        elif any(part.lower().endswith(".pretty") for part in relative.parts[:-1]):
            files.add(entry)
    return sorted(files, key=lambda path: path.relative_to(source_dir).as_posix().casefold())


def copy_project_inputs(source_dir: Path, target_dir: Path) -> list[dict]:
    inventory = []
    for source in selected_project_files(source_dir):
        relative = source.relative_to(source_dir)
        destination = target_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        inventory.append({"path": relative.as_posix(), "sha256": sha256(source)})
    return inventory


def run_cli(cli: Path, arguments: list[str], cwd: Path) -> None:
    result = subprocess.run(
        [str(cli), *arguments],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.stdout.strip():
        print(result.stdout.strip())
    if result.stderr.strip():
        print(result.stderr.strip())
    if result.returncode != 0:
        raise RuntimeError(f"kicad-cli exited with code {result.returncode}")


def severity_counts(items: list[dict]) -> dict[str, int]:
    counts = Counter(item.get("severity", "unknown") for item in items)
    return {key: counts[key] for key in ("error", "warning", "exclusion") if counts[key]}


def type_counts(items: list[dict]) -> list[dict]:
    return [
        {"type": name, "count": count}
        for name, count in Counter(item.get("type", "unknown") for item in items).most_common()
    ]


def read_board(board_path: Path) -> dict:
    board = pcbnew.LoadBoard(str(board_path))
    tracks_and_vias = list(board.GetTracks())
    vias = [item for item in tracks_and_vias if isinstance(item, pcbnew.PCB_VIA)]
    footprints = sorted(
        (
            {
                "reference": str(item.GetReference()),
                "value": str(item.GetValue()),
                "position_iu": {"x": item.GetPosition().x, "y": item.GetPosition().y},
                "layer": int(item.GetLayer()),
            }
            for item in board.GetFootprints()
        ),
        key=lambda item: item["reference"],
    )
    net_names = sorted(str(name) for name in board.GetNetsByName())
    return {
        "counts": {
            "footprints": len(footprints),
            "tracks": len(tracks_and_vias) - len(vias),
            "vias": len(vias),
            "zones": len(list(board.Zones())),
            "nets": len(net_names),
        },
        "footprints_summary": footprints,
        "net_names": net_names,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect a read-only KiCad disk snapshot.")
    parser.add_argument("--kicad-cli", required=True, type=Path)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--schematic", required=True, type=Path)
    parser.add_argument("--board", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    cli = args.kicad_cli.resolve(strict=True)
    project_path = args.project.resolve(strict=True)
    schematic_path = args.schematic.resolve(strict=True)
    board_path = args.board.resolve(strict=True)
    if not all(path.is_file() for path in (project_path, schematic_path, board_path)):
        parser.error("输入必须是工程、原理图和 PCB 文件")
    paths = (project_path, schematic_path, board_path)
    if len({path.parent for path in paths}) != 1 or len({path.stem for path in paths}) != 1:
        parser.error("工程、原理图和 PCB 必须同目录且使用相同文件主名")

    output_dir = args.output.resolve()
    if project_path.parent == output_dir or project_path.parent in output_dir.parents:
        parser.error("报告输出目录不得位于 KiCad 源工程目录内")
    output_dir.mkdir(parents=True, exist_ok=False)
    netlist_path = output_dir / "netlist.xml"
    erc_path = output_dir / "erc.json"
    drc_path = output_dir / "drc.json"
    board_path_out = output_dir / "board.json"
    before = {role: sha256(path) for role, path in (
        ("project", project_path), ("schematic", schematic_path), ("board", board_path)
    )}

    with tempfile.TemporaryDirectory(prefix="easyeda-assist-kicad-readonly-") as temporary_dir:
        work_dir = Path(temporary_dir)
        project_inventory = copy_project_inputs(project_path.parent, work_dir)
        schematic_copy = work_dir / schematic_path.name
        board_copy = work_dir / board_path.name

        run_cli(cli, [
            "sch", "export", "netlist", "--format", "kicadxml",
            "--output", str(netlist_path), str(schematic_copy),
        ], work_dir)
        run_cli(cli, [
            "sch", "erc", "--format", "json", "--severity-all",
            "--output", str(erc_path), str(schematic_copy),
        ], work_dir)
        run_cli(cli, [
            "pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity",
            "--output", str(drc_path), str(board_copy),
        ], work_dir)
        board_summary = read_board(board_copy)

    after = {role: sha256(path) for role, path in (
        ("project", project_path), ("schematic", schematic_path), ("board", board_path)
    )}
    if before != after:
        raise RuntimeError("An input design file changed during collection")
    if project_inventory != [
        {"path": path.relative_to(project_path.parent).as_posix(), "sha256": sha256(path)}
        for path in selected_project_files(project_path.parent)
    ]:
        raise RuntimeError("A project library or support file changed during collection")

    netlist_root = ET.parse(netlist_path).getroot()
    components = netlist_root.findall("./components/comp")
    nets = netlist_root.findall("./nets/net")
    erc = json.loads(erc_path.read_text(encoding="utf-8"))
    drc = json.loads(drc_path.read_text(encoding="utf-8"))
    erc_items = [item for sheet in erc.get("sheets", []) for item in sheet.get("violations", [])]
    drc_items = drc.get("violations", [])
    artifacts = [
        {"file": path.name, "sha256": sha256(path)}
        for path in (netlist_path, erc_path, drc_path)
    ]

    snapshot = {
        "schema_version": 1,
        "backend": "kicad",
        "capture_state": "disk_files",
        "capture_method": "kicad-cli-and-pcbnew-temporary-copy",
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "kicad_version": drc.get("kicad_version"),
        "pcbnew_version": pcbnew.GetBuildVersion(),
        "inputs": {
            "project": {"file": project_path.name, "sha256": before["project"]},
            "schematic": {"file": schematic_path.name, "sha256": before["schematic"]},
            "board": {"file": board_path.name, "sha256": before["board"]},
            "project_directory_files": project_inventory,
        },
        "schematic": {
            "components": len(components),
            "nets": len(nets),
            "net_nodes": sum(len(net.findall("node")) for net in nets),
            "erc": {
                "total_violations": len(erc_items),
                "by_severity": severity_counts(erc_items),
                "by_type": type_counts(erc_items),
            },
        },
        "board": {
            **board_summary,
            "drc": {
                "total_violations": len(drc_items),
                "unconnected_items": len(drc.get("unconnected_items", [])),
                "by_severity": severity_counts(drc_items),
                "by_type": type_counts(drc_items),
                "schematic_parity_issues": len(drc.get("schematic_parity", [])),
                "schematic_parity_by_type": type_counts(drc.get("schematic_parity", [])),
            },
        },
        "artifacts": artifacts,
        "limitations": [
            "这是 KiCad 磁盘文件快照，不包含编辑器中尚未保存的修改。",
            "ERC、DRC 和网表由 KiCad CLI 在临时工程副本上派生；结果不证明电气功能或可制造性。",
            "此采集没有使用 IPC，也不识别或绑定当前打开的 KiCad 窗口。",
        ],
    }
    snapshot_path = output_dir / "snapshot.json"
    snapshot_path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    print(f"Read-only snapshot written to {snapshot_path}")


if __name__ == "__main__":
    main()
