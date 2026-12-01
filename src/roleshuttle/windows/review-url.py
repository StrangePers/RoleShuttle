"""Register and handle a per-installation Windows RoleShuttle review URL."""
from hashlib import sha256
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import winreg


ROOT = Path(__file__).resolve().parent
SCHEME = "roleshuttle-review-" + sha256(os.path.normcase(str(ROOT)).encode()).hexdigest()[:24]


def register():
    command = f'"{sys.executable}" -I -B "{Path(__file__).resolve()}" "%1"'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{SCHEME}") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "RoleShuttle task review")
        winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(key, r"shell\open\command") as open_key:
            winreg.SetValueEx(open_key, "", 0, winreg.REG_SZ, command)
    print(SCHEME)


def main(args):
    if args == ["register"]:
        register()
        return
    match = re.fullmatch(rf"{SCHEME}://review/([0-9a-f]{{32}})/?", args[0]) if len(args) == 1 else None
    if not match:
        raise SystemExit("Invalid RoleShuttle review URL")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # Use the same loopback listener and health check as the normal desktop shortcut.
    subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                    "-File", str(ROOT / "Start.ps1"), "-StartOnly"],
                   check=True, timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
    launcher = ROOT / "desktop.py"
    sys.argv[:] = [str(launcher), "archive-open", match[1]]
    runpy.run_path(str(launcher), run_name="__main__")


if __name__ == "__main__":
    main(sys.argv[1:])
