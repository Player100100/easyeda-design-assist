from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
import io
from unittest.mock import patch

from easyeda_assist.agent_registry import (DEFAULT_REGISTRY_PATH, DEFAULT_ROUTES, ROLE_TEMPLATES, default_registry,
                                           init_project_registry, init_registry, load_registry, remove_agent, report,
                                           set_primary_agent, upsert_agent, upsert_route,
                                           resolve_route, validate_registry)
from easyeda_assist.agent_registry import main
from easyeda_assist.guidance import guide


def agent(agent_id="codex-main", role_id="project_orchestrator", *, transport="manual",
          adapter_id="codex", target="codex-workspace", enabled=True, priority=100,
          capabilities=None, tool_allowlist=None):
    return {
        "id": agent_id,
        "name": "Codex workspace",
        "role_id": role_id,
        "kind": "client_agent",
        "connection": {"transport": transport, "adapter_id": adapter_id, "target": target},
        "capabilities": capabilities or ["project_coordination", "reasoning"],
        "tool_allowlist": tool_allowlist or ["project.read", "task.read"],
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
        self.assertIn("pcb_layout_designer", ROLE_TEMPLATES)
        self.assertIn("pcb_routing_designer", ROLE_TEMPLATES)
        self.assertNotIn("pcb_designer", ROLE_TEMPLATES)

    def test_init_never_overwrites_and_default_path_is_versionable(self):
        with tempfile.TemporaryDirectory() as folder:
            path = init_registry(Path(folder) / "expert-agents.json")
            self.assertEqual(path.name, "expert-agents.json")
            initial_bytes = path.read_bytes()
            with self.assertRaises(FileExistsError):
                init_registry(Path(folder) / "expert-agents.json")
            self.assertEqual(path.read_bytes(), initial_bytes)
        self.assertEqual(DEFAULT_REGISTRY_PATH.name, "expert-agents.json")

    def test_project_initialization_binds_registry_to_validated_project(self):
        from test_project import design

        with tempfile.TemporaryDirectory() as folder:
            project_dir = Path(folder) / "project"
            project_dir.mkdir()
            project_path = project_dir / "project.json"
            project_path.write_text(json.dumps(design()), encoding="utf-8")
            registry_path = init_project_registry(project_path)
            registry = load_registry(registry_path)
            self.assertEqual(registry_path.parent, project_dir)
            self.assertEqual(registry["project_id"], "p1")
            self.assertEqual(registry["agents"], [])
            versioned_path = Path(folder) / "tracked" / "expert-agents.json"
            self.assertEqual(init_project_registry(project_path, versioned_path), versioned_path.resolve())

    def test_registry_lock_is_kept_out_of_source_checkout(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime-data")}):
            path = init_registry(Path(folder) / "registry.json")
            upsert_agent(path, agent(), expected_revision=0)
            self.assertFalse(path.with_name(path.name + ".lock").exists())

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
        self.assertEqual(len(data["route_resolutions"]), len(DEFAULT_ROUTES))
        self.assertEqual(data["registered_agents"], 0)
        self.assertTrue(any("do not launch" in item for item in data["limitations"]))

    def test_route_resolution_maps_work_to_enabled_agent_candidates(self):
        with tempfile.TemporaryDirectory() as folder:
            path = init_registry(Path(folder) / "registry.json")
            selector = agent(
                agent_id="selector-api", role_id="component_selection_analyst",
                adapter_id="openai", transport="api", target="https://api.example.test/v1",
                capabilities=["datasheet_search", "component_selection"],
                tool_allowlist=["query.read", "datasheet.read", "recommendation.propose"],
                priority=900)
            upsert_agent(path, selector, expected_revision=0)
            resolution = resolve_route(load_registry(path), "component_selection")
            self.assertEqual(resolution["status"], "resolved")
            self.assertEqual(resolution["role_id"], "component_selection_analyst")
            self.assertEqual(resolution["candidate_agents"][0]["id"], "selector-api")
            self.assertEqual(report(load_registry(path))["route_resolutions"][3]["status"], "resolved")

    def test_pcb_routes_resolve_separate_roles_and_inherited_knowledge(self):
        registry = default_registry()
        layout = resolve_route(registry, "pcb_layout")
        routing = resolve_route(registry, "pcb_routing")
        self.assertEqual(layout["role_id"], "pcb_layout_designer")
        self.assertEqual(layout["knowledge_files"], ["docs/playbooks/pcb-layout.md"])
        self.assertEqual(routing["role_id"], "pcb_routing_designer")
        self.assertEqual(routing["knowledge_files"], ["docs/playbooks/pcb-routing.md"])
        self.assertEqual(resolve_route(registry, "pcb_design")["role_id"], "pcb_layout_designer")

    def test_role_guides_load_only_the_assigned_pcb_specialist_knowledge(self):
        layout = guide("pcb", role_id="pcb_layout_designer")
        routing = guide("pcb", role_id="pcb_routing_designer")
        self.assertIn("PCB 布局专家知识", layout)
        self.assertIn("布线可达性", layout)
        self.assertIn("晶体/陶瓷谐振器", layout)
        self.assertNotIn("PCB 布线专家知识", layout)
        self.assertIn("PCB 布线专家知识", routing)
        self.assertNotIn("PCB 布局专家知识", routing)

    def test_pcb_task_guide_loads_only_the_selected_phase(self):
        layout = guide("pcb")
        routing = guide("pcb", pcb_phase="routing")
        self.assertIn("PCB 布局专家知识", layout)
        self.assertNotIn("PCB 布线专家知识", layout)
        self.assertIn("PCB 布线专家知识", routing)
        self.assertNotIn("PCB 布局专家知识", routing)
        compact = guide("pcb", compact_pcb=True)
        self.assertIn("PCB 布局专家知识", compact)
        self.assertLess(len(compact), len(layout))
        with self.assertRaisesRegex(ValueError, "仅适用于 PCB"):
            guide("schematic", pcb_phase="layout")
        with self.assertRaisesRegex(ValueError, "不能同时指定"):
            guide("pcb", role_id="pcb_layout_designer", pcb_phase="routing")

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
