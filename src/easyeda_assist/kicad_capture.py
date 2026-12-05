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
MAX_SNAPSHOT_BYTES = 100 * 1024 * 1024
MAX_LIVE_SOURCE_BYTES = 50 * 1024 * 1024
REQUIRED_DISK_ARTIFACTS = {"netlist.xml", "erc.json", "drc.json"}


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
    if len(snapshot_bytes) > MAX_SNAPSHOT_BYTES:
        raise ValueError("KiCad 快照超过 100 MiB 验证上限")
    snapshot_hash = hashlib.sha256(snapshot_bytes).hexdigest()
    if source.get("snapshot_sha256") != snapshot_hash:
        raise ValueError("KiCad 快照来源 SHA256 已变化")
    try:
        snapshot = json.loads(snapshot_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("KiCad 快照来源 JSON 无效") from exc
    if (not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1 or
            snapshot.get("backend") != "kicad"):
        raise ValueError("需要 schema_version=1 的 KiCad 快照")

    capture_state = snapshot.get("capture_state")
    if source.get("capture_state") != capture_state:
        raise ValueError("KiCad 来源 capture_state 与快照不一致")
    if capture_state == "disk_files":
        artifacts = snapshot.get("artifacts")
        if not isinstance(artifacts, list) or not artifacts:
            raise ValueError("KiCad 快照缺少原始 artifact 清单")
        normalized = []
        seen_artifacts = set()
        for artifact in artifacts:
            if not isinstance(artifact, dict):
                raise ValueError("KiCad artifact 清单格式无效")
            name, expected_hash = artifact.get("file"), artifact.get("sha256")
            if (not isinstance(name, str) or not name or Path(name).name != name or
                    PureWindowsPath(name).name != name):
                raise ValueError("KiCad artifact 文件名无效")
            if name in seen_artifacts:
                raise ValueError(f"KiCad artifact 文件重复: {name}")
            seen_artifacts.add(name)
            if (not isinstance(expected_hash, str) or len(expected_hash) != 64 or
                    any(char not in "0123456789abcdefABCDEF" for char in expected_hash)):
                raise ValueError("KiCad artifact SHA256 格式无效")
            artifact_path = snapshot_path.parent / name
            try:
                resolved = artifact_path.resolve(strict=True)
            except OSError as exc:
                raise ValueError(f"KiCad artifact 缺失: {name}") from exc
            if resolved.parent != snapshot_path.parent.resolve() or not resolved.is_file():
                raise ValueError(f"KiCad artifact 路径越界或无效: {name}")
            actual_hash = _sha256(resolved)
            if actual_hash != expected_hash.lower():
                raise ValueError(f"KiCad artifact SHA256 已变化: {name}")
            normalized.append({"file": name, "sha256": expected_hash.lower()})

        missing = REQUIRED_DISK_ARTIFACTS - seen_artifacts
        if missing:
            raise ValueError("KiCad artifact 清单缺少必需报告: " + ", ".join(sorted(missing)))

        if source.get("artifact_hashes") != normalized:
            raise ValueError("KiCad 来源 artifact 清单与快照不一致")
        inputs = snapshot.get("inputs")
        if isinstance(inputs, dict) and inputs.get("project_directory") is not None:
            project_root_value = inputs.get("project_directory")
            if not isinstance(project_root_value, str) or not project_root_value:
                raise ValueError("KiCad disk snapshot project_directory 无效")
            project_root = Path(project_root_value).expanduser()
            if not project_root.is_absolute():
                project_root = snapshot_path.parent / project_root
            project_root = project_root.resolve(strict=True)
            inventory = inputs.get("project_directory_files")
            if not isinstance(inventory, list) or not inventory:
                raise ValueError("KiCad disk snapshot 缺少 project directory inventory")
            expected_inventory = []
            for record in inventory:
                if not isinstance(record, dict) or not isinstance(record.get("path"), str):
                    raise ValueError("KiCad disk project inventory 格式无效")
                relative = Path(record["path"])
                if relative.is_absolute() or ".." in relative.parts:
                    raise ValueError("KiCad disk project inventory 路径越界")
                target = (project_root / relative).resolve(strict=True)
                if target.parent != (project_root / relative).parent.resolve():
                    raise ValueError("KiCad disk project inventory 不允许软链接越界")
                if _sha256(target) != record.get("sha256"):
                    raise ValueError(f"KiCad disk project inventory SHA256 已变化：{record['path']}")
                expected_inventory.append({"path": relative.as_posix(), "sha256": record["sha256"]})
            from .kicad_live import _project_files
            actual_inventory = [
                {"path": item.relative_to(project_root).as_posix(), "sha256": _sha256(item)}
                for item in _project_files(project_root)
            ]
            if expected_inventory != actual_inventory:
                raise ValueError("KiCad disk project files 已增加、删除或重命名")
            roles = (("project", ".kicad_pro"), ("schematic", ".kicad_sch"), ("board", ".kicad_pcb"))
            for role, suffix in roles:
                record = inputs.get(role)
                if not isinstance(record, dict) or not isinstance(record.get("file"), str):
                    raise ValueError(f"KiCad disk snapshot 缺少 {role} 主文件身份")
                filename = record["file"]
                bound = next((item for item in expected_inventory if item["path"] == filename), None)
                if (Path(filename).name != filename or Path(filename).suffix.casefold() != suffix or
                        not bound or bound["sha256"] != record.get("sha256")):
                    raise ValueError(f"KiCad disk snapshot 的 {role} 主文件不在绑定 inventory 中")
    elif capture_state == "live_ipc":
        live_document = snapshot.get("live_document")
        if not isinstance(live_document, dict):
            raise ValueError("KiCad IPC 快照缺少 live_document 对象")
        raw = live_document.get("board_source")
        if not isinstance(raw, str) or not raw:
            raise ValueError("KiCad IPC 快照缺少原始 PCB 文档源")
        raw_bytes = raw.encode("utf-8")
        if len(raw_bytes) > MAX_LIVE_SOURCE_BYTES:
            raise ValueError("KiCad IPC PCB 源超过 50 MiB 验证上限")
        raw_hash = hashlib.sha256(raw_bytes).hexdigest()
        if live_document.get("board_source_sha256") != raw_hash:
            raise ValueError("KiCad IPC 快照原始 PCB 文档源哈希不符")
        identity = snapshot.get("identity")
        inputs = snapshot.get("inputs")
        if not isinstance(identity, dict) or not isinstance(inputs, dict):
            raise ValueError("KiCad IPC 快照缺少工程/PCB 磁盘身份")
        for role, identity_key, suffix in (
                ("project", "project_file", ".kicad_pro"), ("board", "board_file", ".kicad_pcb")):
            record = inputs.get(role)
            path_value = identity.get(identity_key)
            if (not isinstance(record, dict) or not isinstance(path_value, str) or
                    Path(path_value).suffix.casefold() != suffix):
                raise ValueError(f"KiCad IPC 快照的 {role} 文件身份无效")
            source_path = Path(path_value).expanduser().resolve(strict=True)
            if not source_path.is_file() or source_path.name != record.get("file"):
                raise ValueError(f"KiCad IPC 快照引用的 {role} 文件丢失或身份变化")
            expected = record.get("disk_sha256")
            if not isinstance(expected, str) or _sha256(source_path) != expected.lower():
                raise ValueError(f"KiCad IPC 快照引用的 {role} 磁盘 SHA256 已变化")
        inventory = inputs.get("project_inventory")
        if not isinstance(inventory, list):
            raise ValueError("KiCad IPC 快照缺少工程/库文件 inventory")
        project_path = Path(identity["project_file"]).resolve()
        bound_inventory = []
        for record in inventory:
            if not isinstance(record, dict) or not isinstance(record.get("path"), str):
                raise ValueError("KiCad IPC 工程 inventory 格式无效")
            relative = Path(record["path"])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("KiCad IPC 工程 inventory 含路径越界")
            item_path = (project_path.parent / relative).resolve(strict=True)
            if item_path.parent != (project_path.parent / relative).parent.resolve():
                raise ValueError("KiCad IPC 工程 inventory 指向路径外")
            if _sha256(item_path) != record.get("sha256"):
                raise ValueError(f"KiCad IPC 工程/库文件 SHA256 已变化：{record['path']}")
            bound_inventory.append({"path": relative.as_posix(), "sha256": record["sha256"]})
        from .kicad_live import _project_files
        actual_inventory = [
            {"path": path.relative_to(project_path.parent).as_posix(), "sha256": _sha256(path)}
            for path in _project_files(project_path.parent)
        ]
        if bound_inventory != actual_inventory:
            raise ValueError("KiCad IPC 工程/库文件 inventory 已增加、删除或变化")
        normalized = []
        if source.get("artifact_hashes") != normalized:
            raise ValueError("KiCad IPC 来源不应引用磁盘 artifact")
    else:
        raise ValueError("KiCad 快照状态必须是 disk_files 或 live_ipc")
    return snapshot


def make_snapshot_source(snapshot_file) -> dict:
    snapshot_path = external(Path(snapshot_file).expanduser().resolve(strict=True))
    snapshot_bytes = snapshot_path.read_bytes()
    try:
        snapshot = json.loads(snapshot_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("KiCad 快照 JSON 无效") from exc
    if (not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1 or
            snapshot.get("backend") != "kicad" or
            snapshot.get("capture_state") not in {"disk_files", "live_ipc"}):
        raise ValueError("需要 schema_version=1 的 KiCad 磁盘态或实时 IPC 快照")
    snapshot_hash = hashlib.sha256(snapshot_bytes).hexdigest()
    artifact_hashes = snapshot.get("artifacts")
    if not isinstance(artifact_hashes, list):
        raise ValueError("KiCad 快照缺少 artifact 清单")
    normalized = [
        {"file": item.get("file"), "sha256": item.get("sha256", "").lower()}
        for item in artifact_hashes if isinstance(item, dict)
    ]
    if len(normalized) != len(artifact_hashes):
        raise ValueError("KiCad artifact 清单格式无效")
    inputs = snapshot.get("inputs")
    project_record = inputs.get("project") if isinstance(inputs, dict) else None
    identity = snapshot.get("identity")
    project_name = (project_record.get("file") if isinstance(project_record, dict) else
                    identity.get("project_name") if isinstance(identity, dict) else None) or "未知工程"
    source = {
        "id": "kicad-" + snapshot_hash[:12],
        "kind": "kicad_snapshot",
        "reference": str(snapshot_path),
        "locator": f"snapshot.json sha256={snapshot_hash}",
        "description": f"KiCad {snapshot.get('kicad_version', '未知版本')} {snapshot['capture_state']} 快照：{project_name}",
        "review_status": "candidate",
        "snapshot_sha256": snapshot_hash,
        "artifact_hashes": normalized,
        "capture_state": snapshot["capture_state"],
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
