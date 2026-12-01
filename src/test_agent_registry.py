from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
import io
from unittest.mock import patch

from easyeda_assist.agent_registry import (DEFAULT_ROUTES, ROLE_TEMPLATES, default_registry,
                                           init_registry, load_registry, remove_agent, report,
                                           set_primary_agent, upsert_agent, upsert_route,
                                           validate_registry)
from easyeda_assist.agent_registry import main


def agent(agent_id="codex-main", role_id="project_orchestrator", *, transport="manual",
          adapter_id="codex", target="codex-workspace", enabled=True, priority=100):
    return {
        "id": agent_id,
        "name": "Codex workspace",
        "role_id": role_id,
        "kind": "client_agent",
        "connection": {"transport": transport, "adapter_id": adapter_id, "target": target},
        "capabilities": ["project_coordination", "reasoning"],
        "tool_allowlist": ["project.read", "task.read"],
        "enabled": enabled,
        "priority": priority,
        "context_budget_tokens": 64000,
    }


class AgentRegistryTests(unittest.TestCase):
    def test_template_contains_editable_roles_and_routes_but_no_registered_agents(self):
        registry = default_registry()
        validate_registry(registry)
        self.assertIn("project_orchestrator", ROLE_TEMPLATES)
        self.assertEqual(registry["agents"], [])
        self.assertEqual(registry["routes"], DEFAULT_ROUTES)
        self.assertIsNone(registry["primary_agent_id"])

    def test_init_never_overwrites_and_default_path_is_external(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"EASYEDA_ASSIST_DATA_DIR": folder}):
            path = init_registry()
            self.assertEqual(path, Path(folder) / "expert-agent-registry.json")
            initial_bytes = path.read_bytes()
            with self.assertRaises(FileExistsError):
                init_registry()
            self.assertEqual(path.read_bytes(), initial_bytes)

    def test_register_update_routes_and_primary_are_revisioned(self):
        with tempfile.TemporaryDirectory() as folder:
            path = init_registry(Path(folder) / "registry.json")
            registry = upsert_agent(path, agent(), expected_revision=0)
            self.assertEqual(registry["revision"], 1)
            self.assertEqual(registry["history"][-1]["action"], "register_agent")
            registry = set_primary_agent(path, "codex-main", expected_revision=1)
            self.assertEqual(registry["primary_agent_id"], "codex-main")
            self.assertEqual(registry["revision"], 2)
            changed = agent()
            changed["name"] = "Updated Codex workspace"
            registry = upsert_agent(path, changed, expected_revision=2)
            self.assertEqual(registry["agents"][0]["name"], "Updated Codex workspace")
            self.assertEqual(registry["history"][-1]["action"], "update_agent")
            registry = upsert_route(path, {"work_type": "datasheet_research", "role_id": "evidence_analyst"},
                                    expected_revision=3)
            self.assertEqual(registry["history"][-1]["action"], "update_route")
            self.assertEqual(registry["revision"], 4)
            validate_registry(registry)

    def test_remove_rejects_primary_then_keeps_revision_history(self):
        with tempfile.TemporaryDirectory() as folder:
            path = init_registry(Path(folder) / "registry.json")
            upsert_agent(path, agent(), expected_revision=0)
            set_primary_agent(path, "codex-main", expected_revision=1)
            with self.assertRaisesRegex(ValueError, "指定新的 primary"):
                remove_agent(path, "codex-main", expected_revision=2)
            registry = load_registry(path)
            self.assertEqual(registry["revision"], 2)
            registry = upsert_agent(path, agent(agent_id="codex-backup"), expected_revision=2)
            registry = set_primary_agent(path, "codex-backup", expected_revision=3)
            registry = remove_agent(path, "codex-main", expected_revision=4)
            self.assertEqual(registry["revision"], 5)
            self.assertEqual(registry["history"][-1]["action"], "remove_agent")

    def test_stale_revision_is_rejected_without_overwriting_concurrent_update(self):
        with tempfile.TemporaryDirectory() as folder:
            path = init_registry(Path(folder) / "registry.json")
            upsert_agent(path, agent(), expected_revision=0)
            with self.assertRaisesRegex(ValueError, "revision 已变化"):
                upsert_agent(path, agent(agent_id="stale"), expected_revision=0)
            self.assertEqual([x["id"] for x in load_registry(path)["agents"]], ["codex-main"])

    def test_rejects_unknown_roles_secrets_commands_and_untrusted_endpoints(self):
        registry = default_registry()
        invalid = [
            {**agent(role_id="missing_role")},
            {**agent(), "api_key": "do-not-store"},
            {**agent(), "connection": {"transport": "mcp_stdio", "adapter_id": "mcp", "command": "cmd.exe"}},
            {**agent(), "tool_allowlist": ["cad.execute_gated"]},
            {**agent(transport="api", adapter_id="openai", target="https://example.test/?key=secret")},
            {**agent(transport="api", adapter_id="openai", target="http://example.test")},
        ]
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    from easyeda_assist.agent_registry import validate_agent
                    validate_agent(value, registry["role_templates"])

    def test_report_surfaces_unbound_routes_without_claiming_dispatch(self):
        data = report(default_registry())
        self.assertEqual(len(data["unresolved_routes"]), len(DEFAULT_ROUTES))
        self.assertEqual(data["registered_agents"], 0)
        self.assertTrue(any("do not launch" in item for item in data["limitations"]))

    def test_cli_init_register_show_validate_and_revision_guard(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "registry.json"
            definition = Path(folder) / "agent.json"
            definition.write_text(json.dumps(agent()), encoding="utf-8")
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["init", "--path", str(path)]), 0)
                self.assertEqual(main(["register", str(path), str(definition), "--expected-revision", "0"]), 0)
                self.assertEqual(main(["show", str(path)]), 0)
                self.assertEqual(main(["validate", str(path)]), 0)
            definition.write_text(json.dumps(agent()), encoding="utf-8")
            with redirect_stdout(output):
                self.assertEqual(main(["register", str(path), str(definition), "--expected-revision", "0"]), 2)
            self.assertEqual(load_registry(path)["revision"], 1)


if __name__ == "__main__":
    unittest.main()
