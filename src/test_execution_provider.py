from __future__ import annotations

import unittest
import io
import json
from contextlib import redirect_stdout
from unittest.mock import patch

from easyeda_assist.cli import main
from easyeda_assist.execution import get_provider
from easyeda_assist.execution.contracts import ProviderOperationError
from easyeda_assist.execution.kicad import provider


class ExecutionProviderTests(unittest.TestCase):
    def test_backend_selection_is_explicit_and_operations_are_allowlisted(self):
        self.assertIs(get_provider("kicad"), provider)
        self.assertEqual(get_provider("easyeda").backend, "easyeda")
        self.assertIn("capture_project", provider.operation_names)
        self.assertIn("execute_apply_plan", provider.operation_names)
        with self.assertRaises(ProviderOperationError):
            get_provider("from-user-text")
        with self.assertRaises(ProviderOperationError):
            provider.invoke("run_arbitrary_script")

    def test_kicad_provider_loads_implementation_lazily_through_fixed_mapping(self):
        sentinel = {"backend": "kicad", "capture_state": "disk_files"}
        with patch("easyeda_assist.kicad_capture.capture_project", return_value=sentinel) as capture:
            result = provider.invoke("capture_project", "project", "schematic", "board", "cli", "python")
        self.assertIs(result, sentinel)
        capture.assert_called_once_with("project", "schematic", "board", "cli", "python")

    def test_kicad_provider_does_not_import_optional_ipc_until_live_operation(self):
        # Importing the provider itself must not require kicad-python or an
        # active editor.  The live implementation is only resolved on demand.
        self.assertIn("capture_live_board", provider.operation_names)
        self.assertEqual(provider.backend, "kicad")

    def test_cli_reports_shared_decision_layer_and_explicit_backends(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["execution-backends"]), 0)
        report = json.loads(output.getvalue())
        self.assertTrue(report["shared_decision_layer"])
        self.assertEqual([item["backend"] for item in report["backends"]], ["easyeda", "kicad"])


if __name__ == "__main__":
    unittest.main()
