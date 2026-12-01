import json
import os
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from roleshuttle import free_catalog_panel, native_opencode_free as native


class NativeOpenCodeFreeTests(TestCase):
    def test_only_exact_active_native_zero_price_models(self):
        model = {"id": "example-free", "modelID": "example-free", "providerID": "opencode",
                 "enabled": True, "status": "active", "capabilities": {"input": ["text"], "output": ["text"]},
                 "cost": [{"input": 0, "output": 0, "cache": {"read": 0, "write": 0}}]}
        self.assertEqual(native.free_models({"data": [
            model, {**model, "modelID": "paid-alias"},
            {**model, "providerID": "opencode-go"},
            {**model, "cost": [{"input": 0, "output": 0, "cache": {"read": 1}}]},
            {**model, "cost": [{"input": 0, "output": 0, "request": 1}]},
        ]}), ["opencode/example-free"])

    def test_completion_requires_terminal_zero_and_rejects_tool_use(self):
        def result(cost, *extra):
            return CompletedProcess([], 0, b"\n".join(json.dumps(x).encode() for x in [
                {"type": "text", "part": {"text": "OK"}}, *extra,
                {"type": "step_finish", "part": {"reason": "stop", "cost": cost}},
            ]))
        self.assertEqual(native.completion_text(result(0)), "OK")
        for response in (result(1), result(None), result(False), result(0, {"type": "tool_use"})):
            with self.subTest(response=response), self.assertRaises(ValueError):
                native.completion_text(response)

    def test_native_opt_in_keeps_guest_cooldown_and_verification_separate(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"ROLESHUTTLE_HOME": directory}):
            guest = free_catalog_panel.state_path("retry")
            (Path(directory) / "opencode-free-native.enabled").touch()
            self.assertNotEqual(free_catalog_panel.state_path("retry"), guest)
            self.assertEqual(free_catalog_panel.state_path("verified").name, "opencode-free-native-verified.json")
