import os
import re
import shutil
import stat
import sys
from importlib import metadata


def _handle_remove_readonly(func, path, exc_info=None):
    """Clear read-only bit on Windows files/dirs before retrying removal."""
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass
    func(path)


def rmtree_readonly(path):
    """Remove a directory tree even if subdirectories/files are marked read-only."""
    if not os.path.exists(path):
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_handle_remove_readonly)
    else:
        shutil.rmtree(path, onerror=_handle_remove_readonly)


def clear_readonly(root):
    """Strip read-only attribute from a copied file or directory tree."""
    if not os.path.exists(root):
        return
    if os.path.isfile(root):
        os.chmod(root, os.stat(root).st_mode | stat.S_IWRITE)
        return
    for dirpath, dirnames, filenames in os.walk(root):
        for name in filenames:
            p = os.path.join(dirpath, name)
            os.chmod(p, os.stat(p).st_mode | stat.S_IWRITE)
        for name in dirnames:
            p = os.path.join(dirpath, name)
            os.chmod(p, os.stat(p).st_mode | stat.S_IWRITE)
        os.chmod(dirpath, os.stat(dirpath).st_mode | stat.S_IWRITE)


BUNDLED_ITEMS = ("style.qss", "bg.jpg", "vega_icon.ico", "assets", "credentials.json", "curseforge_key.txt",
                 "THIRD_PARTY_NOTICES.txt", "licenses")


def copy_python_licenses(dest_dir, src_dir):
    """Licence texts of Python and of every installed package the launcher needs (requirements.txt and what those need)."""
    with open(os.path.join(src_dir, "requirements.txt"), encoding="utf-8") as f:
        todo = [line for line in f.read().splitlines() if line.strip() and not line.startswith("#")]
    seen = set()
    while todo:
        req = todo.pop()
        if "extra ==" in req:
            continue
        name = re.match(r"[A-Za-z0-9._-]+", req.strip()).group().lower().replace("_", "-")
        if name in seen:
            continue
        seen.add(name)
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue  # needed only on another system or Python version
        todo += dist.requires or []
        for f in dist.files or ():
            if ".dist-info" in str(f) and re.match(r"(licen[sc]e|copying|notice|authors)", f.name, re.I):
                target = os.path.join(dest_dir, name, *f.parts[1:])
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copyfile(f.locate(), target)
    python_license = os.path.join(sys.base_prefix, "LICENSE.txt")
    if os.path.exists(python_license):
        os.makedirs(dest_dir, exist_ok=True)
        shutil.copyfile(python_license, os.path.join(dest_dir, "PYTHON-LICENSE.txt"))


def copy_assets(src_dir=None):
    src_dir = os.path.abspath(src_dir or os.getcwd())
    dest_root = os.path.join(src_dir, "build_out", "main")
    dest_internal = os.path.join(src_dir, "build_out", "main", "_internal")
    # Static UI/media assets live once at the exe root (all resolvers check exe_dir first);
    # runtime secrets (tiny) are mirrored to _internal as well for modules using __file__ paths.
    targets = [
        (dest_root, BUNDLED_ITEMS),
        (dest_internal, ("credentials.json", "curseforge_key.txt")),
    ]

    for dest_dir, items in targets:
        os.makedirs(dest_dir, exist_ok=True)
        for item in items:
            s = os.path.join(src_dir, item)
            d = os.path.join(dest_dir, item)
            if not os.path.exists(s):
                continue
            if os.path.isdir(s):
                rmtree_readonly(d)
                shutil.copytree(s, d, ignore=shutil.ignore_patterns("screenshots", "social_preview.png"))  # only for GitHub
                clear_readonly(d)
            else:
                if os.path.exists(d):
                    os.chmod(d, stat.S_IWRITE | stat.S_IREAD)
                shutil.copy2(s, d)
                clear_readonly(d)

    icon = os.path.join(src_dir, "vega_icon.ico")
    if os.path.exists(icon):
        # profile shortcuts made by 3.2.1 and older point to this file name
        os.makedirs(os.path.join(dest_root, "assets"), exist_ok=True)
        shutil.copyfile(icon, os.path.join(dest_root, "assets", "ender_pearl.ico"))

    if os.path.exists(os.path.join(src_dir, "requirements.txt")):
        copy_python_licenses(os.path.join(dest_root, "licenses", "python"), src_dir)


if __name__ == "__main__":
    copy_assets()
    print("Assets copied successfully to both dirs!")
