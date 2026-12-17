"""Open a file or folder with the system's default app, on Windows, macOS and
Linux (os.startfile is Windows only). Used by the launcher, the reporter and the
app (snackbar View), so it imports nothing but the standard library."""

import os
import subprocess
import sys
from pathlib import Path


def show_in_folder(path: Path) -> bool:
    """Open the folder holding *path*, with the file selected on Windows."""
    if os.name == "nt":
        try:
            subprocess.Popen(["explorer", "/select,", str(path)])
            return True
        except OSError:
            pass
    return open_path(Path(path).parent)


def open_path(path: Path) -> bool:
    """Open a folder or file with the system's default app. False when that
    could not be done (missing path, no xdg-open)."""
    try:
        if not Path(path).exists():
            return False
        if os.name == "nt":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return True
    except Exception:
        return False
