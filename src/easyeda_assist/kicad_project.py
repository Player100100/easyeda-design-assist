"""Traceable KiCad snapshot bindings for project-level design records."""
from __future__ import annotations

import json
from pathlib import Path

from .kicad_capture import make_snapshot_source
from .project import revise_project, validate_project
from .storage import external, initialize, new_id, now, read_json, write_new


def bind_snapshot(project_path, snapshot_path) -> Path:
    """Create an immutable project revision that references one verified KiCad snapshot."""
    project_file = external(Path(project_path).expanduser().resolve(strict=True))
    snapshot_file = external(Path(snapshot_path).expanduser().resolve(strict=True))
    project = read_json(project_file)
    validate_project(project)
    source = make_snapshot_source(snapshot_file)
    existing = [item for item in project["sources"]
                if item.get("kind") == "kicad_snapshot" and
                item.get("snapshot_sha256") == source["snapshot_sha256"]]
    if existing:
        raise ValueError(f"KiCad snapshot 已绑定到 project source {existing[0]['id']}")
    record = {
        "id": new_id("kicad-source"),
        "kind": "kicad_snapshot",
        "backend": "kicad",
        "reference": source["reference"],
        "locator": source["locator"],
        "description": source["description"],
        "review_status": "candidate",
        "capture_state": source["capture_state"],
        "snapshot_sha256": source["snapshot_sha256"],
        "artifact_hashes": source["artifact_hashes"],
    }
    edited = dict(project)
    edited["sources"] = [*project["sources"], record]
    edited["updated_at"] = now()
    validate_project(edited)
    draft_dir = external(initialize() / "kicad-project-bindings" / record["id"])
    draft_dir.mkdir(parents=True, exist_ok=False)
    edited_path = write_new(draft_dir / "edited-project.json", edited)
    reason = f"绑定已核验的 KiCad {source['capture_state']} snapshot {source['snapshot_sha256']}；来源状态仍为 candidate"
    revision_path = revise_project(project_file, edited_path, reason)
    return revision_path


def review_bound_sources(project: dict) -> list[dict]:
    """Return source-by-source hash status without hiding stale/missing evidence."""
    reports = []
    for source in project.get("sources", []):
        if source.get("kind") != "kicad_snapshot":
            continue
        item = {"source_id": source.get("id"), "kind": "kicad_snapshot",
                "capture_state": source.get("capture_state"), "expected_snapshot_sha256": source.get("snapshot_sha256"),
                "status": "needs_review"}
        try:
            current = make_snapshot_source(source["reference"])
            matches = (current["snapshot_sha256"] == source.get("snapshot_sha256") and
                       current["capture_state"] == source.get("capture_state") and
                       current["artifact_hashes"] == source.get("artifact_hashes"))
            item["observed_snapshot_sha256"] = current["snapshot_sha256"]
            item["artifacts_match"] = current["artifact_hashes"] == source.get("artifact_hashes")
            item["status"] = "candidate_matches" if matches else "needs_review"
            if not matches:
                item["reason"] = "当前 snapshot/capture state/artifact hashes 与项目绑定记录不同"
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            item["reason"] = f"{type(exc).__name__}: {exc}"
        reports.append(item)
    return reports
