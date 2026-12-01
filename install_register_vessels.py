#!/usr/bin/env python3
"""Create and verify the project-local environment for Register Vessels."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import uuid4
import venv


def main():
    if sys.version_info < (3, 11):
        raise RuntimeError("Install Python 3.11 or newer from https://www.python.org/downloads/.")
    try:
        import tkinter
    except ImportError as error:
        raise RuntimeError("Install Python with Tkinter (Tcl/Tk) support, then run setup again.") from error
    try:
        tkinter.Tcl()
    except tkinter.TclError as error:
        raise RuntimeError("Install Python with Tkinter (Tcl/Tk) support, then run setup again.") from error

    project = Path(__file__).resolve().parent
    environment = project / ".venv"
    backup = project / f".venv.previous-{uuid4().hex[:8]}"
    if environment.exists() or environment.is_symlink():
        environment.rename(backup)
        print(f"Previous environment saved as {backup.name}", flush=True)

    try:
        print("Creating a Python environment for this computer...", flush=True)
        venv.EnvBuilder(with_pip=True, symlinks=False).create(environment)
        python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        print("Installing registration dependencies...", flush=True)
        subprocess.run([str(python), "-m", "pip", "install", "-r", "requirements.txt"],
                       cwd=project, check=True)
        subprocess.run([str(python), "-B", "-c",
                        "import tkinter; tkinter.Tcl(); "
                        "import register_vessels; import register_vessels_app"],
                       cwd=project, check=True)
    except (Exception, KeyboardInterrupt):
        if environment.is_dir():
            shutil.rmtree(environment)
        if backup.exists() or backup.is_symlink():
            backup.rename(environment)
        raise

    print("\nSetup complete. Double-click Launch Register Vessels.command on macOS "
          "or Launch Register Vessels.bat on Windows.")
    print("Use Fiji to scroll through the exported composite TIFF.")


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as error:
        sys.exit(f"\nSetup failed: {error or 'interrupted'}")
