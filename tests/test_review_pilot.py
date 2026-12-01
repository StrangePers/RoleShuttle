from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from roleshuttle.cli import main


class ReviewPilotTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.home = Path(directory).resolve() / "profile"
        self.enterContext(patch.dict("os.environ", {"ROLESHUTTLE_HOME": str(self.home)}))

    def command(self, *args):
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["review-pilot", *args]), 0)
        return json.loads(output.getvalue())

    def test_empty_report_does_not_create_a_profile(self):
        result = self.command("report")
        self.assertEqual(result["observations"], 0)
        self.assertIsNone(result["original_client_share"])
        self.assertFalse(self.home.exists())

    def test_report_during_first_database_initialization_has_no_observations(self):
        self.home.mkdir()
        (self.home / "review-pilot.sqlite3").touch()
        self.assertEqual(self.command("report")["observations"], 0)

    def test_retry_and_reopened_version_count_once(self):
        first = ("record", "review", "a" * 32, "b" * 64, "--origin", "codex",
                 "--completed-in", "codex", "--seconds", "6")
        self.assertEqual(self.command(*first)["status"], "recorded")
        self.assertEqual(self.command(*first)["status"], "already_recorded")
        self.command("record", "review", "a" * 32, "c" * 64, "--origin", "codex",
                     "--completed-in", "web", "--web-reason", "large_diff", "--seconds", "14")
        self.command("record", "question", "a" * 32, "d" * 32, "--origin", "opencode",
                     "--completed-in", "opencode", "--web-reason", "client_limit")
        result = self.command("report")
        self.assertEqual(result["observations"], 3)
        self.assertEqual(result["by_kind"], {"question": 1, "review": 2})
        self.assertAlmostEqual(result["original_client_share"], 2 / 3)
        self.assertEqual(result["web_visits"], {"client_limit": 1, "large_diff": 1})
        self.assertEqual(result["elapsed_seconds"], {
            "codex": {"samples": 1, "median": 6},
            "web": {"samples": 1, "median": 14},
        })
        self.assertEqual({file.name for file in self.home.iterdir()}, {"review-pilot.sqlite3"})

    def test_conflicting_record_requires_explicit_correction(self):
        common = ("record", "question", "a" * 32, "b" * 32, "--origin", "claude")
        self.command(*common, "--completed-in", "claude")
        with redirect_stdout(StringIO()), patch("sys.stderr", new_callable=StringIO) as error:
            self.assertEqual(main(["review-pilot", *common, "--completed-in", "web"]), 2)
            self.assertIn("web reason", error.getvalue().lower())
        changed = (*common, "--completed-in", "web", "--web-reason", "session_closed")
        with redirect_stdout(StringIO()), patch("sys.stderr", new_callable=StringIO) as error:
            self.assertEqual(main(["review-pilot", *changed]), 2)
            self.assertIn("--replace", error.getvalue())
        self.assertEqual(self.command(*changed, "--replace")["status"], "replaced")
        report = self.command("report")
        self.assertEqual(report["observations"], 1)
        self.assertEqual(report["original_client_share"], 0)

    def test_multiple_web_transitions_do_not_multiply_the_decision(self):
        args = ("record", "review", "a" * 32, "b" * 64, "--origin", "codex",
                "--completed-in", "codex", "--web-reason", "large_diff",
                "--web-reason", "client_limit", "--web-reason", "large_diff")
        self.command(*args)
        self.assertEqual(self.command(*args)["status"], "already_recorded")
        result = self.command("report")
        self.assertEqual(result["observations"], 1)
        self.assertEqual(result["original_client_share"], 1)
        self.assertEqual(result["web_visits"], {"large_diff": 2, "client_limit": 1})
