import contextlib
import io
import json
import unittest

from roleshuttle.cli import main
from roleshuttle.model_settings import effective_fallbacks


class CloudPresets(unittest.TestCase):
    def lookup(self, *args):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            self.assertEqual(main(["preset", *args]), 0)
        return json.loads(stream.getvalue())

    def test_role_and_lane_assignments(self):
        self.assertEqual(self.lookup(), ["codex", "opencode-go", "openrouter-free"])
        self.assertEqual(self.lookup("codex", "--role", "reviewer"),
                         {"model": "gpt-6.2-astra", "effort": "medium"})
        self.assertEqual(self.lookup("opencode-go", "--role", "architect"), {"model": "gemini-4-argon"})
        self.assertEqual(self.lookup("opencode-go", "--lane", "architecture"), {"model": "qwen4-max"})

    def test_previous_go_preset_assignments_keep_distinct_fallbacks(self):
        overrides = {"roles": {}, "lanes": {}}
        for role, previous, expected in (
            ("coordinator", "deepseek-v4.1-flash", "gpt-6-luna"),
            ("specialist", "deepseek-v4-pro", "glm-5.3"),
            ("architect", "kimi-k3.1-pro", "gemini-4-argon"),
        ):
            with self.subTest(role=role):
                primary = {"provider": "opencode_go", "model_id": previous}
                models = [entry["model_id"] for entry in effective_fallbacks("roles", role, primary, overrides)]
                self.assertEqual(models[0], expected)
                self.assertNotIn(previous, models)
                self.assertEqual(effective_fallbacks("roles", role, primary, {"roles": {role: []}}), [])

    def test_free_policy(self):
        policy = self.lookup("openrouter-free")
        self.assertFalse(policy["paid_fallback"])
        self.assertTrue(policy["require_tools"])
        self.assertTrue(all(model.endswith(":free") for model in policy["preferred_models"]))

    def test_missing_assignments_fail(self):
        for args in (("--role", "reviewer"), ("missing",), ("openrouter-free", "--role", "reviewer"),
                     ("codex", "--lane", "critical")):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main(["preset", *args])
            self.assertEqual(error.exception.code, 2)
