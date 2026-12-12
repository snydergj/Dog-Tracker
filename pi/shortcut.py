"""Install or run the Dog Tracker desktop shortcut on Raspberry Pi OS."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys


PROJECT = Path(__file__).resolve().parents[1]


def xdg_home(variable, fallback):
    return Path(os.environ.get(variable) or Path.home() / fallback)


def desktop_directory():
    utility = shutil.which("xdg-user-dir")
    if utility:
        result = subprocess.run([utility, "DESKTOP"], capture_output=True, text=True, check=False)
        location = Path(result.stdout.strip())
        if result.returncode == 0 and location.is_absolute() and location != Path.home():
            return location
    return Path.home() / "Desktop"


def desktop_argument(argument):
    # Desktop entries process general string escapes before parsing Exec quotes.
    argument = str(argument).replace("%", "%%")
    argument = "".join("\\" + character if character in '\\"\x60$' else character for character in argument)
    return '"' + argument.replace("\\", "\\\\") + '"'


def install():
    command = f"python3 {desktop_argument(PROJECT / 'pi' / 'shortcut.py')} --launch"
    contents = ("[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Jamboni\n"
                "Comment=Update and open the collar dashboard\n"
                f"Exec={command}\n"
                "Icon=applications-internet\n"
                "Terminal=false\n"
                "Categories=Utility;\n")
    for folder in (desktop_directory(), xdg_home("XDG_DATA_HOME", ".local/share") / "applications"):
        folder.mkdir(parents=True, exist_ok=True)
        entry = folder / "dog-tracker.desktop"
        if entry.is_file() and entry.read_text(encoding="utf-8") == contents and os.access(entry, os.X_OK):
            continue
        entry.write_text(contents, encoding="utf-8")
        entry.chmod(0o755)
        print(f"Installed {entry}")


def notify(message):
    program = shutil.which("notify-send")
    if program:
        try:
            subprocess.run([program, "Jamboni", message], timeout=5, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass


def launch():
    import fcntl

    state = xdg_home("XDG_STATE_HOME", ".local/state") / "dog-tracker"
    state.mkdir(parents=True, exist_ok=True)
    log_path = state / "launch.log"
    with (state / "launch.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            notify("The dashboard is already open.")
            return 0
        with log_path.open("w", encoding="utf-8") as log:
            environment = dict(os.environ, GIT_TERMINAL_PROMPT="0")
            try:
                updated = subprocess.run(["git", "pull", "--ff-only"], cwd=PROJECT, env=environment,
                                         stdout=log, stderr=subprocess.STDOUT, timeout=20, check=False)
                if updated.returncode:
                    print("Git pull failed. Opening the installed dashboard.", file=log, flush=True)
            except (OSError, subprocess.TimeoutExpired) as error:
                print(f"Git pull unavailable. Opening the installed dashboard. {error}", file=log, flush=True)
            subprocess.run([sys.executable, str(PROJECT / "pi" / "shortcut.py")], cwd=PROJECT,
                           stdout=log, stderr=subprocess.STDOUT, check=False)
            result = subprocess.run([sys.executable, str(PROJECT / "pi" / "native.py")], cwd=PROJECT,
                                    stdout=log, stderr=subprocess.STDOUT, check=False)
            if result.returncode:
                notify(f"The dashboard exited with an error. See {log_path}")
            return result.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launch", action="store_true", help="Update the checkout and open the native dashboard")
    options = parser.parse_args()
    if options.launch:
        return launch()
    install()
    return 0


if __name__ == "__main__":
    sys.exit(main())
