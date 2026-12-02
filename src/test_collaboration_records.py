from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from easyeda_assist.agent_registry import init_registry, load_registry, set_primary_agent, upsert_agent
from easyeda_assist.collaboration import (
    create_layer_state, create_model_run, create_task_packet, create_task_result,
    init_project_agent_binding, inspect_project_agent_binding, save_record,
    claim_primary_lease, handoff_primary_lease, heartbeat_primary_lease, primary_lease_status,
    release_primary_lease, seal_record, usage_report, validate_model_run, validate_record,
)
from easyeda_assist.context_pack import build_context_pack, save_context_pack, validate_context_pack
from easyeda_assist.collaboration_cli import main as collaboration_main
from easyeda_assist.mcp_readonly import call_tool
from easyeda_assist.project import new_project
from easyeda_assist.storage import digest, read_json
from easyeda_assist.tasks import create_task


def _agent():
    return {
        "id": "codex-main", "name": "Codex 主控", "role_id": "project_orchestrator",
        "kind": "client_agent", "connection": {"transport": "manual", "adapter_id": "codex"},
        "capabilities": ["reasoning"], "tool_allowlist": ["project.read", "task.read"],
        "enabled": True, "priority": 10, "context_budget_tokens": 32000,
    }


class CollaborationRecordTests(unittest.TestCase):
    def test_project_registry_binding_is_explicit_versioned_and_never_dispatches(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            project_path = new_project("binding fixture", "verify project binding")
            checkout = Path(folder) / "design-checkout"
            subprocess.run(["git", "init", "--quiet", str(checkout)], check=True, capture_output=True)
            binding_path = init_project_agent_binding(project_path, checkout)
            self.assertEqual(binding_path.relative_to(checkout).as_posix(), ".design-assist/project-binding.json")
            binding = read_json(binding_path)
            validate_record(binding)
            self.assertEqual(binding["project_id"], read_json(project_path)["id"])
            self.assertEqual(binding["registry_path"], ".design-assist/expert-agents.json")
            self.assertFalse(Path(binding["registry_path"]).is_absolute())
            report = inspect_project_agent_binding(project_path, checkout)
            self.assertEqual(report["project_id"], binding["project_id"])
            self.assertFalse(report["dispatch_enabled"])
            self.assertFalse(report["subagents_enabled"])
            with self.assertRaisesRegex(ValueError, "已存在"):
                init_project_agent_binding(project_path, checkout)

    def test_binding_rejects_checkout_escape_and_registry_project_mismatch(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            project_path = new_project("binding fixture", "verify binding failures")
            checkout = Path(folder) / "design-checkout"
            subprocess.run(["git", "init", "--quiet", str(checkout)], check=True, capture_output=True)
            with self.assertRaisesRegex(ValueError, "相对路径"):
                init_project_agent_binding(project_path, checkout, registry_path="../escape.json")
            wrong_path = checkout / ".design-assist" / "expert-agents.json"
            init_registry(wrong_path, project_id="another-project")
            with self.assertRaisesRegex(ValueError, "不匹配"):
                init_project_agent_binding(project_path, checkout)

    def test_packet_result_and_layer_state_are_hash_bound_and_manual_only(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            task_path = create_task("selection", "choose one part", [])
            pack = build_context_pack(task_path)
            packet = create_task_packet(read_json(task_path), task_sha256=digest(task_path), context_pack=pack)
            validate_record(packet)
            self.assertEqual(packet["execution_policy"], {
                "dispatch": "manual", "subagents_enabled": False, "cad_write": False})
            result = create_task_result(packet, summary="候选仍需用户确认", status="needs_input",
                                        unknowns=["缺少工作温度"])
            validate_record(result)
            self.assertEqual(result["packet_sha256"], packet["record_sha256"])
            with self.assertRaisesRegex(ValueError, "人工执行"):
                changed = dict(packet)
                changed["execution_policy"] = {"dispatch": "automatic", "subagents_enabled": True,
                                               "cad_write": False}
                from easyeda_assist.collaboration import seal_record
                validate_record(seal_record(changed))
            state = create_layer_state(project_id="project-a", task_id=read_json(task_path)["id"],
                                       layer="selection", work_type="component_selection", status="needs_review",
                                       checkpoint_id="selection_review", checkpoint_status="pending")
            validate_record(state)
            with self.assertRaisesRegex(ValueError, "passed"):
                create_layer_state(project_id="project-a", task_id=read_json(task_path)["id"],
                                   layer="selection", work_type="component_selection", status="complete",
                                   checkpoint_id="selection_review", checkpoint_status="pending")

    def test_model_run_records_reported_usage_and_keeps_unknown_distinct_from_zero(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            task_path = create_task("selection", "compare two parts", [])
            pack = build_context_pack(task_path)
            save_context_pack(pack)
            record = create_model_run(project_id=None, task_id=pack["task_id"],
                                      context_pack_sha256=pack["content_sha256"],
                                      executor_kind="client_agent", executor_id="codex-main",
                                      provider="codex", model_id="configured-model",
                                      usage_source="client_reported", input_tokens=1400, output_tokens=250,
                                      cached_input_tokens=300, tool_calls=2, latency_ms=8100,
                                      cost_usd="0.0025", benchmark_case_id="selection-case-1")
            validate_model_run(record)
            save_record(record)
            unknown = create_model_run(project_id=None, task_id=pack["task_id"],
                                       context_pack_sha256=pack["content_sha256"],
                                       executor_kind="manual", executor_id="manual-entry",
                                       provider="unknown", model_id="unknown", usage_source="unknown")
            save_record(unknown)
            report = usage_report(task_id=pack["task_id"])
            self.assertEqual(report["model_run_count"], 2)
            self.assertEqual(report["token_totals_observed"], {
                "input_tokens": 1400, "output_tokens": 250, "cached_input_tokens": 300})
            self.assertEqual(report["model_runs_without_usage"], 1)
            self.assertEqual(report["context_pack_count"], 1)
            self.assertGreater(report["repeated_context_segment_uses"], 0)
            self.assertFalse(report["parallel_subagent_dispatch_enabled"])
            with self.assertRaisesRegex(ValueError, "unknown usage_source"):
                create_model_run(project_id=None, task_id=pack["task_id"],
                                 context_pack_sha256=pack["content_sha256"],
                                 executor_kind="manual", executor_id="manual-entry",
                                 provider="unknown", model_id="unknown", usage_source="unknown",
                                 input_tokens=0)

    def test_project_bound_task_and_context_pack_reject_project_revision_drift(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            project_path = new_project("context fixture", "bind exact project bytes")
            project = read_json(project_path)
            task_path = create_task("selection", "choose part", [])
            task = read_json(task_path)
            pack = build_context_pack(task_path, project_path=project_path)
            validate_context_pack(pack)
            self.assertEqual(pack["project_sha256"], digest(project_path))
            project["open_questions"].append("revision changed")
            project_path.write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
            revised_pack = build_context_pack(task_path, project_path=project_path)
            self.assertNotEqual(revised_pack["content_sha256"], pack["content_sha256"])
            self.assertNotEqual(revised_pack["project_sha256"], pack["project_sha256"])

    def test_context_pack_deduplicates_exact_evidence_and_has_stable_content_hash(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            task_path = create_task("pcb", "place and route the clock", [])
            first = Path(folder) / "datasheet-extract-a.txt"
            second = Path(folder) / "datasheet-extract-b.txt"
            first.write_text("Crystal placement shall follow the target MCU guide.\n", encoding="utf-8")
            second.write_text(first.read_text(encoding="utf-8"), encoding="utf-8")
            segments = [("source-a", "datasheet", first), ("source-b", "datasheet", second)]
            pack_a = build_context_pack(task_path, evidence_files=segments)
            pack_b = build_context_pack(task_path, evidence_files=segments)
            validate_context_pack(pack_a)
            self.assertEqual(pack_a["content_sha256"], pack_b["content_sha256"])
            self.assertEqual(pack_a["pack_id"] != pack_b["pack_id"], True)
            aliases = [item for item in pack_a["segments"] if item["id"] == "source-b"]
            self.assertEqual(aliases[0]["text"], None)
            self.assertEqual(aliases[0]["duplicate_of"], "source-a")
            self.assertLess(pack_a["unique_content_utf8_bytes"],
                            sum(item["utf8_bytes"] for item in pack_a["segments"]))
            self.assertEqual(pack_a["role_id"], "pcb_layout_designer")
            text = "".join(item["text"] or "" for item in pack_a["segments"])
            self.assertIn("晶体", text)
            tampered = json.loads(json.dumps(pack_a))
            tampered["segments"][0]["text"] += "modified"
            with self.assertRaisesRegex(ValueError, "哈希"):
                validate_context_pack(tampered)

    def test_context_pack_snapshots_project_registry_route_without_dispatch(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            project_path = new_project("registry snapshot", "bind routes to exact project")
            checkout = Path(folder) / "design-checkout"
            subprocess.run(["git", "init", "--quiet", str(checkout)], check=True, capture_output=True)
            init_project_agent_binding(project_path, checkout)
            task_path = create_task("pcb", "layout the board", [])
            pack = build_context_pack(task_path, project_path=project_path, checkout_root=checkout)
            self.assertEqual(pack["registry_snapshot"]["work_type"], "pcb_layout")
            self.assertEqual(pack["registry_snapshot"]["role_id"], "pcb_layout_designer")
            self.assertEqual(pack["registry_snapshot"]["route_status"], "unresolved")
            self.assertFalse(pack["registry_snapshot"]["dispatch_enabled"])
            packet = create_task_packet(read_json(task_path), task_sha256=digest(task_path), context_pack=pack)
            self.assertEqual(packet["role_id"], "pcb_layout_designer")
            self.assertFalse(packet["execution_policy"]["subagents_enabled"])

    def test_context_pack_requires_the_frozen_role_to_match_task_packet(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            task_path = create_task("selection", "choose a part", [])
            pack = build_context_pack(task_path)
            task = read_json(task_path)
            with self.assertRaisesRegex(ValueError, "必须与.*一致"):
                create_task_packet(task, task_sha256=digest(task_path), context_pack=pack,
                                   role_id="verification_analyst")

    def test_offline_cli_creates_auditable_context_pack_and_usage_report(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            task_path = create_task("selection", "compare candidates", [])
            output = io.StringIO()
            with redirect_stdout(output):
                result_code = collaboration_main(["context-pack", "build", str(task_path)])
            self.assertEqual(result_code, 0)
            pack_path = Path(json.loads(output.getvalue())["context_pack_path"])
            pack = read_json(pack_path)
            output = io.StringIO()
            with redirect_stdout(output):
                result_code = collaboration_main([
                    "model-run", "record", str(pack_path), "--executor-kind", "client_agent",
                    "--executor-id", "codex-main", "--provider", "codex", "--model-id", "test-model",
                    "--usage-source", "client_reported", "--input-tokens", "1000", "--output-tokens", "50",
                ])
            self.assertEqual(result_code, 0)
            output = io.StringIO()
            with redirect_stdout(output):
                collaboration_main(["model-run", "report", "--task-id", pack["task_id"]])
            report = json.loads(output.getvalue())
            self.assertEqual(report["token_totals_observed"]["input_tokens"], 1000)
            self.assertFalse(report["parallel_subagent_dispatch_enabled"])

    def test_primary_lease_allows_only_configured_owner_and_rejects_concurrent_claim(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            project_path = new_project("lease fixture", "one primary agent")
            project_id = read_json(project_path)["id"]
            checkout = Path(folder) / "design-checkout"
            subprocess.run(["git", "init", "--quiet", str(checkout)], check=True, capture_output=True)
            init_project_agent_binding(project_path, checkout)
            registry_path = checkout / ".design-assist" / "expert-agents.json"
            registry = load_registry(registry_path)
            registry = upsert_agent(registry_path, _agent(), expected_revision=registry["revision"])
            registry = set_primary_agent(registry_path, "codex-main", expected_revision=registry["revision"])
            lease = claim_primary_lease(project_path, checkout, "codex-main", ttl_seconds=60,
                                        client_session_id="session-1")
            self.assertEqual(lease["owner_agent_id"], "codex-main")
            self.assertEqual(lease["epoch"], 1)
            status = primary_lease_status(project_path, checkout)
            self.assertEqual(status["status"], "active")
            self.assertFalse(status["subagents_enabled"])
            self.assertEqual(call_tool("primary_lease_status", {"project_id": project_id})["owner_agent_id"],
                             "codex-main")
            with self.assertRaisesRegex(ValueError, "primary_agent_id"):
                claim_primary_lease(project_path, checkout, "another-agent")
            with self.assertRaisesRegex(ValueError, "仍有效"):
                claim_primary_lease(project_path, checkout, "codex-main")
            renewed = heartbeat_primary_lease(project_path, checkout, "codex-main", lease["lease_id"])
            self.assertGreater(renewed["expires_at"], lease["expires_at"])
            released = release_primary_lease(project_path, checkout, "codex-main", lease["lease_id"])
            self.assertEqual(released["status"], "released")
            self.assertEqual(primary_lease_status(project_path, checkout)["status"], "released")

    def test_primary_lease_handoff_requires_new_registry_primary_and_expiry_never_replays(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            project_path = new_project("handoff fixture", "explicit owner handoff")
            checkout = Path(folder) / "design-checkout"
            subprocess.run(["git", "init", "--quiet", str(checkout)], check=True, capture_output=True)
            init_project_agent_binding(project_path, checkout)
            registry_path = checkout / ".design-assist" / "expert-agents.json"
            registry = load_registry(registry_path)
            registry = upsert_agent(registry_path, _agent(), expected_revision=registry["revision"])
            second = _agent()
            second.update(id="codex-next", name="Next Codex", priority=20)
            registry = upsert_agent(registry_path, second, expected_revision=registry["revision"])
            registry = set_primary_agent(registry_path, "codex-main", expected_revision=registry["revision"])
            lease = claim_primary_lease(project_path, checkout, "codex-main", ttl_seconds=60)
            with self.assertRaisesRegex(ValueError, "primary_agent_id"):
                handoff_primary_lease(project_path, checkout, "codex-main", lease["lease_id"], "codex-next")
            set_primary_agent(registry_path, "codex-next", expected_revision=registry["revision"])
            handed = handoff_primary_lease(project_path, checkout, "codex-main", lease["lease_id"], "codex-next")
            self.assertEqual(handed["status"], "handed_off")
            self.assertEqual(handed["handoff_to_agent_id"], "codex-next")
            new_lease = claim_primary_lease(project_path, checkout, "codex-next", ttl_seconds=60)
            self.assertEqual(new_lease["owner_agent_id"], "codex-next")
            self.assertEqual(new_lease["epoch"], 2)

    def test_primary_lease_claim_is_atomic_under_concurrent_callers(self):
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            project_path = new_project("lease race fixture", "only one claim wins")
            checkout = Path(folder) / "design-checkout"
            subprocess.run(["git", "init", "--quiet", str(checkout)], check=True, capture_output=True)
            init_project_agent_binding(project_path, checkout)
            registry_path = checkout / ".design-assist" / "expert-agents.json"
            registry = load_registry(registry_path)
            registry = upsert_agent(registry_path, _agent(), expected_revision=registry["revision"])
            set_primary_agent(registry_path, "codex-main", expected_revision=registry["revision"])

            def claim():
                try:
                    return claim_primary_lease(project_path, checkout, "codex-main", ttl_seconds=60)["lease_id"]
                except ValueError:
                    return None

            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(lambda _: claim(), range(2)))
            self.assertEqual(sum(value is not None for value in outcomes), 1)

    def test_primary_lease_expiry_requires_new_epoch_and_never_replays_cad(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            project_path = new_project("lease expiry fixture", "expired claims only establish new owner")
            checkout = Path(folder) / "design-checkout"
            subprocess.run(["git", "init", "--quiet", str(checkout)], check=True, capture_output=True)
            init_project_agent_binding(project_path, checkout)
            registry_path = checkout / ".design-assist" / "expert-agents.json"
            registry = load_registry(registry_path)
            registry = upsert_agent(registry_path, _agent(), expected_revision=registry["revision"])
            set_primary_agent(registry_path, "codex-main", expected_revision=registry["revision"])
            lease = claim_primary_lease(project_path, checkout, "codex-main", ttl_seconds=60)
            lease_path = Path(folder) / "runtime" / "primary-leases" / lease["project_id"] / "primary.json"
            expired = dict(lease)
            current_time = datetime.now(timezone.utc)
            expired["acquired_at"] = (current_time - timedelta(seconds=120)).isoformat()
            expired["heartbeat_at"] = (current_time - timedelta(seconds=61)).isoformat()
            expired["expires_at"] = (current_time - timedelta(seconds=1)).isoformat()
            expired = seal_record(expired)
            lease_path.write_text(json.dumps(expired, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(primary_lease_status(project_path, checkout)["status"], "expired")
            with self.assertRaisesRegex(ValueError, "已过期"):
                release_primary_lease(project_path, checkout, "codex-main", lease["lease_id"])
            replacement = claim_primary_lease(project_path, checkout, "codex-main", ttl_seconds=60)
            self.assertEqual(replacement["epoch"], lease["epoch"] + 1)
            self.assertNotEqual(replacement["lease_id"], lease["lease_id"])


if __name__ == "__main__":
    unittest.main()
