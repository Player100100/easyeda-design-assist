"""Save reviewed KiCad candidates as new project packages with portable evidence."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath, PureWindowsPath

from .kicad_live import _project_files
from .storage import digest, external, now, read_json, write_new


CANDIDATES = {
    "kicad-schematic-candidate": ("project", "candidate_schematic", "candidate_sha256"),
    "kicad-footprint-candidate": ("candidate_project", "candidate_board", "candidate_board_sha256"),
    "kicad-footprint-batch-candidate": ("candidate_project", "candidate_board", "candidate_board_sha256"),
    "kicad-autoroute-candidate": ("candidate_project", "candidate_board", "candidate_board_sha256"),
    "kicad-existing-footprint-layout-candidate": ("candidate_project", "candidate_board", "candidate_board_sha256"),
    "kicad-board-edit-candidate": ("candidate_project", "candidate_board", "candidate_board_sha256"),
}
EXPORTABLE = {
    "electrical_checks_passed_visual_review_pending", "candidate_placed_no_new_drc_errors",
    "candidate_placed_drc_review_required", "candidate_batch_placed_no_new_drc_errors",
    "candidate_batch_placed_drc_review_required", "candidate_routed_no_new_errors",
    "candidate_selected_nets_routed_no_new_errors", "candidate_requires_drc_review",
    "candidate_layout_no_new_drc_errors", "candidate_layout_drc_review_required",
    "candidate_board_edit_no_new_findings", "candidate_board_edit_drc_review_required",
}
MAX_FILES = 20_000
MAX_BYTES = 1024 * 1024 * 1024


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _relative(value):
    _need(isinstance(value, str) and value and "\\" not in value and ":" not in value,
          "KiCad package 文件必须使用相对 POSIX 路径")
    path = PurePosixPath(value)
    _need(not path.is_absolute() and not PureWindowsPath(value).drive and
          all(part not in {"", ".", ".."} and not part.endswith((" ", ".")) for part in value.split("/")),
          "KiCad package 文件路径越界或未规范化")
    return path


def _bound_file(root, relative):
    parts = _relative(relative).parts
    path = root.joinpath(*parts)
    resolved = path.resolve(strict=True)
    _need(root in resolved.parents and resolved.is_file(), "KiCad package 文件路径越界或不是文件")
    _need(not any(part.is_symlink() or getattr(part, "is_junction", lambda: False)()
                  for part in (path, *path.parents) if part != root),
          "KiCad package 文件不得通过符号链接或 junction 访问")
    return resolved


def _released_project_files(root):
    """Drop KiCad-local preferences and router staging documents from the opened release."""
    return [item for item in _project_files(root)
            if item.suffix.casefold() != ".kicad_prl" and ".ses-staging." not in item.name.casefold()]


def _records(root, records):
    _need(isinstance(records, list) and 0 < len(records) <= MAX_FILES, "KiCad package 文件清单无效或过大")
    result, seen, total = [], set(), 0
    for record in records:
        _need(isinstance(record, dict), "KiCad package 文件记录无效")
        relative, expected = record.get("path", record.get("file")), record.get("sha256")
        relative = _relative(relative).as_posix()
        _need(relative.casefold() not in seen, "KiCad package 文件路径重复")
        seen.add(relative.casefold())
        _need(isinstance(expected, str) and len(expected) == 64 and
              all(char in "0123456789abcdef" for char in expected), "KiCad package SHA256 无效")
        path = _bound_file(root, relative)
        total += path.stat().st_size
        _need(total <= MAX_BYTES, "KiCad package 文件总量超过 1 GiB")
        _need(digest(path) == expected, f"KiCad package SHA256 不符：{relative}")
        result.append((relative, expected, path))
    return result


def _candidate(manifest_path):
    path = external(Path(manifest_path).expanduser().resolve(strict=True))
    content = path.read_bytes()
    manifest_hash = hashlib.sha256(content).hexdigest()
    report = json.loads(content.decode("utf-8-sig"))
    _need(isinstance(report, dict) and report.get("schema_version") == 1 and report.get("backend") == "kicad" and
          report.get("kind") in CANDIDATES, "需要已生成的 KiCad candidate manifest")
    _need(report.get("status") in EXPORTABLE, "失败或检查未通过的 candidate 不能保存为工程包")
    _need(report.get("writes_original") is False and report.get("writes_editor") is False,
          "candidate manifest 缺少隔离写入边界")
    records = _records(path.parent, report.get("artifacts"))
    hashes = {relative: expected for relative, expected, _ in records}
    folder, role, hash_key = CANDIDATES[report["kind"]]
    value = report.get(role)
    _need(isinstance(value, str) and value, "candidate manifest 缺少目标工程文件")
    candidate = Path(value).expanduser().resolve(strict=True)
    try:
        relative = candidate.relative_to(path.parent / folder).as_posix()
    except ValueError as exc:
        raise ValueError("candidate 工程文件不在固定候选子目录中") from exc
    primary = f"{folder}/{relative}"
    _need(hashes.get(primary) == report.get(hash_key) and primary in hashes,
          "candidate 主文件 SHA256 与 artifact 清单不符")
    project_files = _project_files(path.parent / folder)
    _need(bool(project_files), "candidate 缺少 KiCad 工程文件")
    for item in project_files:
        relative_path = item.relative_to(path.parent).as_posix()
        _need(relative_path in hashes, f"candidate 存在未归档的工程文件：{relative_path}")
    projects = [item for item in project_files if item.suffix.casefold() == ".kicad_pro" and
                item.parent == candidate.parent and item.stem == candidate.stem]
    _need(len(projects) == 1,
          "candidate 需要唯一同名 .kicad_pro 工程")
    return path, manifest_hash, report, records, folder, relative, projects[0].relative_to(path.parent / folder).as_posix()


def export_candidate(manifest_path, destination, *, license_files=()):
    """Create a fresh directory; never replace an existing project or editor document."""
    path, original_hash, report, records, folder, primary, project_name = _candidate(manifest_path)
    target = external(Path(destination).expanduser().resolve())
    _need(not target.exists(), "KiCad 工程包目标目录已存在；请选择新目录")
    _need(target not in path.parents and path.parent not in target.parents,
          "KiCad 工程包不能嵌套在 candidate 目录或其祖先中")
    licenses = [Path(value).expanduser().resolve(strict=True) for value in license_files]
    _need(all(item.is_file() for item in licenses), "license-file 必须是文件")
    target.mkdir(parents=True, exist_ok=False)
    copied, license_entries = [], []

    def copy_file(source, relative, expected):
        destination_file = target.joinpath(*_relative(relative).parts)
        payload = source.read_bytes()
        _need(hashlib.sha256(payload).hexdigest() == expected, f"归档期间源文件 SHA256 已变化：{relative}")
        destination_file.parent.mkdir(parents=True, exist_ok=True)
        with destination_file.open("xb") as stream:
            stream.write(payload)
        copied.append({"path": relative, "sha256": expected})

    try:
        copy_file(path, "evidence/candidate-manifest.json", original_hash)
        project_files = {item.relative_to(path.parent / folder).as_posix()
                         for item in _released_project_files(path.parent / folder)}
        for relative, expected, source in records:
            copy_file(source, f"evidence/candidate/{relative}", expected)
            prefix = folder + "/"
            if relative.startswith(prefix) and relative[len(prefix):] in project_files:
                copy_file(source, "project/" + relative[len(prefix):], expected)
        for index, source in enumerate(licenses, 1):
            relative = f"licenses/{index:03d}-{source.name}"
            copy_file(source, relative, digest(source))
            license_entries.append({"path": relative, "source_name": source.name})
        # Detect changes while copying, including files added to the candidate project.
        _, final_hash, _, final_records, _, _, _ = _candidate(path)
        _need(final_hash == original_hash and [(item[0], item[1]) for item in records] ==
              [(item[0], item[1]) for item in final_records], "candidate 在工程包归档期间变化")
        manifest = {
            "schema_version": 1, "kind": "kicad-candidate-release", "backend": "kicad", "created_at": now(),
            "project": "project/" + project_name, "primary_document": "project/" + primary,
            "candidate_kind": report["kind"], "candidate_status": report["status"],
            "candidate_manifest_sha256": original_hash, "plan_sha256": report.get("plan_sha256"),
            "files": copied, "licenses": license_entries,
            "writes_original": False, "writes_editor": False,
            "engineering_validation": "candidate-checks-only-review-still-required",
            "limitations": [
                "另存到新目录；不修改源工程或当前编辑器，不表示设计已通过审核或获准投板。",
                "保留 candidate 原有 ERC/DRC/未连接项及其差分；status 和证据随包交付。",
                "project 与 files 使用相对路径，可整体移动；evidence 内原始绝对路径仅用于历史来源。",
                "本机工程偏好和路由中间板仅保留在 evidence，打开 project 中的主工程。",
                "只携带 candidate 已归档的工程/本地库；全局库、绝对库路径、3D 模型和外部资源可能仍需另行提供。",
                "许可文件由调用者明确传入，不推断第三方许可证或重新授权。",
            ],
        }
        manifest_path = write_new(target / "manifest.json", manifest)
        review = review_release(manifest_path)
        return {**review, "writes_original": False, "writes_editor": False}
    except Exception as exc:
        write_new(target / "incomplete.json", {"kind": "kicad-release-incomplete", "created_at": now(),
                                               "failure": f"{type(exc).__name__}: {exc}", "copied_files": copied})
        raise


def review_release(manifest_path):
    """Validate from relative paths only, after the directory has been moved."""
    path = external(Path(manifest_path).expanduser().resolve(strict=True))
    report = read_json(path)
    _need(isinstance(report, dict) and report.get("schema_version") == 1 and
          report.get("kind") == "kicad-candidate-release" and report.get("backend") == "kicad",
          "KiCad release manifest 格式无效")
    _need(not (path.parent / "incomplete.json").exists(), "KiCad release 导出未完成，须使用新的目标目录重建")
    records = _records(path.parent, report.get("files"))
    hashes = {relative: expected for relative, expected, _ in records}
    for role in ("project", "primary_document"):
        relative = _relative(report.get(role)).as_posix()
        _need(relative.startswith("project/") and relative in hashes, "KiCad release 主文件未被清单绑定")
    project, primary = PurePosixPath(report["project"]), PurePosixPath(report["primary_document"])
    _need(project.suffix == ".kicad_pro" and primary.suffix in {".kicad_sch", ".kicad_pcb"} and
          project.parent == primary.parent and project.stem == primary.stem,
          "KiCad release 主工程与文档不匹配")
    candidate = read_json(path.parent / "evidence" / "candidate-manifest.json")
    _need(hashes.get("evidence/candidate-manifest.json") == report.get("candidate_manifest_sha256") and
          candidate.get("status") == report.get("candidate_status") and
          candidate.get("kind") == report.get("candidate_kind") and
          candidate.get("plan_sha256") == report.get("plan_sha256"), "KiCad release 来源状态/摘要不匹配")
    _need(report.get("candidate_status") in EXPORTABLE and report.get("candidate_kind") in CANDIDATES,
          "KiCad release candidate 状态无效")
    folder, _, hash_key = CANDIDATES[report["candidate_kind"]]
    archived = _records(path.parent / "evidence" / "candidate", candidate.get("artifacts"))
    project_files = {item.relative_to(path.parent / "evidence" / "candidate" / folder).as_posix()
                     for item in _released_project_files(path.parent / "evidence" / "candidate" / folder)}
    for relative, expected, _ in archived:
        _need(hashes.get("evidence/candidate/" + relative) == expected, "KiCad release 证据未被完整绑定")
        if relative.startswith(folder + "/") and relative[len(folder) + 1:] in project_files:
            _need(hashes.get("project/" + relative[len(folder) + 1:]) == expected,
                  "KiCad release 工程文件与 candidate 不一致")
    _need(hashes[report["primary_document"]] == candidate.get(hash_key), "KiCad release 主文件与 candidate 不一致")
    for item in _released_project_files(path.parent / "project"):
        _need(item.relative_to(path.parent).as_posix() in hashes, "KiCad release 存在未绑定的工程/库文件")
    for license_entry in report.get("licenses", []):
        _need(license_entry.get("path") in hashes and license_entry["path"].startswith("licenses/"),
              "KiCad release 许可文件未绑定")
    return {"valid": True, "kind": report["kind"], "manifest_path": str(path), "manifest_sha256": digest(path),
            "project_path": str(path.parent / report["project"]),
            "primary_document": str(path.parent / report["primary_document"]),
            "candidate_kind": report["candidate_kind"], "candidate_status": report["candidate_status"],
            "files_verified": len(records), "licenses_included": len(report.get("licenses", [])),
            "engineering_validation": report.get("engineering_validation"), "limitations": report.get("limitations", [])}
