"""Run KiCad's bundled read-only collector on an explicitly named disk project."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from pathlib import PureWindowsPath
import subprocess

from .storage import external, initialize, new_id


COLLECTOR = Path(__file__).with_name("kicad_collect.py")
PROJECT_SUFFIX = ".kicad_pro"
SCHEMATIC_SUFFIX = ".kicad_sch"
BOARD_SUFFIX = ".kicad_pcb"
MAX_CAPTURE_SECONDS = 300
REQUIRED_ARTIFACTS = {"netlist.xml", "erc.json", "drc.json"}


def _input_file(value, suffix: str, label: str) -> Path:
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_file() or path.suffix.lower() != suffix:
        raise ValueError(f"{label} 必须是 {suffix} 文件")
    return path


def _tool_file(value, label: str) -> Path:
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"找不到 {label}: {path}")
    return path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _decode_output(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value or ""


def _normalized_artifacts(artifacts) -> list[dict]:
    if not isinstance(artifacts, list) or not artifacts:
        raise ValueError("KiCad 快照缺少原始 artifact 清单")
    normalized = []
    seen = set()
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise ValueError("KiCad artifact 清单格式无效")
        name, expected_hash = artifact.get("file"), artifact.get("sha256")
        if (not isinstance(name, str) or not name or Path(name).name != name or
                PureWindowsPath(name).name != name):
            raise ValueError("KiCad artifact 文件名无效")
        if name in seen:
            raise ValueError(f"KiCad artifact 文件重复: {name}")
        if (not isinstance(expected_hash, str) or len(expected_hash) != 64 or
                any(char not in "0123456789abcdefABCDEF" for char in expected_hash)):
            raise ValueError(f"KiCad artifact SHA256 格式无效: {name}")
        seen.add(name)
        normalized.append({"file": name, "sha256": expected_hash.lower()})
    if not REQUIRED_ARTIFACTS.issubset(seen):
        missing = ", ".join(sorted(REQUIRED_ARTIFACTS - seen))
        raise ValueError(f"KiCad artifact 清单缺少必需报告: {missing}")
    return normalized


def validate_snapshot_source(source: dict) -> dict:
    """Verify a task's KiCad snapshot reference and every archived raw artifact."""
    if not isinstance(source, dict) or source.get("kind") != "kicad_snapshot":
        raise ValueError("KiCad 快照来源格式无效")
    reference = source.get("reference")
    if not isinstance(reference, str) or not reference.strip():
        raise ValueError("KiCad 快照来源缺少 reference 路径")
    snapshot_path = external(Path(reference).expanduser())
    if not snapshot_path.is_file():
        raise ValueError("KiCad 快照来源文件缺失")
    snapshot_bytes = snapshot_path.read_bytes()
    snapshot_hash = hashlib.sha256(snapshot_bytes).hexdigest()
    if source.get("snapshot_sha256") != snapshot_hash:
        raise ValueError("KiCad 快照来源 SHA256 已变化")
    try:
        snapshot = json.loads(snapshot_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("KiCad 快照来源 JSON 无效") from exc
    if (not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1 or
            snapshot.get("backend") != "kicad" or snapshot.get("capture_state") != "disk_files"):
        raise ValueError("仅接受 schema_version=1 的 KiCad 磁盘态快照")

    normalized = _normalized_artifacts(snapshot.get("artifacts"))
    for artifact in normalized:
        name, expected_hash = artifact["file"], artifact["sha256"]
        artifact_path = snapshot_path.parent / name
        try:
            resolved = artifact_path.resolve(strict=True)
        except OSError as exc:
            raise ValueError(f"KiCad artifact 缺失: {name}") from exc
        if resolved.parent != snapshot_path.parent.resolve() or not resolved.is_file():
            raise ValueError(f"KiCad artifact 路径越界或无效: {name}")
        actual_hash = _sha256(resolved)
        if actual_hash != expected_hash:
            raise ValueError(f"KiCad artifact SHA256 已变化: {name}")

    if source.get("artifact_hashes") != normalized:
        raise ValueError("KiCad 来源 artifact 清单与快照不一致")
    return snapshot


def make_snapshot_source(snapshot_file) -> dict:
    snapshot_path = external(Path(snapshot_file).expanduser().resolve(strict=True))
    snapshot_bytes = snapshot_path.read_bytes()
    try:
        snapshot = json.loads(snapshot_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("KiCad 快照 JSON 无效") from exc
    if (not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1 or
            snapshot.get("backend") != "kicad" or snapshot.get("capture_state") != "disk_files"):
        raise ValueError("需要 schema_version=1 的 KiCad 磁盘态快照")
    snapshot_hash = hashlib.sha256(snapshot_bytes).hexdigest()
    artifact_hashes = snapshot.get("artifacts")
    normalized = _normalized_artifacts(artifact_hashes)
    inputs = snapshot.get("inputs")
    project_record = inputs.get("project") if isinstance(inputs, dict) else None
    project_name = project_record.get("file", "未知工程") if isinstance(project_record, dict) else "未知工程"
    source = {
        "id": "kicad-" + snapshot_hash[:12],
        "kind": "kicad_snapshot",
        "reference": str(snapshot_path),
        "locator": f"snapshot.json sha256={snapshot_hash}",
        "description": f"KiCad {snapshot.get('kicad_version', '未知版本')} 磁盘态快照：{project_name}",
        "review_status": "candidate",
        "snapshot_sha256": snapshot_hash,
        "artifact_hashes": normalized,
        "capture_state": "disk_files",
    }
    validate_snapshot_source(source)
    return source


def capture_project(project, schematic, board, kicad_cli, kicad_python) -> dict:
    """Capture a disk-file snapshot; this does not read live editor state."""
    project_path = _input_file(project, PROJECT_SUFFIX, "KiCad 工程")
    schematic_path = _input_file(schematic, SCHEMATIC_SUFFIX, "KiCad 原理图")
    board_path = _input_file(board, BOARD_SUFFIX, "KiCad PCB")
    cli_path = _tool_file(kicad_cli, "kicad-cli")
    python_path = _tool_file(kicad_python, "KiCad Python")

    source_paths = (project_path, schematic_path, board_path)
    if len({path.parent for path in source_paths}) != 1 or len({path.stem for path in source_paths}) != 1:
        raise ValueError("工程、原理图和 PCB 必须同目录且使用相同文件主名")
    if not COLLECTOR.is_file():
        raise ValueError(f"KiCad 采集脚本缺失: {COLLECTOR}")

    output_dir = external(initialize() / "kicad-captures" / new_id("kicad"))
    if output_dir.exists():
        raise ValueError("KiCad 采集目录已存在，拒绝覆盖")

    before_hashes = {str(path): _sha256(path) for path in source_paths}
    command = [
        str(python_path),
        str(COLLECTOR),
        "--kicad-cli", str(cli_path),
        "--project", str(project_path),
        "--schematic", str(schematic_path),
        "--board", str(board_path),
        "--output", str(output_dir),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=MAX_CAPTURE_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "collector-timeout.txt").write_text(
            f"Timed out after {MAX_CAPTURE_SECONDS} seconds.\n"
            + _decode_output(exc.stdout)
            + _decode_output(exc.stderr),
            encoding="utf-8",
        )
        raise ValueError(f"KiCad 只读采集超时；诊断输出保留在 {output_dir}") from exc

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "collector.stdout.txt").write_text(completed.stdout, encoding="utf-8")
    (output_dir / "collector.stderr.txt").write_text(completed.stderr, encoding="utf-8")
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()[-2000:]
        raise ValueError(
            f"KiCad 只读采集失败（退出码 {completed.returncode}）；"
            f"诊断输出保留在 {output_dir}。{detail}"
        )

    after_hashes = {str(path): _sha256(path) for path in source_paths}
    if before_hashes != after_hashes:
        raise ValueError(f"采集期间源工程文件发生变化；快照证据保留在 {output_dir}")

    snapshot_path = output_dir / "snapshot.json"
    if not snapshot_path.is_file():
        raise ValueError(f"KiCad 采集没有生成快照；诊断输出保留在 {output_dir}")
    try:
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"KiCad 快照 JSON 无效；诊断输出保留在 {output_dir}") from exc
    if not isinstance(snapshot, dict):
        raise ValueError(f"KiCad 快照格式无效；诊断输出保留在 {output_dir}")
    if (snapshot.get("backend") != "kicad" or
            snapshot.get("capture_state") != "disk_files" or
            snapshot.get("inputs", {}).get("project", {}).get("sha256") != before_hashes[str(project_path)] or
            snapshot.get("inputs", {}).get("schematic", {}).get("sha256") != before_hashes[str(schematic_path)] or
            snapshot.get("inputs", {}).get("board", {}).get("sha256") != before_hashes[str(board_path)]):
        raise ValueError(f"KiCad 快照身份或输入哈希不符；证据保留在 {output_dir}")
    try:
        make_snapshot_source(snapshot_path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"KiCad 快照 artifact 校验失败；证据保留在 {output_dir}。{exc}") from exc

    return {
        "capture_directory": str(output_dir),
        "snapshot_path": str(snapshot_path),
        "snapshot_sha256": _sha256(snapshot_path),
        "kicad_version": snapshot.get("kicad_version"),
        "capture_state": snapshot["capture_state"],
        "schematic": {
            key: snapshot.get("schematic", {}).get(key)
            for key in ("components", "nets", "net_nodes", "erc")
        },
        "board": {
            "counts": snapshot.get("board", {}).get("counts"),
            "drc": snapshot.get("board", {}).get("drc"),
        },
        "artifacts": snapshot.get("artifacts", []),
        "limitations": snapshot.get("limitations", []),
    }
