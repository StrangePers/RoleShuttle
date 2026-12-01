"""Regression tests for Windows notification dispatch before a panel is running."""
from pathlib import Path
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch


@unittest.skipUnless(sys.platform == "win32", "Windows URL handler")
class ReviewUrlTests(unittest.TestCase):
    def setUp(self):
        handler = Path(__file__).resolve().parents[1] / "src/roleshuttle/windows/review-url.py"
        module = runpy.run_path(str(handler))
        self.main = module["main"]
        self.task = "c" * 32
        self.url = f"{module['SCHEME']}://review/{self.task}"

    @patch("runpy.run_path")
    @patch("subprocess.run")
    def test_starts_the_configured_desktop_before_dispatching_the_task(self, start, dispatch):
        def open_review(path, *, run_name):
            start.assert_called_once()
            self.assertEqual(sys.argv[1:], ["archive-open", self.task])
            self.assertEqual(Path(path).name, "desktop.py")
            self.assertEqual(run_name, "__main__")

        dispatch.side_effect = open_review
        with patch.object(sys, "argv", []):
            self.main([self.url])
        self.assertEqual(start.call_args.args[0][-1], "-StartOnly")
        self.assertEqual(Path(start.call_args.args[0][-2]).name, "Start.ps1")
        self.assertTrue(start.call_args.kwargs["check"])

    @patch("runpy.run_path")
    @patch("subprocess.run")
    def test_invalid_url_and_failed_start_do_not_open_a_browser(self, start, dispatch):
        with self.assertRaises(SystemExit):
            self.main([self.url + "?token=unexpected"])
        start.assert_not_called()
        start.side_effect = subprocess.CalledProcessError(1, "Start.ps1")
        with self.assertRaises(subprocess.CalledProcessError):
            self.main([self.url])
        dispatch.assert_not_called()
