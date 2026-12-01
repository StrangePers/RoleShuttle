import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from roleshuttle import advanced_settings, free_catalog_panel, launch_routing, model_settings
from roleshuttle.free_stage import FreeStage, OpenCodeFreeLimit, candidates
from roleshuttle.go_stage import GoTerminalLength
from roleshuttle.role_panel import run_role
from roleshuttle.stages import read_stage


class FallbackRoutingTests(unittest.TestCase):
    def setUp(self):
        self.templates = model_settings.preset_assignments()
        self.settings = advanced_settings.defaults()
        self.project = {"id": "fixture", "revision": "test-project", "external_code_allowed": True,
                        "automatic_cloud": ["codex", "opencode_go"]}

    def plan(self, category="medium", mode="configured"):
        model = self.templates["codex"]
        return launch_routing.plan(category, model, self.settings, model["roles"]["implementer"], mode=mode)

    def test_missing_model_uses_next_route_and_locks_existing_attempt(self):
        routes = self.plan()
        checked = []

        def observe(route):
            checked.append(route["model"])
            if route["model"] == "gpt-6.2-sol":
                raise ValueError("missing model")
            return route

        selected, _, rejected = launch_routing.choose(routes, self.project, observe)
        self.assertEqual(selected["model"], "gpt-6.1-sol")
        self.assertEqual(checked, ["gpt-6.2-sol", "gpt-6.1-sol"])
        self.assertEqual(rejected[0]["model"], "gpt-6.2-sol")
        checked.clear()
        with self.assertRaisesRegex(ValueError, "No admissible route"):
            launch_routing.choose(routes, self.project, observe, existing=routes[0])
        self.assertEqual(checked, ["gpt-6.2-sol"])

    def test_missing_subscription_skips_same_pool_and_checks_other_provider(self):
        checked = []

        def observe(route):
            checked.append(route["model"])
            if route["provider"] == "codex":
                raise launch_routing.SubscriptionUnavailable("no quota")
            return 20

        route, _, _ = launch_routing.choose(self.plan(mode="recommended"), self.project, observe,
                                           recommended=True, pressure=lambda row, usage: (usage, usage))
        self.assertEqual(route["model"], "glm-5.3-flash")
        self.assertEqual(checked, ["gpt-6.2-sol", "glm-5.3-flash"])

    def test_recommended_medium_uses_deepseek_when_glm_is_unavailable(self):
        routes = self.plan(mode="recommended")

        def observe(route):
            if route["model"] != "deepseek-v4.1-flash":
                raise ValueError("model unavailable")
            return 20

        go = [row["model"] for row in routes if row["provider"] == "opencode_go"]
        self.assertEqual(go[:2], ["glm-5.3-flash", "deepseek-v4.1-flash"])
        route, _, _ = launch_routing.choose(routes, self.project, observe, recommended=True,
                                           pressure=lambda row, usage: (usage, usage))
        self.assertEqual(route["model"], "deepseek-v4.1-flash")
        self.assertFalse(launch_routing.quality_ok(route, "critical", mode="recommended"))

    def test_critical_floor_and_explicit_override(self):
        self.settings["fallbacks"]["lanes"]["critical"] = [{"provider": "codex",
            "model_id": "gpt-6-luna", "effort": "low"}]
        self.settings["fallbacks"]["roles"]["reviewer"] = []
        self.assertEqual([r["model"] for r in self.plan("critical")], ["gpt-6.2-astra"])
        self.settings["fallbacks"]["roles"]["implementer"] = []
        self.assertEqual([r["model"] for r in self.plan()], ["gpt-6.2-sol"])

    def test_only_first_three_distinct_free_router_models_are_pinned(self):
        old = "openrouter/org/old:free"
        new = "openrouter/org/new:free"
        with patch("roleshuttle.free_stage.bridge", return_value=[
            old, old, new, "opencode/example-free", "openrouter/org/third:free", "openrouter/org/extra:free"
        ]), patch.object(free_catalog_panel, "verified_guest_models", return_value=set()):
            routes = candidates()
        self.assertEqual(len(routes), 3)

        def observe(route):
            if route["model"] == old:
                raise ValueError("model rotated out")
            return route

        selected, _, _ = launch_routing.choose(routes, self.project, observe)
        self.assertEqual(selected["model"], new)


class GuestCatalogueTests(unittest.TestCase):
    def test_guest_requires_successful_check_and_is_removed_on_429(self):
        model = "opencode/example-free"
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {"ROLESHUTTLE_HOME": directory}):
            with self.assertRaisesRegex(ValueError, "successful guest test"):
                FreeStage(model).authorize()
            with patch.object(free_catalog_panel, "bridge", return_value="OK"):
                self.assertEqual(free_catalog_panel.action("free-probe", {"model": model})["status"], "available")
            self.assertEqual(free_catalog_panel.verified_guest_models(), {model})
            with patch.object(free_catalog_panel, "bridge", side_effect=OpenCodeFreeLimit(30000)) as worker:
                limited = free_catalog_panel.action("free-probe", {"model": model})
                self.assertEqual(limited["status"], "rate_limited")
                self.assertEqual(free_catalog_panel.action("free-probe", {"model": model}), limited)
                self.assertEqual(worker.call_count, 1)
            self.assertTrue(Path(directory, "opencode-free-retry.json").is_file())
            self.assertEqual(free_catalog_panel.verified_guest_models(), set())


class TextRoleTests(unittest.TestCase):
    def test_go_role_persists_failure_only_switches_on_confirmation(self):
        from roleshuttle.local_tasks import register_project

        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {"ROLESHUTTLE_HOME": str(Path(directory, "profile"))}):
            repository = Path(directory, "repo")
            repository.mkdir()
            subprocess.run(["git", "-C", repository, "init", "-q"], check=True)
            subprocess.run(["git", "-C", repository, "-c", "user.name=Fixture",
                            "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
                            "commit", "--allow-empty", "-qm", "Fixture"], check=True)
            register_project({"id": "fixture", "repository": str(repository), "allowed_paths": ["example.txt"],
                              "external_code_allowed": True, "automatic_cloud": ["opencode_go"]}, "empty")
            model_settings.save_settings(model_settings.preset_assignments()["opencode-go"], "empty")
            request = {"project_id": "fixture", "role": "implementer", "prompt": "Approved fixture", "approved": True}
            proof = {"response_id": "confirmed", "finish_reason": "length", "billing_source": "go-plus",
                     "balance_cost": 0}
            primary, secondary = Mock(), Mock()
            primary.complete.side_effect = GoTerminalLength(proof)

            def fallback(*args):
                receipt_path, = Path(directory, "profile", "stages").glob("rs-*.json")
                self.assertEqual(read_stage(receipt_path.stem)["progress"]["go_failure"]["response_id"], "confirmed")
                return {"status": "returned", "model": "deepseek-v4.1-flash", "result": "OK"}

            secondary.complete.side_effect = fallback
            with patch("roleshuttle.go_stage.configured_stage", side_effect=[primary, secondary]) as factory:
                result = run_role(request, None)
                self.assertEqual(factory.call_count, 2)
            self.assertEqual(result["model"], "deepseek-v4.1-flash")
            self.assertEqual(result["go_failure"]["response_id"], "confirmed")
            self.assertEqual(primary.complete.call_args.args[2], secondary.complete.call_args.args[2])
            self.assertNotEqual(primary.complete.call_args.args[0], secondary.complete.call_args.args[0])
            primary.complete.side_effect = ValueError("Unconfirmed provider outcome")
            with patch("roleshuttle.go_stage.configured_stage", return_value=primary) as factory:
                with self.assertRaisesRegex(ValueError, "Unconfirmed"):
                    run_role(request, None)
                factory.assert_called_once()

    def test_reviewer_excludes_author_and_does_not_retry_failed_request(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {"ROLESHUTTLE_HOME": str(Path(directory, "profile"))}):
            from roleshuttle.local_tasks import register_project

            repository = Path(directory, "repo")
            repository.mkdir()
            subprocess.run(["git", "-C", repository, "init", "-q"], check=True)
            subprocess.run(["git", "-C", repository, "-c", "user.name=Fixture",
                            "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
                            "commit", "--allow-empty", "-qm", "Fixture"], check=True)
            register_project({"id": "fixture", "repository": str(repository), "allowed_paths": ["example.txt"],
                              "external_code_allowed": True, "automatic_cloud": ["codex"]}, "empty")
            model_settings.save_settings(model_settings.preset_assignments()["codex"], "empty")
            request = {"project_id": "fixture", "role": "reviewer", "author_model": "gpt-6.2-astra",
                       "prompt": "Review this fixture", "approved": True}
            with patch("roleshuttle.role_panel.codex_stage", side_effect=ValueError("uncertain result")) as stage:
                async def observe(selected):
                    self.assertEqual(selected["model_id"], "gpt-6-astra")
                    return {}
                with self.assertRaisesRegex(ValueError, "uncertain result"):
                    run_role(request, observe)
                stage.assert_awaited_once_with("reviewer", "Review this fixture", model="gpt-6-astra", effort="medium")


class OfflineFreeCycleTests(unittest.TestCase):
    def test_rotated_model_falls_back_then_patch_is_applied_checked_and_accepted(self):
        from roleshuttle.local_panel import action, model_route
        from roleshuttle.local_tasks import register_project

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.dict("os.environ", {"ROLESHUTTLE_HOME": str(root / "profile")}):
                repository = root / "repo"
                repository.mkdir()
                (repository / "answer.txt").write_bytes(b"before\n")

                def git(*args):
                    subprocess.run(["git", "-C", repository, "-c", "user.name=Fixture",
                                    "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
                                    *args], check=True, capture_output=True)

                git("init", "-q")
                git("add", "answer.txt")
                git("commit", "-qm", "Fixture")
                register_project({
                    "id": "fixture", "repository": str(repository), "allowed_paths": ["answer.txt"],
                    "external_code_allowed": True, "automatic_cloud": [],
                    "checks": [{"id": "answer", "argv": [sys.executable, "-I", "-B", "-c",
                                "from pathlib import Path; assert Path('answer.txt').read_text() == 'after\\n'"]}],
                }, "empty")
                old, new = "openrouter/fixture/old:free", "openrouter/fixture/new:free"

                def fake_bridge(operation, **kwargs):
                    if operation == "catalog":
                        return [old, new]
                    if operation == "authorize":
                        if kwargs["model"] == old:
                            raise ValueError("Free model no longer in the catalogue")
                        return True
                    self.assertEqual(operation, "complete")
                    self.assertEqual(kwargs["model"], new)
                    return ("diff --git a/answer.txt b/answer.txt\n--- a/answer.txt\n+++ b/answer.txt\n"
                            "@@ -1 +1 @@\n-before\n+after\n")

                with patch("roleshuttle.free_stage.bridge", side_effect=fake_bridge):
                    prepared = action("prepare", {
                        "project_id": "fixture", "title": "Free fallback", "prompt": "Change before to after",
                        "allowed_paths": ["answer.txt"], "assignment": model_route()["assignment"],
                        "category": "medium", "launch_mode": "free",
                    })
                    key = {"task_id": prepared["task_id"]}
                    returned = action("launch", key)
                operation = returned["model_operation"]
                self.assertEqual(operation["model"], new)
                self.assertEqual(operation["skipped_routes"][0]["model"], old)
                self.assertFalse(operation["allow_extra_usage"])
                applied = action("apply", key)
                bound = {**key, "fingerprint": applied["attempts"][-1]["receipt"]["fingerprint"]}
                self.assertTrue(action("check", bound)["check_receipt"]["passed"])
                self.assertEqual(action("accept", bound)["status"], "accepted")
                self.assertEqual((repository / "answer.txt").read_bytes(), b"before\n")
