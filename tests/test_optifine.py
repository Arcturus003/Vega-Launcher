import io
import json
import os
import tempfile
import unittest
import zipfile
from unittest import mock

import optifine_installer as of
from installed_mods import read_active_shader, set_active_shader
from runtime_provisioner import RuntimeProvisioner

PAGE = "".join(f'<a href="http://optifine.net/adloadx?f={n}.jar">(Mirror)</a>' for n in (
    "preview_OptiFine_26.2_HD_U_K2_pre5", "preview_OptiFine_26.2_HD_U_K2_pre4", "OptiFine_1.20.1_HD_U_I6",
    "OptiFine_1.20.1_HD_U_I5", "preview_OptiFine_1.12.2_HD_U_G6_pre1", "OptiFine_1.12.2_HD_U_G5", "OptiFine_1.8.0_HD_U_I7"))


def _jar(**files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


class _Response:
    headers: dict = {}

    def __init__(self, body):
        self.body, self.text = body, body if isinstance(body, str) else ""

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        return [self.body]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class PickBuildTests(unittest.TestCase):
    def test_release_wins_over_preview_and_versions_match_exactly(self):
        for mc, want in {"1.20.1": "HD_U_I6", "1.12.2": "HD_U_G5", "26.2": "HD_U_K2_pre5", "1.8": "HD_U_I7"}.items():
            self.assertEqual(of.pick_build(PAGE, mc)[1], want, mc)
        self.assertEqual(of.pick_build(PAGE, "1.20.1", "HD_U_I5")[0], "OptiFine_1.20.1_HD_U_I5.jar")
        self.assertIsNone(of.pick_build(PAGE, "1.20"))


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mc = tmp.name
        self.installed = []

    def _install_version(self, version_id, mc_dir, callback=None):
        self.installed.append(version_id)
        folder = os.path.join(mc_dir, "versions", version_id)
        if "OptiFine" not in version_id:
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, f"{version_id}.json"), "w") as f:
                json.dump({"id": version_id, "minecraftArguments": "--username ${auth_player_name}"}, f)

    def _run(self, jar, mc="1.12.2", name="OptiFine_1.12.2_HD_U_G5.jar", install_version=None):
        def get(url, **_kw):
            if url.endswith("/downloads"):
                return _Response(PAGE)
            return _Response(f"<a href='downloadx?f={name}&x=72ff'>" if "adloadx" in url else jar)
        with mock.patch.object(of.requests, "get", side_effect=get):
            return of.install(mc, self.mc, None, None, None, install_version or self._install_version)

    def test_old_version_is_installed_and_found(self):
        jar = _jar(**{"optifine/OptiFineTweaker.class": "x", "launchwrapper-of.txt": "2.1\n", "launchwrapper-of-2.1.jar": "w"})
        vid = self._run(jar)
        self.assertEqual(vid, "1.12.2-OptiFine_HD_U_G5")
        self.assertEqual(self.installed, ["1.12.2", vid])
        with open(os.path.join(self.mc, "versions", vid, f"{vid}.json")) as f:
            data = json.load(f)
        self.assertEqual(data["minecraftArguments"], "--username ${auth_player_name} --tweakClass optifine.OptiFineTweaker")
        for lib in data["libraries"]:
            self.assertTrue(os.path.isfile(of._library_path(self.mc, lib["name"])), lib)
        self.assertEqual(RuntimeProvisioner(mc_dir=self.mc).find_installed_loader_version("1.12.2", "optifine"), vid)

    def test_failures_leave_no_installed_engine(self):
        def fails_at_the_end(version_id, mc_dir, callback=None):
            self._install_version(version_id, mc_dir)
            if "OptiFine" in version_id:
                raise OSError("offline")
        with self.assertRaises(OSError):
            self._run(_jar(a="b"), install_version=fails_at_the_end)
        with self.assertRaises(RuntimeError):
            self._run(b"<html>blocked</html>")
        with self.assertRaises(RuntimeError):
            self._run(b"", mc="26.4")
        self.assertIsNone(RuntimeProvisioner(mc_dir=self.mc).find_installed_loader_version("1.12.2", "optifine"))


class ShaderTests(unittest.TestCase):
    def test_optifine_profile_ignores_iris_settings(self):
        with tempfile.TemporaryDirectory() as root:
            set_active_shader(root, "Old.zip")  # from an earlier Iris engine
            path = set_active_shader(root, "New.zip", optifine=True)
            self.assertEqual(os.path.basename(path), "optionsshaders.txt")
            self.assertEqual(read_active_shader(root, optifine=True), "New.zip")
            self.assertEqual(read_active_shader(root), "Old.zip")


if __name__ == "__main__":
    unittest.main()
