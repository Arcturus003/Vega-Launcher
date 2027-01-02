#!/usr/bin/env python3
"""
Vega Launcher Release Helper
Automates pre-flight tests, version & WhatsNew validation, safe read-only cleanup,
PyInstaller compilation, asset copying, secret auditing, isolated smoke test,
Inno Setup packaging, stale installer cleanup, and safe GitHub release publication.
"""

import argparse
import ctypes
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

from copy_assets import BUNDLED_ITEMS, copy_assets, rmtree_readonly

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))

FORBIDDEN_BUNDLE_FILES = frozenset({"token.json", "launcher_config.json", ".env"})
SECRET_GIT_PATTERN = re.compile(
    r"(^|/)((credentials|token|launcher_config)\.json|\.env(\..*)?|[^/]+\.(pem|key))$",
    re.IGNORECASE,
)


def resolve_venv_python(project_root=PROJECT_ROOT):
    for rel in (
        os.path.join(".venv", "Scripts", "python.exe"),
        os.path.join("venv", "Scripts", "python.exe"),
    ):
        candidate = os.path.join(project_root, rel)
        if os.path.exists(candidate):
            return candidate
    return sys.executable


def resolve_iscc():
    found = shutil.which("ISCC") or shutil.which("ISCC.exe")
    if found:
        return found
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        os.path.join(local_app, "Programs", "Inno Setup 6", "ISCC.exe") if local_app else "",
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None


def resolve_gh():
    found = shutil.which("gh") or shutil.which("gh.exe")
    if found:
        return found
    for path in (
        r"C:\Program Files\GitHub CLI\gh.exe",
        r"C:\Program Files (x86)\GitHub CLI\gh.exe",
    ):
        if os.path.exists(path):
            return path
    return None


def run_cmd(cmd, cwd=PROJECT_ROOT, check=True, capture_output=False):
    label = " ".join(cmd) if isinstance(cmd, list) else cmd
    if not capture_output:
        print(f"\n[RUN] {label}")
    res = subprocess.run(
        cmd,
        cwd=cwd,
        shell=isinstance(cmd, str),
        check=check,
        capture_output=capture_output,
        text=capture_output,
        encoding="utf-8" if capture_output else None,
        errors="replace" if capture_output else None,
    )
    return res


def get_current_version(project_root=PROJECT_ROOT):
    version_py = os.path.join(project_root, "version_info.py")
    with open(version_py, "r", encoding="utf-8") as f:
        content = f.read()
    match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', content)
    if not match:
        raise ValueError("Could not find __version__ in version_info.py")
    return match.group(1)


def parse_setup_iss(text):
    ver_m = re.search(r'#define\s+MyAppVersion\s+["\']([^"\']+)["\']', text)
    tr_m = re.search(r"^turkish\.WhatsNew=(.*)$", text, re.MULTILINE)
    en_m = re.search(r"^english\.WhatsNew=(.*)$", text, re.MULTILINE)
    return {
        "version": ver_m.group(1).strip() if ver_m else None,
        "whats_new_tr": tr_m.group(1).strip() if tr_m else "",
        "whats_new_en": en_m.group(1).strip() if en_m else "",
    }


def get_setup_iss_metadata(project_root=PROJECT_ROOT):
    setup_iss = os.path.join(project_root, "setup.iss")
    with open(setup_iss, "r", encoding="utf-8-sig") as f:
        return parse_setup_iss(f.read())


def bump_version_string(current_ver, bump_type="patch"):
    parts = [int(p) for p in current_ver.split(".")]
    while len(parts) < 3:
        parts.append(0)
    major, minor, patch = parts[0], parts[1], parts[2]
    if bump_type == "major":
        return f"{major + 1}.0.0"
    if bump_type == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def set_version(new_ver, project_root=PROJECT_ROOT):
    print(f"\n[*] Updating version to {new_ver}...")
    version_py = os.path.join(project_root, "version_info.py")
    with open(version_py, "r", encoding="utf-8") as f:
        content = f.read()
    new_content = re.sub(
        r'__version__\s*=\s*["\'][^"\']+["\']', f'__version__ = "{new_ver}"', content
    )
    with open(version_py, "w", encoding="utf-8") as f:
        f.write(new_content)

    setup_iss = os.path.join(project_root, "setup.iss")
    with open(setup_iss, "r", encoding="utf-8") as f:
        s_content = f.read()
    s_new = re.sub(
        r'#define\s+MyAppVersion\s+["\'][^"\']+["\']',
        f'#define MyAppVersion "{new_ver}"',
        s_content,
    )
    with open(setup_iss, "w", encoding="utf-8") as f:
        f.write(s_new)
    print(f"[+] Version set to {new_ver}.")


def get_latest_git_tag(project_root=PROJECT_ROOT):
    res = subprocess.run(
        ["git", "describe", "--tags", "--abbrev=0"],
        cwd=project_root,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip() if res.returncode == 0 else None


def validate_version_and_whatsnew(
    project_root=PROJECT_ROOT, allow_unchanged_whatsnew=False, last_tag=None
):
    py_ver = get_current_version(project_root)
    iss = get_setup_iss_metadata(project_root)
    if iss["version"] != py_ver:
        raise ValueError(
            f"Version mismatch: version_info.py={py_ver!r} vs setup.iss={iss['version']!r}"
        )

    for lang_key in ("whats_new_tr", "whats_new_en"):
        raw = iss[lang_key]
        if not raw:
            raise ValueError(f"setup.iss {lang_key} is empty.")
        items = [line.strip() for line in raw.split("%n") if line.strip()]
        if not (1 <= len(items) <= 3):
            raise ValueError(
                f"setup.iss {lang_key} must have 1 to 3 items, found {len(items)}."
            )

    if not allow_unchanged_whatsnew:
        tag = last_tag if last_tag is not None else get_latest_git_tag(project_root)
        if tag and tag != f"v{py_ver}":
            prev = subprocess.run(
                ["git", "show", f"{tag}:setup.iss"],
                cwd=project_root,
                capture_output=True,
                text=True,
                encoding="utf-8-sig",
                errors="replace",
            )
            if prev.returncode == 0:
                prev_iss = parse_setup_iss(prev.stdout)
                if (
                    prev_iss["whats_new_tr"] == iss["whats_new_tr"]
                    or prev_iss["whats_new_en"] == iss["whats_new_en"]
                ):
                    raise ValueError(
                        f"setup.iss turkish.WhatsNew / english.WhatsNew have not changed since {tag}. "
                        "Update them for this release (or pass --allow-unchanged-whatsnew)."
                    )
    return py_ver


def run_preflight_checks(project_root=PROJECT_ROOT, venv_python=None):
    print("\n" + "=" * 50)
    print(" 1. PRE-FLIGHT VERIFICATION CHECKS")
    print("=" * 50)
    creds = os.path.join(project_root, "credentials.json")
    if not os.path.exists(creds):
        raise FileNotFoundError(
            "credentials.json is missing from project root; required for Google OAuth in packaged builds."
        )
    venv_python = venv_python or resolve_venv_python(project_root)
    run_tests_py = os.path.join(project_root, "tests", "run_tests.py")
    run_cmd([venv_python, run_tests_py], cwd=project_root)
    print("[+] Pre-flight checks passed.")


def sanitize_and_audit_bundle(project_root=PROJECT_ROOT):
    bundle_dir = os.path.join(project_root, "build_out", "main")
    if not os.path.isdir(bundle_dir):
        raise FileNotFoundError(f"Bundle directory not found: {bundle_dir}")

    # Remove any accidentally copied token.json first
    for rel in ("token.json", os.path.join("_internal", "token.json")):
        p = os.path.join(bundle_dir, rel)
        if os.path.exists(p):
            os.remove(p)
            print(f"[-] Removed sensitive file from bundle: {p}")

    # Audit entire bundle tree for forbidden secret files
    found_forbidden = []
    for dirpath, _, filenames in os.walk(bundle_dir):
        for name in filenames:
            if name.lower() in FORBIDDEN_BUNDLE_FILES:
                found_forbidden.append(os.path.relpath(os.path.join(dirpath, name), bundle_dir))
    if found_forbidden:
        raise RuntimeError(
            f"Forbidden secret files found in build_out/main: {', '.join(found_forbidden)}"
        )

    # Verify required credentials.json is packaged in both locations
    for rel in ("credentials.json", os.path.join("_internal", "credentials.json")):
        p = os.path.join(bundle_dir, rel)
        if not os.path.exists(p):
            raise FileNotFoundError(f"Required runtime credentials missing from bundle: {p}")
    # The libraries' licences must travel with them, and the GPL-only Qt part must not
    for rel in ("THIRD_PARTY_NOTICES.txt", os.path.join("licenses", "LGPL-3.0.txt"), os.path.join("licenses", "python", "requests")):
        if not os.path.exists(os.path.join(bundle_dir, rel)):
            raise FileNotFoundError(f"Licence text missing from bundle: {rel}")
    if any("virtualkeyboard" in name.lower() for _, _, names in os.walk(bundle_dir) for name in names):
        raise RuntimeError("Qt Virtual Keyboard (GPL-only) is in build_out/main; see main.spec")
    print("[+] Bundle secret audit passed (clean of tokens/configs, credentials.json present).")


def read_pe_file_version(exe_path):
    """Read VS_FIXEDFILEINFO FileVersion from a Windows PE executable."""
    if sys.platform != "win32":
        return None
    version_dll = ctypes.windll.version
    size = version_dll.GetFileVersionInfoSizeW(exe_path, None)
    if not size:
        raise RuntimeError(f"Could not read FileVersion info from {exe_path}")
    buf = ctypes.create_string_buffer(size)
    if not version_dll.GetFileVersionInfoW(exe_path, 0, size, buf):
        raise RuntimeError(f"GetFileVersionInfoW failed for {exe_path}")

    class VS_FIXEDFILEINFO(ctypes.Structure):
        _fields_ = [
            ("dwSignature", ctypes.c_uint32),
            ("dwStrucVersion", ctypes.c_uint32),
            ("dwFileVersionMS", ctypes.c_uint32),
            ("dwFileVersionLS", ctypes.c_uint32),
            ("dwProductVersionMS", ctypes.c_uint32),
            ("dwProductVersionLS", ctypes.c_uint32),
            ("dwFileFlagsMask", ctypes.c_uint32),
            ("dwFileFlags", ctypes.c_uint32),
            ("dwFileOS", ctypes.c_uint32),
            ("dwFileType", ctypes.c_uint32),
            ("dwFileSubtype", ctypes.c_uint32),
            ("dwFileDateMS", ctypes.c_uint32),
            ("dwFileDateLS", ctypes.c_uint32),
        ]

    lp_val = ctypes.c_void_p()
    u_len = ctypes.c_uint(0)
    if not version_dll.VerQueryValueW(buf, "\\", ctypes.byref(lp_val), ctypes.byref(u_len)):
        raise RuntimeError(f"VerQueryValueW failed for {exe_path}")
    info = ctypes.cast(lp_val, ctypes.POINTER(VS_FIXEDFILEINFO)).contents
    major = info.dwFileVersionMS >> 16
    minor = info.dwFileVersionMS & 0xFFFF
    patch = info.dwFileVersionLS >> 16
    build = info.dwFileVersionLS & 0xFFFF
    return f"{major}.{minor}.{patch}.{build}" if build else f"{major}.{minor}.{patch}"


def read_embedded_app_version(exe_path, venv_python=None):
    """Extract version_info.__version__ from a PyInstaller-built main.exe."""
    venv_python = venv_python or resolve_venv_python()
    code = (
        "import sys; "
        "from PyInstaller.archive.readers import CArchiveReader; "
        "c = CArchiveReader(sys.argv[1]); "
        "pyz = c.open_embedded_archive('PYZ.pyz'); "
        "ns = {}; exec(pyz.extract('version_info'), {'__builtins__': {}}, ns); "
        "print(ns['__version__'])"
    )
    res = subprocess.run(
        [venv_python, "-c", code, exe_path],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def run_smoke_test(exe_path, wait_seconds=4.5):
    """Launch main.exe with isolated temp APPDATA and confirm it stays alive cleanly."""
    if not os.path.exists(exe_path):
        raise FileNotFoundError(f"Executable not found for smoke test: {exe_path}")
    print(f"\n[*] Running isolated launch smoke test ({wait_seconds:.1f}s)...")
    temp_root = tempfile.mkdtemp(prefix="vega_smoke_")
    appdata = os.path.join(temp_root, "AppData", "Roaming")
    localappdata = os.path.join(temp_root, "AppData", "Local")
    os.makedirs(appdata, exist_ok=True)
    os.makedirs(localappdata, exist_ok=True)

    env = os.environ.copy()
    env["APPDATA"] = appdata
    env["LOCALAPPDATA"] = localappdata
    env["VEGA_ALLOW_MULTIPLE"] = "1"

    proc = subprocess.Popen(
        [exe_path],
        cwd=os.path.dirname(exe_path),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            rc = proc.poll()
            if rc is not None:
                _, err = proc.communicate(timeout=5)
                raise RuntimeError(
                    f"Smoke test failed: main.exe exited early with code {rc}.\n"
                    f"stderr: {err.decode('utf-8', errors='replace')[:1000]}"
                )
            time.sleep(0.25)
        print("[+] Smoke test passed: main.exe launched and stayed responsive.")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        rmtree_readonly(temp_root)


def cleanup_old_installers(build_out_dir, keep_filename):
    removed = []
    for path in glob.glob(os.path.join(build_out_dir, "VegaLauncher_Setup_v*.exe")):
        if os.path.basename(path) != keep_filename:
            os.remove(path)
            removed.append(os.path.basename(path))
    if removed:
        print(f"[-] Removed stale installers: {', '.join(removed)}")
    return removed


def verify_artifacts(
    project_root, expected_version, installer_exe, verify_bundle=True, venv_python=None
):
    if not os.path.exists(installer_exe):
        raise FileNotFoundError(f"Installer not found: {installer_exe}")
    setup_ver = read_pe_file_version(installer_exe)
    if setup_ver and setup_ver != expected_version:
        raise ValueError(
            f"Installer FileVersion mismatch: expected {expected_version!r}, got {setup_ver!r}"
        )
    print(f"[+] Installer FileVersion verified: {setup_ver}")

    bundle_dir = os.path.join(project_root, "build_out", "main")
    if verify_bundle or os.path.isdir(bundle_dir):
        sanitize_and_audit_bundle(project_root)
        main_exe = os.path.join(bundle_dir, "main.exe")
        embedded_ver = read_embedded_app_version(main_exe, venv_python=venv_python)
        if embedded_ver != expected_version:
            raise ValueError(
                f"Embedded version_info mismatch in main.exe: expected {expected_version!r}, got {embedded_ver!r}"
            )
        print(f"[+] Embedded main.exe version verified: {embedded_ver}")


def build_installer(version, project_root=PROJECT_ROOT, venv_python=None, skip_smoke=False):
    venv_python = venv_python or resolve_venv_python(project_root)

    print("\n" + "=" * 50)
    print(" 2. CLEANING PREVIOUS BUILD & COMPILING (PyInstaller)")
    print("=" * 50)
    rmtree_readonly(os.path.join(project_root, "build_out", "main"))
    rmtree_readonly(os.path.join(project_root, "build", "main"))

    spec_file = os.path.join(project_root, "main.spec")
    run_cmd(
        [venv_python, "-m", "PyInstaller", spec_file, "--distpath", "build_out", "--workpath", "build", "--clean", "-y"],
        cwd=project_root,
    )

    print("\n" + "=" * 50)
    print(" 3. COPYING ASSETS & SECRET AUDIT")
    print("=" * 50)
    copy_assets(project_root)
    sanitize_and_audit_bundle(project_root)

    if not skip_smoke:
        run_smoke_test(os.path.join(project_root, "build_out", "main", "main.exe"))

    print("\n" + "=" * 50)
    print(" 4. CREATING SETUP INSTALLER (Inno Setup)")
    print("=" * 50)
    iscc_bin = resolve_iscc()
    if not iscc_bin:
        raise FileNotFoundError(
            "Inno Setup ISCC.exe not found (checked PATH, %LOCALAPPDATA%\\Programs\\Inno Setup 6, Program Files)."
        )

    setup_iss = os.path.join(project_root, "setup.iss")
    run_cmd([iscc_bin, setup_iss], cwd=project_root)

    expected_name = f"VegaLauncher_Setup_v{version}.exe"
    expected_exe = os.path.join(project_root, "build_out", expected_name)
    verify_artifacts(project_root, version, expected_exe, verify_bundle=True, venv_python=venv_python)
    cleanup_old_installers(os.path.join(project_root, "build_out"), keep_filename=expected_name)
    size_mb = os.path.getsize(expected_exe) / (1024 * 1024)
    print(f"\n[+] Installer ready: {expected_exe} ({size_mb:.1f} MB)")
    return expected_exe


def parse_git_status_porcelain(output):
    untracked = []
    tracked = []
    for line in output.splitlines():
        if not line.strip():
            continue
        code = line[:2]
        path = line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1].strip('"')
        if code == "??":
            untracked.append(path)
        else:
            tracked.append(path)
    return tracked, untracked


def sources_newer_than(installer_exe, project_root=PROJECT_ROOT):
    """Files that go into the installer and changed after it was built."""
    built = os.path.getmtime(installer_exe)
    paths = [p for p in glob.glob(os.path.join(glob.escape(project_root), "*.py")) if os.path.basename(p) != "release_helper.py"]
    for item in ("main.spec", "setup.iss", *BUNDLED_ITEMS):
        path = os.path.join(project_root, item)
        paths.append(path)
        paths += [os.path.join(root, name) for root, _, names in os.walk(path) for name in names]
    return sorted(os.path.relpath(p, project_root) for p in paths if os.path.isfile(p) and os.path.getmtime(p) > built)


def validate_git_for_publish(project_root=PROJECT_ROOT):
    branch = run_cmd(
        ["git", "branch", "--show-current"], cwd=project_root, capture_output=True
    ).stdout.strip()
    if branch != "main":
        raise RuntimeError(
            f"Publish aborted: current branch is {branch!r}, expected 'main'. "
            "Fast-forward 'main' explicitly after approval before publishing."
        )

    status_out = run_cmd(
        ["git", "status", "--porcelain"], cwd=project_root, capture_output=True
    ).stdout
    tracked, untracked = parse_git_status_porcelain(status_out)
    if untracked:
        raise RuntimeError(
            "Publish aborted: untracked files exist in workspace (never using git add -A): "
            + ", ".join(untracked)
        )
    secret_hits = [p for p in tracked if SECRET_GIT_PATTERN.search(p.replace("\\", "/"))]
    if secret_hits:
        raise RuntimeError(f"Publish aborted: secret files detected in git status: {', '.join(secret_hits)}")
    return tracked


def publish_release(version, installer_exe, notes_file, project_root=PROJECT_ROOT):
    print("\n" + "=" * 50)
    print(" 5. PUBLISHING GITHUB RELEASE")
    print("=" * 50)
    if not notes_file or not os.path.exists(notes_file):
        raise ValueError("--notes-file is required for --publish and must point to an existing file.")
    with open(notes_file, "r", encoding="utf-8") as f:
        if not f.read().strip():
            raise ValueError(f"Release notes file is empty: {notes_file}")

    gh_bin = resolve_gh()
    if not gh_bin:
        raise FileNotFoundError("GitHub CLI (gh) not found on PATH or standard install locations.")

    tracked = validate_git_for_publish(project_root)
    tag = f"v{version}"

    if tracked:
        run_cmd(["git", "add", "-u"], cwd=project_root)
        staged = run_cmd(
            ["git", "diff", "--cached", "--name-only"], cwd=project_root, capture_output=True
        ).stdout.splitlines()
        secret_staged = [p for p in staged if SECRET_GIT_PATTERN.search(p.replace("\\", "/"))]
        if secret_staged:
            raise RuntimeError(f"Aborting commit: secret files staged: {', '.join(secret_staged)}")
        if staged:
            run_cmd(["git", "commit", "-m", f"chore: release {version}"], cwd=project_root)

    run_cmd(["git", "push", "origin", "main"], cwd=project_root)
    run_cmd(
        [
            gh_bin,
            "release",
            "create",
            tag,
            installer_exe,
            "--target",
            "main",
            "--title",
            f"Vega Launcher {tag}",
            "--notes-file",
            notes_file,
        ],
        cwd=project_root,
    )
    view = run_cmd(
        [gh_bin, "release", "view", tag, "--json", "url,tagName,isDraft,isPrerelease,assets"],
        cwd=project_root,
        capture_output=True,
    )
    meta = json.loads(view.stdout)
    print(f"\n[+] Published {meta['tagName']}: {meta['url']}")
    return meta


def main(argv=None):
    parser = argparse.ArgumentParser(description="Vega Launcher Release Helper")
    parser.add_argument("--bump", choices=["patch", "minor", "major"], default=None)
    parser.add_argument("--version", type=str, default=None)
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--skip-smoke", action="store_true")
    parser.add_argument("--allow-unchanged-whatsnew", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--notes-file", type=str, default=None)
    args = parser.parse_args(argv)

    venv_python = resolve_venv_python(PROJECT_ROOT)
    current_ver = get_current_version(PROJECT_ROOT)
    print(f"[*] Current version: {current_ver} (Python: {venv_python})")

    target_ver = current_ver
    if args.version:
        target_ver = args.version
    elif args.bump:
        target_ver = bump_version_string(current_ver, args.bump)

    if target_ver != current_ver:
        set_version(target_ver, PROJECT_ROOT)

    try:
        validate_version_and_whatsnew(
            PROJECT_ROOT, allow_unchanged_whatsnew=args.allow_unchanged_whatsnew
        )

        installer_exe = os.path.join(
            PROJECT_ROOT, "build_out", f"VegaLauncher_Setup_v{target_ver}.exe"
        )

        if args.verify_only:
            verify_artifacts(
                PROJECT_ROOT, target_ver, installer_exe, verify_bundle=False, venv_python=venv_python
            )
            print("\n[+] Verification complete.")
            return

        if not args.skip_build:
            if not args.skip_tests:
                run_preflight_checks(PROJECT_ROOT, venv_python=venv_python)
            installer_exe = build_installer(
                target_ver, PROJECT_ROOT, venv_python=venv_python, skip_smoke=args.skip_smoke
            )
        else:
            verify_artifacts(
                PROJECT_ROOT, target_ver, installer_exe, verify_bundle=False, venv_python=venv_python
            )
            changed = sources_newer_than(installer_exe, PROJECT_ROOT) if args.publish else []
            if changed:
                raise RuntimeError("Publish aborted: changed after the installer was built, build again: " + ", ".join(changed))
    except BaseException:
        if target_ver != current_ver:
            set_version(current_ver, PROJECT_ROOT)  # else the next --bump would skip a version
        raise

    if args.publish:
        publish_release(target_ver, installer_exe, args.notes_file, PROJECT_ROOT)
    else:
        print("\n[INFO] Build ready. Run with --publish --notes-file <path> to publish to GitHub.")


if __name__ == "__main__":
    main()
