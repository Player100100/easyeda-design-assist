"""Fixed, provenance-bound manufacturing and documentation exports for KiCad."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile

from .storage import external, initialize, new_id, write_new


EXPORT_KINDS = {
    "schematic-pdf": "schematic",
    "schematic-svg": "schematic",
    "schematic-bom": "schematic",
    "schematic-netlist": "schematic",
    "pcb-stats": "board",
    "pcb-gerbers": "board",
    "pcb-drill": "board",
    "pcb-position": "board",
    "pcb-ipc2581": "board",
    "pcb-ipcd356": "board",
}
PROJECT_SUFFIX = ".kicad_pro"
SCHEMATIC_SUFFIX = ".kicad_sch"
BOARD_SUFFIX = ".kicad_pcb"
MAX_EXPORT_SECONDS = 300
PROJECT_SUFFIXES = {".kicad_dru", ".kicad_pcb", ".kicad_pro", ".kicad_sch", ".kicad_sym", ".kicad_wks"}
PROJECT_TABLES = {"fp-lib-table", "sym-lib-table"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolved_file(value, suffix: str, label: str) -> Path:
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_file() or path.suffix.casefold() != suffix:
        raise ValueError(f"{label} 必须是 {suffix} 文件")
    return path


def _project_inventory(folder: Path) -> list[Path]:
    selected = []
    for path in folder.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(folder)
        if path.suffix.casefold() in PROJECT_SUFFIXES:
            selected.append(path)
        elif relative.parent == Path(".") and path.name in PROJECT_TABLES:
            selected.append(path)
        elif any(part.casefold().endswith(".pretty") for part in relative.parts[:-1]):
            selected.append(path)
    return sorted(selected, key=lambda item: item.relative_to(folder).as_posix().casefold())


def _copy_inputs(source_folder: Path, work_folder: Path, roles: dict[str, Path]) -> list[dict]:
    inventory = []
    for source in _project_inventory(source_folder):
        relative = source.relative_to(source_folder)
        destination = work_folder / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        inventory.append({"path": relative.as_posix(), "sha256": _sha256(source)})
    for role, source in roles.items():
        destination = work_folder / source.name
        if not destination.is_file():
            shutil.copy2(source, destination)
            inventory.append({"path": source.name, "sha256": _sha256(source)})
    return sorted({item["path"]: item for item in inventory}.values(), key=lambda item: item["path"].casefold())


def _command(kind: str, work_folder: Path, output_folder: Path,
             schematic: Path | None, board: Path | None) -> list[str]:
    schem = work_folder / schematic.name if schematic is not None else None
    pcb = work_folder / board.name if board is not None else None
    out = output_folder / "result"
    if kind == "schematic-pdf":
        return ["sch", "export", "pdf", "--output", str(out.with_suffix(".pdf")), str(schem)]
    if kind == "schematic-svg":
        return ["sch", "export", "svg", "--output", str(out), str(schem)]
    if kind == "schematic-bom":
        return ["sch", "export", "bom", "--output", str(out.with_suffix(".csv")),
                "--fields", "Reference,Value,Footprint,QUANTITY,DNP", str(schem)]
    if kind == "schematic-netlist":
        return ["sch", "export", "netlist", "--format", "kicadxml",
                "--output", str(out.with_suffix(".xml")), str(schem)]
    if kind == "pcb-stats":
        return ["pcb", "export", "stats", "--format", "json", "--units", "mm",
                "--output", str(out.with_suffix(".json")), str(pcb)]
    if kind == "pcb-gerbers":
        return ["pcb", "export", "gerbers", "--output", str(out), "--board-plot-params", str(pcb)]
    if kind == "pcb-drill":
        return ["pcb", "export", "drill", "--output", str(out), "--generate-map", "--generate-report", str(pcb)]
    if kind == "pcb-position":
        return ["pcb", "export", "pos", "--format", "csv", "--units", "mm",
                "--output", str(out.with_suffix(".csv")), str(pcb)]
    if kind == "pcb-ipc2581":
        return ["pcb", "export", "ipc2581", "--units", "mm", "--output", str(out.with_suffix(".xml")), str(pcb)]
    if kind == "pcb-ipcd356":
        return ["pcb", "export", "ipcd356", "--output", str(out.with_suffix(".d356")), str(pcb)]
    raise ValueError("KiCad export kind 未实现")


def export_design(kind: str, project, kicad_cli, *, schematic=None, board=None) -> dict:
    """Export one fixed KiCad deliverable from a temporary copy and hash all inputs."""
    if kind not in EXPORT_KINDS:
        raise ValueError("KiCad export kind 无效")
    project_path = _resolved_file(project, PROJECT_SUFFIX, "KiCad 工程")
    tool = Path(kicad_cli).expanduser().resolve(strict=True)
    if not tool.is_file():
        raise ValueError(f"找不到 kicad-cli: {tool}")
    schematic_path = _resolved_file(schematic, SCHEMATIC_SUFFIX, "KiCad 原理图") if schematic else None
    board_path = _resolved_file(board, BOARD_SUFFIX, "KiCad PCB") if board else None
    required_role = EXPORT_KINDS[kind]
    if required_role == "schematic" and schematic_path is None:
        raise ValueError(f"{kind} 需要 --schematic")
    if required_role == "board" and board_path is None:
        raise ValueError(f"{kind} 需要 --board")

    design_files = [path for path in (project_path, schematic_path, board_path) if path is not None]
    if len({item.parent for item in design_files}) != 1 or len({item.stem.casefold() for item in design_files}) != 1:
        raise ValueError("工程、原理图和 PCB 必须同目录且同名")
    source_folder = project_path.parent
    roles = {"project": project_path}
    if schematic_path is not None:
        roles["schematic"] = schematic_path
    if board_path is not None:
        roles["board"] = board_path
    before = {role: _sha256(path) for role, path in roles.items()}

    root = external(initialize() / "kicad-exports" / new_id("kicad-export"))
    root.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="easyeda-assist-kicad-export-") as temporary:
        work_folder = Path(temporary)
        inventory = _copy_inputs(source_folder, work_folder, roles)
        args = _command(kind, work_folder, root, schematic_path, board_path)
        try:
            completed = subprocess.run(
                [str(tool), *args], cwd=work_folder, capture_output=True,
                text=True, encoding="utf-8", errors="replace",
                timeout=MAX_EXPORT_SECONDS, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f"KiCad {kind} 导出超时") from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip()[-2000:]
            raise ValueError(f"KiCad {kind} 导出失败（退出码 {completed.returncode}）：{detail}")

    after = {role: _sha256(path) for role, path in roles.items()}
    if before != after:
        raise ValueError("KiCad 导出期间源工程文件发生变化")
    current_inventory = [
        {"path": path.relative_to(source_folder).as_posix(), "sha256": _sha256(path)}
        for path in _project_inventory(source_folder)
    ]
    if inventory != current_inventory:
        raise ValueError("KiCad 导出期间工程子页或本地封装库发生变化")
    result_files = sorted((path for path in root.rglob("*") if path.is_file()), key=lambda item: item.name.casefold())
    if not result_files:
        raise ValueError(f"KiCad {kind} 导出没有生成文件")
    output_records = [{"file": path.relative_to(root).as_posix(), "sha256": _sha256(path), "size_bytes": path.stat().st_size}
                      for path in result_files]
    manifest = {
        "schema_version": 1,
        "kind": "kicad-export",
        "backend": "kicad",
        "export_kind": kind,
        "capture_state": "disk_files",
        "inputs": {role: {"file": path.name, "sha256": before[role]} for role, path in roles.items()},
        "project_inventory": inventory,
        "outputs": output_records,
        "limitations": [
            "导出在临时工程副本上运行，不保存或覆盖原始 KiCad 工程。",
            "导出文件、哈希和格式正确不代表设计已经完成 ERC/DRC、可制造性或实物验证。",
        ],
    }
    manifest_path = write_new(root / "manifest.json", manifest)
    return {"export_directory": str(root), "manifest_path": str(manifest_path),
            "export_kind": kind, "inputs": manifest["inputs"], "outputs": output_records,
            "manifest_sha256": _sha256(manifest_path), "limitations": manifest["limitations"]}
