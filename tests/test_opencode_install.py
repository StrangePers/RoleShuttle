import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from roleshuttle.opencode import install as adapter


class OpenCodeInstallerTests(unittest.TestCase):
    def test_failed_plugin_update_restores_previous_runtime(self):
        for previous in (None, b'{"desktop":"old runtime"}'):
            with self.subTest(previous=previous), tempfile.TemporaryDirectory() as scratch:
                root = Path(scratch)
                config = root / "opencode"
                config.mkdir()
                locator = config / "roleshuttle-review.runtime.json"
                if previous is not None:
                    locator.write_bytes(previous)
                desktop = root / "desktop.json"
                desktop.with_name("desktop.py").touch()
                desktop.write_text(json.dumps({"python": sys.executable, "profile": str(root / "profile")}))
                original = adapter.write_file

                def fail_plugin(path, data):
                    if path.name == "roleshuttle-review.js":
                        raise PermissionError("plugin is read-only")
                    original(path, data)

                with patch.object(adapter, "write_file", side_effect=fail_plugin):
                    with self.assertRaisesRegex(PermissionError, "plugin is read-only"):
                        adapter.install(desktop, config)

                if previous is None:
                    self.assertFalse(locator.exists())
                else:
                    self.assertEqual(locator.read_bytes(), previous)
