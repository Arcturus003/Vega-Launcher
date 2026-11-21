import os
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sound_manager import SoundManager, SOUND_VERSION
from mod_manager import ModrinthAPI
from PySide6.QtCore import QUrl


class TestAuditFixesV4(unittest.TestCase):
    def test_sound_version_file_and_cache_invalidation(self):
        """Verifies that .sound_version is written and stale assets trigger regeneration."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            # Create a stale .sound_version file with version 1
            version_file = os.path.join(tmp_dir, ".sound_version")
            with open(version_file, "w", encoding="utf-8") as f:
                f.write("1")

            # Initialize a new SoundManager with tmp_dir
            mgr = SoundManager(sounds_dir=tmp_dir)
            self.assertTrue(os.path.exists(version_file))
            with open(version_file, "r", encoding="utf-8") as f:
                current_ver = f.read().strip()
            self.assertEqual(current_ver, str(SOUND_VERSION))

            # Verify all expected wav files were generated
            for sname in ["click.wav", "launch.wav", "levelup.wav", "error.wav", "door_open.wav", "door_close.wav"]:
                fpath = os.path.join(tmp_dir, sname)
                self.assertTrue(os.path.exists(fpath))
                self.assertGreater(os.path.getsize(fpath), 0)

            # Release file handles held by QSoundEffect
            for eff in mgr._effects.values():
                eff.setSource(QUrl())
            for v in mgr._click_voices:
                v.setSource(QUrl())
            mgr._effects.clear()
            mgr._click_voices.clear()

    def test_installer_backend_passes_loader_version(self):
        """Modpacks pin a loader version; the backend must hand it to minecraft_launcher_lib unchanged."""
        import minecraft_launcher_lib
        from runtime_provisioner import DefaultClientInstallerBackend
        backend = DefaultClientInstallerBackend()
        with tempfile.TemporaryDirectory() as mc_dir, \
                patch.object(minecraft_launcher_lib.fabric, "install_fabric") as fabric, \
                patch.object(minecraft_launcher_lib.quilt, "install_quilt") as quilt:
            self.assertEqual(backend.install_fabric("1.20.1", mc_dir, loader_version="0.15.7"),
                             "fabric-loader-0.15.7-1.20.1")
            self.assertEqual(backend.install_quilt("1.20.1", mc_dir, loader_version="0.24.0"),
                             "quilt-loader-0.24.0-1.20.1")
        self.assertEqual(fabric.call_args.kwargs["loader_version"], "0.15.7")
        self.assertEqual(quilt.call_args.kwargs["loader_version"], "0.24.0")


if __name__ == "__main__":
    unittest.main()
