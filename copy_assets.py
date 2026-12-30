import os
import shutil
import stat
import sys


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


BUNDLED_ITEMS = ("style.qss", "bg.jpg", "enderman_icon.ico", "assets", "credentials.json", "curseforge_key.txt")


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
                shutil.copytree(s, d)
                clear_readonly(d)
            else:
                if os.path.exists(d):
                    os.chmod(d, stat.S_IWRITE | stat.S_IREAD)
                shutil.copy2(s, d)
                clear_readonly(d)


if __name__ == "__main__":
    copy_assets()
    print("Assets copied successfully to both dirs!")
