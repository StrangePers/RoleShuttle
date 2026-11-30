"""Install the OpenCode review plugin for an existing Windows desktop runtime."""
import argparse
from importlib.resources import files
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile


def write_file(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def install(desktop, config_dir):
    desktop = desktop.resolve(strict=True)
    desktop.with_name("desktop.py").resolve(strict=True)
    settings = json.loads(desktop.read_text(encoding="utf-8-sig"))
    interpreter = Path(settings["python"])
    profile = Path(settings["profile"])
    if not interpreter.is_absolute() or not interpreter.is_file() or not profile.is_absolute():
        raise ValueError("Invalid RoleShuttle desktop descriptor")
    if not interpreter.samefile(sys.executable):
        raise ValueError("Run the installer with the Python interpreter named in desktop.json")
    plugin = config_dir / "plugins" / "roleshuttle-review.js"
    payload = files(__package__).joinpath(plugin.name).read_bytes()
    locator = config_dir / "roleshuttle-review.runtime.json"
    try:
        previous = locator.read_bytes()
    except FileNotFoundError:
        previous = None
    write_file(locator, json.dumps({"desktop": str(desktop)}).encode("utf8"))
    try:
        write_file(plugin, payload)
    except OSError:
        if previous is None:
            locator.unlink()
        else:
            write_file(locator, previous)
        raise
    return plugin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("desktop", type=Path, help="Absolute path to the desktop runtime's desktop.json")
    arguments = parser.parse_args()
    if os.name != "nt":
        parser.error("This installer is for the Windows desktop adapter")
    if not arguments.desktop.is_absolute():
        parser.error("desktop.json must be an absolute path")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode"
    try:
        print(install(arguments.desktop, config))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
