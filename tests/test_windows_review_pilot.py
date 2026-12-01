"""Ensure the Windows review pilot is installed alongside the desktop."""
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from roleshuttle.install_companion import install


class ReviewPilotInstallTests(unittest.TestCase):
    def test_installs_the_pilot_launcher_and_preserves_the_desktop_configuration(self):
        with TemporaryDirectory() as path:
            desktop = Path(path)
            original = {"desktop.json": b'{"profile":"existing"}', "Start.ps1": b"# existing startup",
                        "desktop.py": b"# existing runner"}
            for name, payload in original.items():
                (desktop / name).write_bytes(payload)

            install(desktop)

            launcher = desktop / "Review-Pilot.ps1"
            self.assertTrue(launcher.is_file())
            expected = files("roleshuttle").joinpath("windows", launcher.name).read_bytes()
            self.assertEqual(launcher.read_bytes(), expected)
            self.assertEqual({name: (desktop / name).read_bytes() for name in original}, original)
            timestamp = launcher.stat().st_mtime_ns
            install(desktop)
            self.assertEqual(launcher.stat().st_mtime_ns, timestamp)
