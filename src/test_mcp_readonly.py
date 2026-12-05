from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from easyeda_assist.collaboration import create_model_run, save_record
from easyeda_assist.context_pack import build_context_pack, save_context_pack
from easyeda_assist.mcp_readonly import PROTOCOL_VERSION, TOOLS, _response, call_tool, serve
from easyeda_assist.project import new_project
from easyeda_assist.storage import read_json
from easyeda_assist.tasks import create_task


class ReadOnlyMcpTests(unittest.TestCase):
    def test_initialize_and_tool_list_advertise_only_fixed_readonly_tools(self):
        response = _response({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                              "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                         "clientInfo": {"name": "test", "version": "1"}}})
        self.assertEqual(response["result"]["protocolVersion"], PROTOCOL_VERSION)
        self.assertTrue(response["result"]["capabilities"]["tools"]["listChanged"] is False)
        listed = _response({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = {item["name"] for item in listed["result"]["tools"]}
        self.assertEqual(names, {item["name"] for item in TOOLS})
        self.assertNotIn("agent.dispatch", names)
        self.assertFalse(any("cad" in name.lower() and "read" not in name.lower() for name in names))
        self.assertTrue(all(item["annotations"]["readOnlyHint"] for item in TOOLS))

    def test_stdio_handles_notifications_and_returns_one_json_response_per_request(self):
        input_data = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}}),
            "",
        ])
        output = io.StringIO()
        self.assertEqual(serve(io.StringIO(input_data), output), 0)
        responses = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(len(responses), 2)
        self.assertEqual([item["id"] for item in responses], [1, 2])

    def test_project_task_context_and_usage_tools_read_only_summaries(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            project_path = new_project("MCP fixture", "test read only tools")
            project = read_json(project_path)
            task_path = create_task("selection", "compare two candidates", [])
            task = read_json(task_path)
            task["sources"] = [{"id": "private-source", "kind": "manual",
                                "reference": str(Path(folder) / "private.pdf"), "locator": "p. 1",
                                "description": "private datasheet", "sha256": "a" * 64}]
            task_path.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
            pack = build_context_pack(task_path, project_path=project_path)
            pack_path = save_context_pack(pack)
            run = create_model_run(project_id=project["id"], task_id=task["id"],
                                   context_pack_sha256=pack["content_sha256"], executor_kind="manual",
                                   executor_id="human", provider="manual", model_id="manual",
                                   usage_source="manual_entry", input_tokens=88, output_tokens=12)
            save_record(run)

            project_result = call_tool("read_project", {"project_id": project["id"]})
            task_result = call_tool("read_task", {"task_id": task["id"]})
            pack_result = call_tool("validate_context_pack", {"task_id": task["id"], "pack_id": pack["pack_id"]})
            usage = call_tool("usage_report", {"project_id": project["id"]})
            self.assertEqual(project_result["project_id"], project["id"])
            self.assertEqual(task_result["task_id"], task["id"])
            self.assertNotIn("reference", task_result["sources"][0])
            self.assertNotIn(str(Path(folder)), json.dumps(task_result))
            self.assertEqual(pack_result["content_sha256"], pack["content_sha256"])
            self.assertEqual(usage["token_totals_observed"]["input_tokens"], 88)
            self.assertTrue(pack_path.is_file())
            segment_index = call_tool("inspect_context_pack", {
                "task_id": task["id"], "pack_id": pack["pack_id"]})
            segment_id = segment_index["segments"][0]["id"]
            segment = call_tool("read_context_segment", {
                "task_id": task["id"], "pack_id": pack["pack_id"], "segment_id": segment_id})
            self.assertEqual(segment["segment_id"], segment_id)
            self.assertIn("compare two candidates", segment["text"])
            self.assertEqual(len(segment["text"].encode("utf-8")),
                             next(item["utf8_bytes"] for item in pack["segments"] if item["id"] == segment_id))

    def test_tool_errors_are_reported_without_accepting_arbitrary_paths(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, {"EASYEDA_ASSIST_DATA_DIR": str(Path(folder) / "runtime")}):
            response = _response({"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                                  "params": {"name": "read_task", "arguments": {"task_id": "../outside"}}})
            self.assertTrue(response["result"]["isError"])
            with self.assertRaisesRegex(ValueError, "未支持字段"):
                call_tool("read_task", {"task_id": "task-x", "path": str(Path(folder))})
            unknown = _response({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                 "params": {"name": "execute_shell", "arguments": {}}})
            self.assertTrue(unknown["result"]["isError"])

    def test_guide_tool_returns_phase_specific_pcb_playbook(self):
        layout = call_tool("get_guide", {"mode": "pcb", "pcb_phase": "layout"})["guide"]
        routing = call_tool("get_guide", {"mode": "pcb", "pcb_phase": "routing"})["guide"]
        self.assertIn("PCB 布局专家知识", layout)
        self.assertIn("PCB 布线专家知识", routing)


if __name__ == "__main__":
    unittest.main()
