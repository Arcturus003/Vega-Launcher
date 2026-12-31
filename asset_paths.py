import os
import sys


def asset_path(*parts: str) -> str:
    """A file or folder in assets/: next to main.exe in the installed app, next to the source files otherwise."""
    here = os.path.dirname(os.path.abspath(__file__))
    beside_exe = os.path.join(os.path.dirname(sys.executable), "assets")
    root = beside_exe if getattr(sys, "frozen", False) and os.path.isdir(beside_exe) else os.path.join(here, "assets")
    return os.path.join(root, *parts)
