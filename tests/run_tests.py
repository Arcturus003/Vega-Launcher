"""Runs every module in tests/ headlessly, in three processes at once (35 s instead of 90 s)."""
import faulthandler
import glob
import os
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PROCESSES = 3


def run(modules):
    # A test stuck on a dialog or thread prints where it hangs and fails, instead of running until CI gives up
    faulthandler.dump_traceback_later(600, exit=True)
    result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromNames(modules))
    sys.stderr.flush()
    # Bypass known PySide6 Shiboken C++ static destructor fast-fail on headless Windows CI
    from ui_components import exit_now
    exit_now(0 if result.wasSuccessful() else 1)


def main():
    files = sorted(glob.glob("tests/test_*.py"), key=os.path.getsize, reverse=True)
    modules = [f"tests.{os.path.basename(f)[:-3]}" for f in files]
    parts = []
    for part in filter(None, (modules[i::PROCESSES] for i in range(PROCESSES))):  # without a module it would start itself again
        output = tempfile.TemporaryFile()
        parts.append((subprocess.Popen([sys.executable, __file__, *part], stdout=output, stderr=subprocess.STDOUT), output))
    codes = []
    for process, output in parts:
        codes.append(process.wait())
        output.seek(0)
        sys.stdout.buffer.write(output.read())
        sys.stdout.flush()
    ok = bool(codes) and not any(codes)
    print("OK: all parts passed" if ok else f"FAILED: exit codes {codes}")
    return 0 if ok else 1


if __name__ == "__main__":
    os.chdir(PROJECT_ROOT)
    sys.path.insert(0, PROJECT_ROOT)
    if sys.argv[1:]:
        run(sys.argv[1:])
    sys.exit(main())
