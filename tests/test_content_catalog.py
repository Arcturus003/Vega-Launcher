import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from mod_manager import (
    CompatibilityPolicy,
    ContentCatalog,
    TransactionalRollback,
)
import shutil
from unittest.mock import MagicMock
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])


class FakeTransportAdapter:
    """In-memory test adapter satisfying the ContentCatalog transport seam."""
    def __init__(self, versions_by_query=None):
        self.versions_by_query = versions_by_query or {}
        self.calls = []
        self.downloaded = []

    def search_projects(self, query, project_type="mod", index="relevance", limit=12, version=None, loader=None, category=None):
        self.calls.append(("search", query, project_type, version, loader, category))
        return [{"project_id": "p1", "title": "Sodium"}]

    def get_project_details(self, project_id):
        self.calls.append(("details", project_id))
        return {"id": project_id, "title": "Test Project"}

    def get_project_versions(self, project_id, game_version=None, loader=None):
        self.calls.append(("versions", project_id, game_version, loader))
        return self.versions_by_query.get((project_id, game_version, str(loader)), [])

    def get_latest_version_file(self, project_id, game_version=None, loader=None):
        key_loader = tuple(loader) if isinstance(loader, list) else loader
        self.calls.append(("latest_file", project_id, game_version, key_loader))
        return self.versions_by_query.get((project_id, game_version, key_loader))

    def download_file(self, url, dest_path):
        self.downloaded.append((url, dest_path))
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        with open(dest_path, "wb") as f:
            f.write(b"fake-binary-content")
        return True


class FakeLoaderInstallerAdapter:
    """In-memory test adapter at the loader installation seam."""
    def __init__(self):
        self.installed = []

    def install(self, mc_version, loader_name, loader_version, mc_dir, on_progress=None, on_progress_val=None):
        self.installed.append((mc_version, loader_name, loader_version))
        return f"{loader_name}-loader-{loader_version}-{mc_version}"


class TestContentCatalogDeepModule(unittest.TestCase):
    def test_compatibility_policy_strict_mod_requires_both_version_and_loader(self):
        transport = FakeTransportAdapter({
            ("sodium", "1.20.1", "fabric"): {
                "version_id": "v1",
                "filename": "sodium-fabric-1.20.1.jar",
                "url": "https://cdn.modrinth.com/sodium.jar",
            }
        })
        catalog = ContentCatalog(transport=transport, loader_installer=FakeLoaderInstallerAdapter())

        # Missing loader -> strict rejection without network call
        missing_loader_policy = CompatibilityPolicy(content_type="mod", game_version="1.20.1", loader=None)
        self.assertIsNone(catalog.resolve_artifact("sodium", missing_loader_policy))
        self.assertEqual(len(transport.calls), 0)

        # Both present -> resolves
        valid_policy = CompatibilityPolicy(content_type="mod", game_version="1.20.1", loader="fabric")
        art = catalog.resolve_artifact("sodium", valid_policy)
        self.assertIsNotNone(art)
        self.assertEqual(art.filename, "sodium-fabric-1.20.1.jar")

    def test_compatibility_policy_quilt_expands_to_quilt_and_fabric(self):
        transport = FakeTransportAdapter({
            ("mod-x", "1.20.4", ("quilt", "fabric")): {
                "version_id": "vq",
                "filename": "mod-x-quilt.jar",
                "url": "https://cdn.modrinth.com/mod-x.jar",
            }
        })
        catalog = ContentCatalog(transport=transport, loader_installer=FakeLoaderInstallerAdapter())
        policy = CompatibilityPolicy.for_profile(
            {"version": "quilt-loader-0.25.0-1.20.4"}, "mod"
        )
        self.assertEqual(policy.effective_loaders, ("quilt", "fabric"))
        art = catalog.resolve_artifact("mod-x", policy)
        self.assertIsNotNone(art)
        self.assertEqual(art.version_id, "vq")

    def test_compatibility_policy_shader_ignores_loader(self):
        transport = FakeTransportAdapter({
            ("comp-shaders", "1.20.1", None): {
                "version_id": "vs1",
                "filename": "Complementary.zip",
                "url": "https://cdn.modrinth.com/comp.zip",
            }
        })
        catalog = ContentCatalog(transport=transport, loader_installer=FakeLoaderInstallerAdapter())
        policy = CompatibilityPolicy.for_profile(
            {"version": "fabric-loader-0.15.7-1.20.1", "loader": "fabric"}, "shader"
        )
        self.assertEqual(policy.effective_loaders, ())
        with tempfile.TemporaryDirectory() as tmpdir:
            res = catalog.install_artifact(tmpdir, policy, project_id="comp-shaders")
            self.assertTrue(res.ok)
            self.assertTrue(os.path.exists(os.path.join(tmpdir, "shaderpacks", "Complementary.zip")))

            # Second install without overwrite detects existing file
            res_dup = catalog.install_artifact(tmpdir, policy, project_id="comp-shaders", overwrite=False)
            self.assertFalse(res_dup.ok)
            self.assertTrue(res_dup.already_exists)

    def test_modpack_update_policy_falls_back_to_loader_only(self):
        transport = FakeTransportAdapter({
            # No match for (1.20.1, fabric), but match for (None, fabric) when modpack upgrades MC version
            ("fabulously-optimized", None, "fabric"): {
                "version_id": "v_new_mc",
                "filename": "FO-1.20.4.mrpack",
                "url": "https://cdn.modrinth.com/fo.mrpack",
            }
        })
        catalog = ContentCatalog(transport=transport, loader_installer=FakeLoaderInstallerAdapter())
        profiles = {
            "prof1": {
                "project_id": "fabulously-optimized",
                "version_id": "v_old",
                "version": "fabric-loader-0.15.0-1.20.1",
                "loader": "fabric",
            }
        }
        updates = catalog.check_updates(profiles)
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0][0], "prof1")
        self.assertEqual(updates[0][1].version_id, "v_new_mc")

    def test_transactional_rollback_restores_on_modpack_failure_and_commits_on_success(self):
        loader_adapter = FakeLoaderInstallerAdapter()
        catalog = ContentCatalog(
            transport=FakeTransportAdapter(),
            loader_installer=loader_adapter,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            profile_dir = Path(tmpdir) / "profile"
            mods_dir = profile_dir / "mods"
            config_dir = profile_dir / "config"
            mods_dir.mkdir(parents=True)
            config_dir.mkdir(parents=True)
            (mods_dir / "old_mod.jar").write_text("old-mod", encoding="utf-8")
            (config_dir / "old_cfg.toml").write_text("old-cfg", encoding="utf-8")

            # 1. Corrupt archive update -> must roll back mods/ and config/ automatically
            corrupt_zip = Path(tmpdir) / "corrupt.mrpack"
            with zipfile.ZipFile(corrupt_zip, "w") as zf:
                zf.writestr("dummy.txt", "no index json here")

            fail_res = catalog.install_modpack(
                profile_dir, str(corrupt_zip), is_local=True, is_update=True
            )
            self.assertFalse(fail_res.ok)
            self.assertTrue(fail_res.rolled_back)
            self.assertTrue((mods_dir / "old_mod.jar").exists())
            self.assertTrue((config_dir / "old_cfg.toml").exists())
            self.assertFalse((profile_dir / "mods.old_bak").exists())

            # 2. Valid .mrpack update -> installs new overrides, invokes loader adapter, purges .old_bak
            valid_zip = Path(tmpdir) / "valid.mrpack"
            index_data = {
                "dependencies": {"minecraft": "1.20.1", "fabric-loader": "0.15.11"},
                "files": [],
            }
            with zipfile.ZipFile(valid_zip, "w") as zf:
                zf.writestr("modrinth.index.json", json.dumps(index_data))
                zf.writestr("overrides/config/new_cfg.toml", "new-cfg")

            ok_res = catalog.install_modpack(
                profile_dir, str(valid_zip), is_local=True, is_update=True
            )
            self.assertTrue(ok_res.ok)
            self.assertEqual(ok_res.version_id, "fabric-loader-0.15.11-1.20.1")
            self.assertEqual(loader_adapter.installed, [("1.20.1", "fabric", "0.15.11")])
            self.assertTrue((profile_dir / "config" / "new_cfg.toml").exists())
            self.assertFalse((profile_dir / "mods.old_bak").exists())
            self.assertFalse((profile_dir / "config.old_bak").exists())

    def test_catalog_task_runner_async(self):
        import sys
        from PySide6.QtCore import QCoreApplication
        app = QCoreApplication.instance() or QCoreApplication(sys.argv)
        results = []
        catalog = ContentCatalog(transport=FakeTransportAdapter())
        runner = catalog.run_async(lambda: "computed_val", on_success=lambda r: results.append(r))
        self.assertIn(runner, catalog._active_runners)
        runner.wait(2000)
        app.processEvents()
        self.assertEqual(results, ["computed_val"])
        self.assertNotIn(runner, catalog._active_runners)

    def test_extract_zip_safely(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            zip_path = os.path.join(tmpdir, "test.zip")
            out_dir = os.path.join(tmpdir, "out")
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("normal.pak", b"pak-content")
                zf.writestr("sub/nested.pak", b"nested-pak")
                zf.writestr("other.txt", b"text-content")
                zf.writestr("../evil.txt", b"evil-content")

            # Test flatten with .pak filter
            extracted = ContentCatalog.extract_zip_safely(
                zip_path,
                out_dir,
                pattern=lambda fn: fn.lower().endswith(".pak"),
                flatten=True,
            )
            self.assertIn("normal.pak", extracted)
            self.assertIn("nested.pak", extracted)
            self.assertNotIn("other.txt", extracted)
            self.assertNotIn("../evil.txt", extracted)
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "normal.pak")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "nested.pak")))
            self.assertFalse(os.path.isfile(os.path.join(tmpdir, "evil.txt")))


class TestContentCatalogModpackLoaders(unittest.TestCase):
    def test_curseforge_modpack_loader_neoforge_and_quilt(self):
        """Verify CurseForge modpack installer dispatches to loader_installer for neoforge and quilt."""
        import tempfile
        import zipfile
        import json
        from mod_manager import ContentCatalog

        tmp_dir = tempfile.mkdtemp()
        try:
            mock_installer = MagicMock()
            mock_installer.install.return_value = "neoforge-21.1.65"
            catalog = ContentCatalog(mc_dir=tmp_dir, loader_installer=mock_installer)

            # Test NeoForge CurseForge zip
            neo_zip = os.path.join(tmp_dir, "test_neo.zip")
            with zipfile.ZipFile(neo_zip, "w") as zf:
                zf.writestr("manifest.json", json.dumps({
                    "minecraft": {
                        "version": "1.21.1",
                        "modLoaders": [{"id": "neoforge-21.1.65", "primary": True}]
                    },
                    "files": []
                }))

            prof_dir = os.path.join(tmp_dir, "test_profile")
            os.makedirs(prof_dir, exist_ok=True)
            res = catalog.install_modpack(prof_dir, neo_zip, is_local=True)
            self.assertTrue(res.ok)
            mock_installer.install.assert_called_with("1.21.1", "neoforge", "21.1.65", tmp_dir, on_progress=unittest.mock.ANY, on_progress_val=unittest.mock.ANY)

            # Test Quilt CurseForge zip
            mock_installer.reset_mock()
            mock_installer.install.return_value = "quilt-0.25.0"
            quilt_zip = os.path.join(tmp_dir, "test_quilt.zip")
            with zipfile.ZipFile(quilt_zip, "w") as zf:
                zf.writestr("manifest.json", json.dumps({
                    "minecraft": {
                        "version": "1.20.1",
                        "modLoaders": [{"id": "quilt-0.25.0", "primary": True}]
                    },
                    "files": []
                }))
            res_q = catalog.install_modpack(prof_dir, quilt_zip, is_local=True)
            self.assertTrue(res_q.ok)
            mock_installer.install.assert_called_with("1.20.1", "quilt", "0.25.0", tmp_dir, on_progress=unittest.mock.ANY, on_progress_val=unittest.mock.ANY)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_modpack_installer_empty_loader_version_fallback(self):
        """Verify CurseForge modpack with empty loader version (e.g. 'fabric-') defaults to latest loader."""
        import tempfile
        import zipfile
        import json
        from mod_manager import ContentCatalog

        tmp_dir = tempfile.mkdtemp()
        try:
            mock_installer = MagicMock()
            mock_installer.install.return_value = "fabric-loader-0.16.0-1.20.1"
            catalog = ContentCatalog(mc_dir=tmp_dir, loader_installer=mock_installer)

            pack_zip = os.path.join(tmp_dir, "test_empty_loader.zip")
            with zipfile.ZipFile(pack_zip, "w") as zf:
                zf.writestr("manifest.json", json.dumps({
                    "minecraft": {
                        "version": "1.20.1",
                        "modLoaders": [{"id": "fabric-", "primary": True}]
                    },
                    "files": []
                }))

            prof_dir = os.path.join(tmp_dir, "test_profile")
            os.makedirs(prof_dir, exist_ok=True)
            res = catalog.install_modpack(prof_dir, pack_zip, is_local=True)
            self.assertTrue(res.ok)
            # Empty version after 'fabric-' should be converted to None (not empty string)
            mock_installer.install.assert_called_with("1.20.1", "fabric", None, tmp_dir, on_progress=unittest.mock.ANY, on_progress_val=unittest.mock.ANY)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_modrinth_archive_download_allows_redirects_and_verifies_hash(self):
        import hashlib
        import tempfile
        from mod_manager import ContentCatalog

        payload = b"PK\x03\x04fakejarbytes"
        good_sha1 = hashlib.sha1(payload).hexdigest()

        class _FakeResp:
            def __init__(self, data):
                self._data = data
                self.url = "https://cdn.modrinth.com/mod.jar"
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def raise_for_status(self): pass
            def iter_content(self, chunk_size=65536):
                yield self._data

        with tempfile.TemporaryDirectory() as tmp:
            seen_kwargs = []
            def _fake_get(url, **kwargs):
                seen_kwargs.append(kwargs)
                return _FakeResp(payload)

            with unittest.mock.patch("mod_manager.requests.get", side_effect=_fake_get):
                failed_ok = ContentCatalog._download_archive_entries(
                    [{"path": "mods/ok.jar", "downloads": ["https://cdn.modrinth.com/ok.jar"], "hashes": {"sha1": good_sha1}}],
                    False, os.path.realpath(tmp), lambda s: None, lambda c, t: None, lambda: False, "Cancelled", "en"
                )
                failed_bad = ContentCatalog._download_archive_entries(
                    [{"path": "mods/bad.jar", "downloads": ["https://cdn.modrinth.com/bad.jar"], "hashes": {"sha1": "0" * 40}}],
                    False, os.path.realpath(tmp), lambda s: None, lambda c, t: None, lambda: False, "Cancelled", "en"
                )

            self.assertEqual(failed_ok, [])
            self.assertEqual(len(failed_bad), 1)
            self.assertTrue(seen_kwargs[0].get("allow_redirects"))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "mods", "ok.jar")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "mods", "bad.jar")))

    def test_archive_download_path_check_ignores_extended_length_realpath(self):
        # Parallel downloads made os.path.realpath return extended-length ("\\?\") paths, which failed the containment check.
        import tempfile
        from mod_manager import ContentCatalog

        class _FakeResp:
            url = "https://cdn.modrinth.com/x.jar"
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def raise_for_status(self): pass
            def iter_content(self, chunk_size=65536):
                yield b"PK"

        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.realpath(tmp)
            files = [{"path": f"mods/m{i}.jar", "downloads": ["https://cdn.modrinth.com/x.jar"]} for i in range(20)]
            extended = lambda p, *a, **k: "\\\\?\\" + os.path.abspath(p)
            with unittest.mock.patch("mod_manager.requests.get", return_value=_FakeResp()), \
                 unittest.mock.patch("mod_manager.os.path.realpath", side_effect=extended):
                failed = ContentCatalog._download_archive_entries(
                    files, False, base, lambda s: None, lambda c, t: None, lambda: False, "Cancelled", "en"
                )
            self.assertEqual(failed, [])
            self.assertEqual(len(os.listdir(os.path.join(tmp, "mods"))), 20)

    def test_server_plugin_download_asks_for_server_loaders(self):
        # Unfiltered lookups picked proxy builds such as LuckPerms-Velocity for Purpur servers.
        from mod_manager import ModrinthDownloadThread
        catalog = unittest.mock.MagicMock()
        catalog.transport.get_latest_version_file.return_value = {"url": "https://x/LP-Bukkit.jar", "filename": "LP-Bukkit.jar"}
        catalog.install_artifact.return_value = unittest.mock.MagicMock(ok=True, message="ok")
        t = ModrinthDownloadThread("luckperms", "srv", "plugin", game_version="1.20.1", catalog=catalog)
        t.run()
        loader = catalog.transport.get_latest_version_file.call_args.kwargs["loader"]
        self.assertIn("paper", loader)
        self.assertNotIn("velocity", loader)
        self.assertEqual(catalog.install_artifact.call_args.kwargs["explicit_filename"], "LP-Bukkit.jar")


if __name__ == "__main__":
    unittest.main()
