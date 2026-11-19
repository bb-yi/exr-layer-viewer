"""Install the Windows release dependencies in the viewer's local environment."""

from pathlib import Path
import subprocess
import sys
import sysconfig
import venv


def main() -> int:
    if sys.version_info[:2] != (3, 13) or sysconfig.get_platform() != "win-amd64":
        print("Install Python 3.13 x64 with the Python Launcher, then run this setup again.", file=sys.stderr)
        return 1

    directory = Path(__file__).resolve().parent
    environment = directory / ".venv"
    python = environment / "Scripts" / "python.exe"
    try:
        if not python.is_file():
            venv.EnvBuilder(with_pip=True).create(environment)
        commands = (
            ("-c", "import sys, sysconfig; raise SystemExit(sys.version_info[:2] != (3, 13) "
                   "or sysconfig.get_platform() != 'win-amd64')"),
            ("-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:", "pip==25.3"),
            ("-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:", "--resume-retries=5",
             "-r", str(directory / "requirements.txt")),
            ("-m", "pip", "check"),
            ("-c", "import numpy, OpenImageIO, PIL; from PyQt6.QtWidgets import QApplication; app = QApplication([])"),
        )
        for arguments in commands:
            subprocess.run([str(python), "-I", *arguments], check=True, cwd=directory)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Setup failed: {exc}", file=sys.stderr)
        return 1
    print("Setup complete. Double-click EXRLayerViewer.exe to open the viewer.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
