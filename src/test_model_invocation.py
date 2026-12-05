from __future__ import annotations

from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from easyeda_assist.agent_registry import init_registry, load_registry, set_primary_agent, upsert_agent
from easyeda_assist.collaboration import claim_primary_lease, validate_record
from easyeda_assist.collaboration_cli import main as collaboration_main
from easyeda_assist.context_pack import build_context_pack, save_context_pack
from easyeda_assist.model_invocation import api_route_preview, invoke_registered_api_once
from easyeda_assist.project import new_project
from easyeda_assist.storage import digest, read_json
from easyeda_assist.tasks import create_task


def _api_agent(endpoint, *, agent_id="api-selection", role_id="component_selection_analyst"):
    role_tools = {
        "component_selection_analyst": ["query.read", "datasheet.read", "recommendation.propose"],
        "project_orchestrator": ["project.read", "task.read"],
    }
    return {
        "id": agent_id, "name": "Test API selector", "role_id": role_id,
        "kind": "model_api", "connection": {"transport": "api",
                                                 "adapter_id": "openai_chat_completions",
                                                 "target": endpoint},
        "model": {"provider": "test-provider", "model_id": "test-model"},
        "capabilities": ["reasoning"], "tool_allowlist": role_tools[role_id],
        "enabled": True, "priority": 20, "context_budget_tokens": 16000,
    }


class _ProviderHandler(BaseHTTPRequestHandler):
    call_count = 0
    last_headers = None
    last_body = None
    evidence_id = None
    evidence_sha256 = None
    invalid_evidence = False
    return_http_error = False

    def do_POST(self):
        type(self).call_count += 1
        type(self).last_headers = dict(self.headers)
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        type(self).last_body = json.loads(raw.decode("utf-8"))
        if type(self).return_http_error:
            body = b"provider error body must not be persisted"
            self.send_response(500)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        evidence_id = "invented" if type(self).invalid_evidence else type(self).evidence_id
        evidence_hash = "0" * 64 if type(self).invalid_evidence else type(self).evidence_sha256
        content = json.dumps({
            "status": "completed", "summary": "mock provider result",
            "evidence_refs": [{"id": evidence_id, "sha256": evidence_hash}],
            "assumptions": [], "risks": [], "validation_steps": ["review the candidate"], "unknowns": [],
        })
        body = json.dumps({"choices": [{"message": {"content": content}}],
                           "usage": {"prompt_tokens": 321, "completion_tokens": 55,
                                     "prompt_tokens_details": {"cached_tokens": 12}}}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return


class ModelInvocationTests(unittest.TestCase):
    def setUp(self):
        _ProviderHandler.call_count = 0
        _ProviderHandler.last_headers = None
        _ProviderHandler.last_body = None
        _ProviderHandler.invalid_evidence = False
        _ProviderHandler.return_http_error = False
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _ProviderHandler)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}/v1"

    def tearDown(self):
        self.server.shutdown()
        self.thread.join(timeout=2)
        self.server.server_close()

    def _project_task_pack_lease(self, folder):
        runtime = Path(folder) / "runtime"
        env_patch = patch.dict(os.environ, {
            "EASYEDA_ASSIST_DATA_DIR": str(runtime),
            "EASYEDA_ASSIST_API_KEY_TEST_PROVIDER": "secret-test-key-never-persist",
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)
        project_path = new_project("API mock fixture", "compare candidates through one API expert")
        checkout = Path(folder) / "design-checkout"
        subprocess.run(["git", "init", "--quiet", str(checkout)], check=True, capture_output=True)
        init_project_registry_path = checkout / ".design-assist" / "expert-agents.json"
        from easyeda_assist.collaboration import init_project_agent_binding
        init_project_agent_binding(project_path, checkout)
        registry = load_registry(init_project_registry_path)
        registry = upsert_agent(init_project_registry_path, _api_agent(self.endpoint),
                                expected_revision=registry["revision"])
        main_agent = {
            "id": "codex-main", "name": "Codex main", "role_id": "project_orchestrator",
            "kind": "client_agent", "connection": {"transport": "manual", "adapter_id": "codex"},
            "capabilities": ["reasoning"], "tool_allowlist": ["project.read", "task.read"],
            "enabled": True, "priority": 10, "context_budget_tokens": 32000,
        }
        registry = upsert_agent(init_project_registry_path, main_agent, expected_revision=registry["revision"])
        registry = set_primary_agent(init_project_registry_path, "codex-main", expected_revision=registry["revision"])
        task_path = create_task("selection", "compare two candidates", [])
        task = read_json(task_path)
        pack = build_context_pack(task_path, project_path=project_path, checkout_root=checkout)
        pack_path = save_context_pack(pack)
        first = next(segment for segment in pack["segments"] if segment["text"] is not None)
        _ProviderHandler.evidence_id = first["id"]
        _ProviderHandler.evidence_sha256 = first["content_sha256"]
        lease = claim_primary_lease(project_path, checkout, "codex-main", ttl_seconds=120,
                                    task_path=task_path, context_pack_path=pack_path,
                                    client_session_id="codex-session-test")
        return project_path, checkout, task_path, pack_path, pack, lease

    def test_route_preview_selects_candidate_without_calling_provider(self):
        with tempfile.TemporaryDirectory() as folder:
            project_path, checkout, task_path, pack_path, pack, lease = self._project_task_pack_lease(folder)
            preview = api_route_preview(project_path, checkout, task_path, pack_path)
            self.assertEqual(preview["route_status"], "resolved")
            self.assertEqual(preview["candidates"][0]["agent_id"], "api-selection")
            self.assertTrue(preview["candidates"][0]["api_adapter_supported"])
            self.assertTrue(preview["candidates"][0]["credential_present"])
            self.assertFalse(preview["automatic_routing"])
            self.assertEqual(_ProviderHandler.call_count, 0)
            self.assertNotIn("secret-test-key-never-persist", json.dumps(preview))

    def test_one_explicit_api_request_records_real_usage_and_validated_task_result(self):
        with tempfile.TemporaryDirectory() as folder:
            project_path, checkout, task_path, pack_path, pack, lease = self._project_task_pack_lease(folder)
            with self.assertRaisesRegex(ValueError, "allow_remote_content"):
                invoke_registered_api_once(project_path, checkout, task_path, pack_path,
                                           agent_id="api-selection", primary_agent_id="codex-main",
                                           lease_id=lease["lease_id"])
            result = invoke_registered_api_once(project_path, checkout, task_path, pack_path,
                                                agent_id="api-selection", primary_agent_id="codex-main",
                                                lease_id=lease["lease_id"], allow_remote_content=True,
                                                benchmark_case_id="selection-mock-01")
            self.assertEqual(result["request_count"], 1)
            self.assertEqual(result["retry_count"], 0)
            self.assertEqual(result["fallback_count"], 0)
            self.assertFalse(result["subagents_enabled"])
            self.assertEqual(_ProviderHandler.call_count, 1)
            self.assertEqual(_ProviderHandler.last_headers["Authorization"], "Bearer secret-test-key-never-persist")
            sent = _ProviderHandler.last_body["messages"][1]["content"]
            self.assertIn(pack["content_sha256"], sent)
            run_path = Path(result["model_run_path"])
            task_result_path = Path(result["task_result_path"])
            run = read_json(run_path)
            task_result = read_json(task_result_path)
            validate_record(run)
            validate_record(task_result)
            self.assertEqual(run["usage"]["input_tokens"], 321)
            self.assertEqual(run["usage"]["output_tokens"], 55)
            self.assertEqual(run["response_validation"], "accepted")
            self.assertEqual(task_result["author"], {"kind": "model_api", "id": "api-selection"})
            combined_records = run_path.read_text(encoding="utf-8") + task_result_path.read_text(encoding="utf-8")
            self.assertNotIn("secret-test-key-never-persist", combined_records)

    def test_rejects_agent_not_in_route_without_call_and_never_retries_bad_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            project_path, checkout, task_path, pack_path, pack, lease = self._project_task_pack_lease(folder)
            with self.assertRaisesRegex(ValueError, "不属于当前 work_type"):
                invoke_registered_api_once(project_path, checkout, task_path, pack_path,
                                           agent_id="some-other-agent", primary_agent_id="codex-main",
                                           lease_id=lease["lease_id"], allow_remote_content=True)
            self.assertEqual(_ProviderHandler.call_count, 0)
            _ProviderHandler.invalid_evidence = True
            with self.assertRaisesRegex(ValueError, "未通过 schema/证据校验"):
                invoke_registered_api_once(project_path, checkout, task_path, pack_path,
                                           agent_id="api-selection", primary_agent_id="codex-main",
                                           lease_id=lease["lease_id"], allow_remote_content=True)
            self.assertEqual(_ProviderHandler.call_count, 1)
            runs = list((Path(folder) / "runtime" / "model-runs").rglob("*.json"))
            self.assertEqual(len(runs), 1)
            run = read_json(runs[0])
            self.assertEqual(run["status"], "partial")
            self.assertEqual(run["response_validation"], "rejected")
            self.assertEqual(run["failure_class"], "ValueError")
            self.assertFalse(list((Path(folder) / "runtime" / "task-results").rglob("*.json")))

    def test_http_failure_is_logged_once_without_body_or_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            project_path, checkout, task_path, pack_path, pack, lease = self._project_task_pack_lease(folder)
            _ProviderHandler.return_http_error = True
            with self.assertRaisesRegex(ValueError, "未重试、未 fallback"):
                invoke_registered_api_once(project_path, checkout, task_path, pack_path,
                                           agent_id="api-selection", primary_agent_id="codex-main",
                                           lease_id=lease["lease_id"], allow_remote_content=True)
            self.assertEqual(_ProviderHandler.call_count, 1)
            runs = list((Path(folder) / "runtime" / "model-runs").rglob("*.json"))
            self.assertEqual(len(runs), 1)
            run = read_json(runs[0])
            self.assertEqual(run["status"], "failed")
            self.assertEqual(run["failure_class"], "ValueError")
            self.assertNotIn("provider error body", json.dumps(run))


if __name__ == "__main__":
    unittest.main()
