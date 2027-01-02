import json
import os
import shutil
import struct
import tempfile
import unittest
import zipfile
from unittest import mock

from backup_manager import BackupManager, CloudUploadResult
from join_pack import JoinPackError, address_warning, build_join_pack, detect_pack_runtime, write_servers_dat
from profile_store import long_path
from server_instance import ServerInstance


def _write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class _FakeCloud:
    def __init__(self, success):
        self.success = success
        self.uploaded = []

    def upload_archive(self, zip_path, on_stage=None, on_progress=None, lang="tr"):
        self.uploaded.append(zip_path)
        return CloudUploadResult(success=self.success, message="" if self.success else " (yerel)")


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.srv = os.path.join(self.tmp.name, "MySrv")
        _write(os.path.join(self.srv, "world", "level.dat"))
        _write(os.path.join(self.srv, "world_nether", "DIM-1", "r.mca"))
        _write(os.path.join(self.srv, "mods", "create.jar"))
        _write(os.path.join(self.srv, "config", "a.toml"))
        _write(os.path.join(self.srv, "server.properties"))
        _write(os.path.join(self.srv, "ops.json"))
        _write(os.path.join(self.srv, "logs", "latest.log"))          # excluded
        _write(os.path.join(self.srv, "libraries", "big.jar"))        # excluded
        _write(os.path.join(self.srv, "server.jar"))                  # excluded

    def tearDown(self):
        self.tmp.cleanup()

    def test_world_name_as_java_rewrites_it_is_backed_up(self):
        for raw, name in ((r"D\u00FCnya", "Dünya"), (r"Benim\!", "Benim!")):
            _write(os.path.join(self.srv, name, "level.dat"))
            _write(os.path.join(self.srv, "server.properties"), f"level-name={raw}\n".encode())
            self.assertIn(os.path.join(name, "level.dat"),
                          [a for _, a in BackupManager.collect_server_backup_files(self.srv)])
            inst = ServerInstance(self.srv)
            inst.write_properties(inst.read_properties())
            self.assertEqual(inst.read_properties().level_name, name)

    def test_kubejs_and_files_older_than_1980_are_backed_up(self):
        script = os.path.join(self.srv, "kubejs", "server_scripts", "a.js")
        _write(script)
        os.utime(script, (0, 0))
        out = os.path.join(self.tmp.name, "b.zip")
        BackupManager.write_zip(BackupManager.collect_server_backup_files(self.srv), out)
        with zipfile.ZipFile(out) as z:
            self.assertIn("kubejs/server_scripts/a.js", z.namelist())

    def test_collect_includes_worlds_content_and_settings_only(self):
        arcnames = sorted(a.replace("\\", "/") for _, a in BackupManager.collect_server_backup_files(self.srv))
        self.assertEqual(arcnames, [
            "config/a.toml", "mods/create.jar", "ops.json", "server.properties",
            "world/level.dat", "world_nether/DIM-1/r.mca",
        ])
        self.assertEqual(BackupManager.collect_server_backup_files(os.path.join(self.tmp.name, "nope")), [])

    def test_every_folder_that_came_from_the_profile_is_backed_up(self):
        client = os.path.join(self.tmp.name, "client")
        _write(os.path.join(client, "mypackdata", "a.txt"))
        self.assertEqual(ServerInstance(self.srv).add_missing_pack_dirs(client), ["mypackdata"])
        _write(os.path.join(self.srv, "logs", "latest.log"))
        arcnames = {a.replace("\\", "/") for _, a in BackupManager.collect_server_backup_files(self.srv)}
        self.assertIn("mypackdata/a.txt", arcnames)
        self.assertNotIn("logs/latest.log", arcnames)

    def test_a_folder_that_cannot_be_read_stops_the_backup(self):
        scandir, locked = os.scandir, os.path.join("world_nether", "DIM-1")

        def refuse(path):
            if str(path).endswith(locked):
                raise PermissionError(13, "denied", path)
            return scandir(path)

        with mock.patch("os.scandir", side_effect=refuse):
            with self.assertRaises(PermissionError):
                BackupManager.create_server_archive(self.srv)
            with self.assertRaises(PermissionError):
                BackupManager.create_world_archive(os.path.join(self.tmp.name, "w"), os.path.join(self.srv, "world_nether"))
            ok, message = BackupManager.run_server_backup(self.srv)[:2]
        self.assertFalse(ok)
        self.assertIn("denied", message)
        self.assertEqual(os.listdir(os.path.join(self.srv, "backups")), [])

    def test_backup_and_restore_use_paths_windows_calls_too_long(self):
        deep = os.path.join("world", *["a_long_folder_name_of_a_data_pack"] * 8, "x.json")
        _write(long_path(os.path.join(self.srv, deep)), b"old")
        files = BackupManager.collect_server_backup_files(self.srv)
        self.assertEqual([p for p, _ in files if p != long_path(p)], [])
        self.assertIn(deep, [a for _, a in files])
        archive = BackupManager.create_server_archive(self.srv)
        _write(long_path(os.path.join(self.srv, deep)), b"new")
        with mock.patch.object(zipfile.ZipFile, "extract", autospec=True, side_effect=zipfile.ZipFile.extract) as extract:
            BackupManager.restore_archive_safely(archive, self.srv)
        self.assertEqual({c.args[2] for c in extract.call_args_list}, {long_path(self.srv)})
        with open(long_path(os.path.join(self.srv, deep)), "rb") as f:
            self.assertEqual(f.read(), b"old")
        shutil.rmtree(long_path(os.path.join(self.srv, "world")))

    def test_collect_includes_custom_level_name_worlds(self):
        with open(os.path.join(self.srv, "server.properties"), "w", encoding="utf-8") as f:
            f.write("level-name=Survival\n")
        _write(os.path.join(self.srv, "Survival", "level.dat"))
        _write(os.path.join(self.srv, "Survival_nether", "DIM-1", "r.mca"))
        _write(os.path.join(self.srv, "SurvivalOther", "x"))  # different name, not a dimension
        arcnames = {a.replace("\\", "/") for _, a in BackupManager.collect_server_backup_files(self.srv)}
        self.assertIn("Survival/level.dat", arcnames)
        self.assertIn("Survival_nether/DIM-1/r.mca", arcnames)
        self.assertNotIn("SurvivalOther/x", arcnames)

    def test_collect_includes_a_world_in_a_subfolder(self):
        _write(os.path.join(self.srv, "saves", "myworld", "level.dat"))
        for level in ("saves/myworld", "./saves/myworld"):
            with open(os.path.join(self.srv, "server.properties"), "w", encoding="utf-8") as f:
                f.write(f"level-name={level}\n")
            arcnames = {a.replace("\\", "/") for _, a in BackupManager.collect_server_backup_files(self.srv)}
            self.assertIn("saves/myworld/level.dat", arcnames)

    def test_drive_asks_for_a_new_sign_in_only_when_google_refuses_the_old_one(self):
        import backup_manager as bm
        from google.auth.exceptions import RefreshError, TransportError
        bm._ensure_google_drive()
        for name, text in (("credentials.json", '{"installed": {}}'), ("token.json", "dpapi:x")):
            _write(os.path.join(self.tmp.name, "drive", name), text.encode())
        folder = os.path.join(self.tmp.name, "drive")
        for error, asks in ((TransportError("offline"), False), (RefreshError("503", retryable=True), False),
                            (RefreshError("invalid_grant"), True)):
            creds = mock.Mock(valid=False, expired=True, refresh_token="r")
            creds.refresh.side_effect = error
            with mock.patch.object(bm, "unprotect_token", return_value="{}"), \
                    mock.patch.object(bm, "needs_rebind_token", return_value=False), \
                    mock.patch.object(bm, "Credentials") as stored, mock.patch.object(bm, "InstalledAppFlow") as flow:
                stored.from_authorized_user_info.return_value = creds
                sign_in = flow.from_client_secrets_file.return_value.run_local_server
                sign_in.side_effect = OSError("closed")
                result = bm.GoogleDriveBackupAdapter(folder, folder).upload_archive("x.zip")
            self.assertFalse(result.success)
            self.assertEqual(sign_in.called, asks, error)
            self.assertEqual("girişi başarısız oldu: closed" in result.message, asks, result.message)

    def test_drive_upload_survives_a_short_connection_loss(self):
        import backup_manager as bm
        bm._ensure_google_drive()
        from googleapiclient.http import HttpRequest
        folder = os.path.join(self.tmp.name, "drive")
        _write(os.path.join(folder, "credentials.json"), b'{"installed": {}}')
        _write(os.path.join(folder, "token.json"), b"dpapi:x")
        archive = os.path.join(folder, "x.zip")
        _write(archive, b"zip")
        import httplib2
        answers = [(httplib2.Response({"status": "200", "location": "https://up"}), b""), ConnectionResetError(),
                   (httplib2.Response({"status": "308"}), b""),  # "how much arrived?"
                   (httplib2.Response({"status": "200"}), b'{"id": "1"}')]
        http = mock.Mock()
        http.request.side_effect = answers

        def create(body, media_body=None, fields=None):
            return HttpRequest(http, lambda _resp, content: content, "https://x", method="POST", body="{}",
                               headers={"content-type": "application/json"}, resumable=media_body)
        service = mock.Mock()
        service.files.return_value.list.return_value.execute.return_value = {"files": [{"id": "f"}]}
        service.files.return_value.create.side_effect = create
        with mock.patch.object(bm, "unprotect_token", return_value="{}"), mock.patch.object(bm, "needs_rebind_token", return_value=False), \
                mock.patch.object(bm, "Credentials"), mock.patch.object(bm, "build", return_value=service), \
                mock.patch.object(bm.time, "sleep"):
            result = bm.GoogleDriveBackupAdapter(folder, folder).upload_archive(archive)
            self.assertTrue(result.success, result)
            self.assertEqual(http.request.call_count, 4)
            http.request.side_effect = ConnectionResetError("gone")  # for good: the upload gives up
            self.assertFalse(bm.GoogleDriveBackupAdapter(folder, folder).upload_archive(archive).success)

    def test_create_server_archive_reports_progress(self):
        progress = []
        path = BackupManager.create_server_archive(self.srv, timestamp="20260101_000000",
                                                   on_progress=progress.append)
        self.assertEqual(os.path.basename(path), "MySrv_20260101_000000.zip")
        self.assertEqual(progress[0], 0)
        self.assertEqual(progress[-1], 50)
        with zipfile.ZipFile(path) as z:
            self.assertEqual(len(z.namelist()), 6)

    def test_run_server_backup_keeps_local_copy_when_upload_fails(self):
        cloud = _FakeCloud(success=False)
        calls = []
        ok, msg = BackupManager.run_server_backup(
            self.srv, delete_local=True, cloud_adapter=cloud,
            before_archive=lambda: calls.append("before"), after_archive=lambda: calls.append("after"))
        self.assertTrue(ok)
        self.assertEqual(calls, ["before", "after"])
        self.assertTrue(os.path.exists(cloud.uploaded[0]))
        self.assertIn("(yerel)", msg)

    def test_run_server_backup_deletes_local_after_upload(self):
        cloud = _FakeCloud(success=True)
        ok, _ = BackupManager.run_server_backup(self.srv, delete_local=True, cloud_adapter=cloud)
        self.assertTrue(ok)
        self.assertFalse(os.path.exists(cloud.uploaded[0]))

    def test_run_server_backup_runs_after_hook_on_failure(self):
        calls = []
        ok, msg = BackupManager.run_server_backup(
            os.path.join(self.tmp.name, "missing", "\0bad"), cloud_adapter=_FakeCloud(True),
            after_archive=lambda: calls.append("after"))
        self.assertFalse(ok)
        self.assertEqual(calls, ["after"])

    def test_backup_takes_plugin_worlds_and_yml_settings(self):
        for rel in ("lobi/level.dat", "lobi/region/r.mca", "logs/latest.log", "bukkit.yml", "purpur.yml"):
            _write(os.path.join(self.srv, *rel.split("/")))
        names = {arc.replace(os.sep, "/") for _, arc in BackupManager.collect_server_backup_files(self.srv)}
        self.assertLessEqual({"lobi/level.dat", "lobi/region/r.mca", "bukkit.yml", "purpur.yml"}, names)
        self.assertNotIn("logs/latest.log", names)

    def test_backup_fails_when_the_server_stops_while_zipping(self):
        from server_content import BackupThread
        from server_process_coordinator import ServerProcessCoordinator
        thread = mock.Mock(is_running=True)
        coord = ServerProcessCoordinator()
        coord.attach_thread(thread)
        thread.send_command.side_effect = lambda c: c.startswith("save-all") and coord.handle_stdout_line("[x/INFO]: Saved the game")
        for stopped in (False, True):
            t = BackupThread(self.srv, server_thread=thread, cloud_adapter=_FakeCloud(True), coordinator=coord)
            got, archived = [], []
            t.backup_finished.connect(lambda ok, msg: got.append(ok))
            t.archive_done.connect(lambda: archived.append(1))
            real = BackupManager.collect_server_backup_files

            def collect(d):
                if stopped:
                    coord.handle_stdout_line("[x/INFO]: Stopping server")
                return real(d)

            with mock.patch.object(BackupManager, "collect_server_backup_files", side_effect=collect):
                t.run()
            self.assertEqual((got, archived), ([not stopped], [1]))
        self.assertEqual(len([f for f in os.listdir(os.path.join(self.srv, "backups")) if not f.endswith(".zip")]), 0)

    def test_restore_blocks_zip_slip(self):
        evil = os.path.join(self.tmp.name, "evil.zip")
        with zipfile.ZipFile(evil, "w") as z:
            z.writestr("../escaped.txt", "pwn")
            z.writestr("world/level.dat", "ok")
        target = os.path.join(self.tmp.name, "restore")
        BackupManager.restore_archive_safely(evil, target)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "escaped.txt")))
        self.assertTrue(os.path.exists(os.path.join(target, "world", "level.dat")))

    def test_restore_replaces_instead_of_mixing(self):
        archive = BackupManager.create_server_archive(self.srv, timestamp="t")
        _write(os.path.join(self.srv, "world", "region", "r.5.5.mca"), b"newer")
        _write(os.path.join(self.srv, "mods", "broken.jar"))
        _write(os.path.join(self.srv, "ops.json"), b"changed")
        BackupManager.restore_archive_safely(archive, self.srv)
        self.assertEqual(os.listdir(os.path.join(self.srv, "mods")), ["create.jar"])
        self.assertEqual(os.listdir(os.path.join(self.srv, "world")), ["level.dat"])
        with open(os.path.join(self.srv, "ops.json"), "rb") as f:
            self.assertEqual(f.read(), b"x")
        self.assertTrue(os.path.exists(os.path.join(self.srv, "server.jar")))  # not in the archive: untouched
        self.assertTrue(os.path.exists(archive))
        self.assertEqual([n for n in os.listdir(self.srv) if n.startswith(".before_restore_")], [])

    def test_restore_skips_backups_entries_and_isolates_rollback_failures(self):
        evil = os.path.join(self.tmp.name, "with_backups.zip")
        _write(os.path.join(self.srv, "backups", "keep.zip"), b"original-backup")
        with zipfile.ZipFile(evil, "w") as z:
            z.writestr("backups/keep.zip", b"overwritten")
            z.writestr("world/level.dat", b"restored")
        BackupManager.restore_archive_safely(evil, self.srv)
        with open(os.path.join(self.srv, "backups", "keep.zip"), "rb") as f:
            self.assertEqual(f.read(), b"original-backup")

        # If one folder fails during rollback (e.g. locked), the other folders are still restored.
        broken = os.path.join(self.tmp.name, "broken.zip")
        with zipfile.ZipFile(broken, "w") as z:
            z.writestr("mods/new.jar", b"new")
            z.writestr("world/level.dat", b"new")
        real_rename = os.rename
        state = {"boom": False}

        def flaky_rename(src, dst):
            if ".before_restore_" in src and dst.endswith("mods") and not state["boom"]:
                state["boom"] = True
                raise PermissionError("locked")
            return real_rename(src, dst)

        with mock.patch("backup_manager.zipfile.ZipFile.extract", side_effect=OSError("disk full")), \
             mock.patch("backup_manager.os.rename", side_effect=flaky_rename), \
             self.assertRaises(OSError):
            BackupManager.restore_archive_safely(broken, self.srv)
        # world was still restored even though mods rollback hit PermissionError
        self.assertTrue(os.path.exists(os.path.join(self.srv, "world", "level.dat")))

    def test_killed_restore_is_undone_at_the_next_start(self):
        archive = os.path.join(self.tmp.name, "b.zip")
        with zipfile.ZipFile(archive, "w") as z:
            for name in ("world/a", "world/b", "newdir/c"):
                z.writestr(name, "backup")
        before = sorted(os.listdir(self.srv))
        real_extract, calls = zipfile.ZipFile.extract, []

        def extract(z, info, path):
            calls.append(info)
            if len(calls) == 3:
                raise SystemExit  # with the rollback switched off this is what a power cut leaves
            return real_extract(z, info, path)
        with mock.patch.object(zipfile.ZipFile, "extract", extract), \
                mock.patch.object(BackupManager, "_undo_restore"), self.assertRaises(SystemExit):
            BackupManager.restore_archive_safely(archive, self.srv)
        _write(os.path.join(self.srv, "newdir", "c"))
        self.assertFalse(os.path.exists(os.path.join(self.srv, "world", "level.dat")))
        BackupManager.recover_interrupted_restores(os.path.dirname(self.srv))
        self.assertEqual(os.listdir(os.path.join(self.srv, "world")), ["level.dat"])
        self.assertEqual(sorted(os.listdir(self.srv)), before)

    def test_recovery_leaves_finished_restores_and_foreign_journals_alone(self):
        archive = os.path.join(self.tmp.name, "b.zip")
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("world/new.dat", "backup")
        with mock.patch("copy_assets.rmtree_readonly", side_effect=OSError("locked")):  # the old files stay behind
            BackupManager.restore_archive_safely(archive, self.srv)
        victim = os.path.join(self.tmp.name, "victim.txt")
        _write(victim)
        _write(os.path.join(self.srv, ".before_restore_x", ".vega_restore.json"), b'["../victim.txt"]')
        BackupManager.recover_interrupted_restores(os.path.dirname(self.srv))
        self.assertEqual(os.listdir(os.path.join(self.srv, "world")), ["new.dat"])
        self.assertTrue(os.path.exists(victim))

    def test_failed_restore_puts_the_old_files_back(self):
        archive = BackupManager.create_server_archive(self.srv, timestamp="t")
        _write(os.path.join(self.srv, "mods", "added.jar"), b"mine")
        with mock.patch.object(zipfile.ZipFile, "extract", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                BackupManager.restore_archive_safely(archive, self.srv)
        self.assertEqual(sorted(os.listdir(os.path.join(self.srv, "mods"))), ["added.jar", "create.jar"])
        self.assertTrue(os.path.exists(os.path.join(self.srv, "world", "level.dat")))
        self.assertEqual([n for n in os.listdir(self.srv) if n.startswith(".before_restore_")], [])

    @unittest.skipUnless(os.name == "nt", "mandatory file locks are a Windows feature")
    def test_running_server_is_detected_and_can_be_backed_up(self):
        import msvcrt
        lock = os.path.join(self.srv, "world", "session.lock")
        _write(lock, b"abc")
        self.assertFalse(ServerInstance(self.srv).is_world_locked())
        with open(lock, "r+b") as held:
            msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 3)  # what Java's FileChannel.tryLock does
            self.assertTrue(ServerInstance(self.srv).is_world_locked())
            path = BackupManager.create_server_archive(self.srv, timestamp="t")
            world = BackupManager.create_world_archive(os.path.join(self.tmp.name, "w"), os.path.join(self.srv, "world"))
            held.seek(0)
            msvcrt.locking(held.fileno(), msvcrt.LK_UNLCK, 3)
        for p in (path, world):
            with zipfile.ZipFile(p) as z:
                self.assertFalse([n for n in z.namelist() if n.endswith("session.lock")])

    @unittest.skipUnless(os.name == "nt", "Windows file locks")
    def test_database_locked_by_a_running_plugin_is_backed_up(self):
        import msvcrt
        db = os.path.join(self.srv, "plugins", "LuckPerms", "luckperms-h2-v2.mv.db")
        _write(db, b"y" * 200_000)
        empty = os.path.join(self.srv, "plugins", "LuckPerms", "db.lock")
        _write(empty, b"")
        with open(db, "r+b") as f, open(empty, "r+b") as lock:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 200_000)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                path = BackupManager.create_server_archive(self.srv)
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 200_000)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(z.read("plugins/LuckPerms/luckperms-h2-v2.mv.db"), b"y" * 200_000)
            self.assertEqual(z.read("plugins/LuckPerms/db.lock"), b"")

    def test_failed_backup_leaves_no_half_zip(self):
        for gone in ("world/region/r.0.0.mca", "world/level.dat", "mods/create.jar"):
            files = [(os.path.join(self.srv, "ops.json"), "ops.json"), (os.path.join(self.srv, "gone"), gone)]
            with self.assertRaises(OSError):
                BackupManager.write_zip(files, os.path.join(self.srv, "backups", "b.zip"))
            self.assertEqual(os.listdir(os.path.join(self.srv, "backups")), [])

    def test_a_temporary_file_deleted_while_zipping_is_left_out(self):
        journal = os.path.join(self.srv, "plugins", "X", "database.db-journal")
        _write(journal)
        real = BackupManager.collect_server_backup_files

        def collect(d):
            files = real(d)
            os.remove(journal)
            return files

        with mock.patch.object(BackupManager, "collect_server_backup_files", side_effect=collect):
            path = BackupManager.create_server_archive(self.srv)
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            self.assertIn("world/level.dat", z.namelist())
            self.assertNotIn("plugins/X/database.db-journal", z.namelist())

    def test_backup_remembers_the_engine_it_was_made_with(self):
        self.assertEqual(BackupManager.backup_engine(BackupManager.create_server_archive(self.srv, timestamp="unknown")), "")
        with zipfile.ZipFile(os.path.join(self.srv, "server.jar"), "w") as z:
            z.writestr("install.properties", "game-version=1.20.1\nfabric-loader-version=0.16.10\n")
        path = BackupManager.create_server_archive(self.srv, timestamp="fabric")
        self.assertEqual(BackupManager.backup_engine(path), "Fabric 1.20.1")
        self.assertEqual(BackupManager.backup_engine(os.path.join(self.srv, "ops.json")), "")

    def test_create_world_archive(self):
        out = BackupManager.create_world_archive(os.path.join(self.tmp.name, "w"), os.path.join(self.srv, "world"))
        with zipfile.ZipFile(out) as z:
            self.assertEqual(z.namelist(), ["level.dat"])
        with self.assertRaises(FileNotFoundError):
            BackupManager.create_world_archive(os.path.join(self.tmp.name, "w2"), os.path.join(self.srv, "nope"))


class _FakeModrinth:
    def __init__(self, url_for_sha512=None, fail=False, client_side=None):
        self.url_for_sha512 = url_for_sha512 or {}
        self.fail = fail
        self.client_side = client_side or {}  # {sha512: client_side}

    def get_versions_by_hashes(self, hashes, algorithm="sha512"):
        if self.fail:
            raise OSError("offline")
        return {h: {"project_id": "p" + h[:6], "files": [{"hashes": {"sha512": h}, "url": u}]}
                for h, u in self.url_for_sha512.items() if h in hashes}

    def get_projects(self, ids):
        return [{"id": "p" + h[:6], "client_side": side} for h, side in self.client_side.items() if "p" + h[:6] in ids]


class JoinPackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.srv = os.path.join(self.tmp.name, "srv")

    def tearDown(self):
        self.tmp.cleanup()

    def _forge_server(self):
        os.makedirs(os.path.join(self.srv, "libraries", "net", "minecraftforge", "forge", "1.20.1-47.4.28"))
        os.makedirs(os.path.join(self.srv, "libraries", "net", "minecraftforge", "forge", "1.20.1-47.2.0"))
        _write(os.path.join(self.srv, "mods", "known.jar"), b"known")
        _write(os.path.join(self.srv, "mods", "custom.jar"), b"custom")
        _write(os.path.join(self.srv, "mods", "notes.txt"), b"skip")

    def test_detect_runtime_forge_picks_newest(self):
        self._forge_server()
        self.assertEqual(detect_pack_runtime(self.srv), ("1.20.1", "forge", "47.4.28"))

    def test_detect_runtime_follows_the_engine_that_starts(self):
        self._forge_server()
        with zipfile.ZipFile(os.path.join(self.srv, "server.jar"), "w") as z:
            z.writestr("install.properties", "fabric-loader-version=0.16.10\ngame-version=1.21.1\n")
        self.assertEqual(detect_pack_runtime(self.srv), ("1.21.1", "fabric-loader", "0.16.10"))
        os.makedirs(os.path.join(self.srv, "libraries", "net", "neoforged", "neoforge", "21.1.9"))
        for folder, want in (("minecraftforge/forge/1.20.1-47.2.0", ("1.20.1", "forge", "47.2.0")),
                             ("neoforged/neoforge/21.1.9", ("1.21.1", "neoforge", "21.1.9"))):
            _write(os.path.join(self.srv, "run.bat"), f"java @user_jvm_args.txt @libraries/net/{folder}/win_args.txt %*".encode())
            self.assertEqual(detect_pack_runtime(self.srv), want)

    def test_old_forge_ignores_the_forge_left_from_before_a_switch(self):
        self._forge_server()  # 1.20.1 libraries
        with zipfile.ZipFile(os.path.join(self.srv, "server.jar"), "w") as z:
            z.writestr("META-INF/MANIFEST.MF", "Main-Class: net.minecraftforge.fml.relauncher.ServerLaunchWrapper\n"
                                               "Class-Path: minecraft_server.1.12.2.jar\n")
        self.assertEqual(detect_pack_runtime(self.srv), ("1.12.2", "forge", None))
        with self.assertRaises(JoinPackError):
            build_join_pack(self.srv, "S", "x", os.path.join(self.tmp.name, "p.mrpack"))
        os.makedirs(os.path.join(self.srv, "libraries", "net", "minecraftforge", "forge", "1.12.2-14.23.5.2859"))
        self.assertEqual(detect_pack_runtime(self.srv), ("1.12.2", "forge", "14.23.5.2859"))

    def test_detect_runtime_mixed_version_names_do_not_crash(self):
        base = os.path.join(self.srv, "libraries", "net", "fabricmc", "fabric-loader")
        for v in ("0.16.10", "0.16.beta", "0.15.11"):
            os.makedirs(os.path.join(base, v))
        os.makedirs(os.path.join(self.srv, "versions", "1.21.1"))
        mc, key, loader = detect_pack_runtime(self.srv)  # used to raise TypeError (int vs str)
        self.assertEqual((mc, key), ("1.21.1", "fabric-loader"))
        self.assertIn(loader, ("0.16.10", "0.16.beta"))

    def test_detect_runtime_vanilla_and_fabric(self):
        os.makedirs(os.path.join(self.srv, "versions", "1.21.4"))
        self.assertEqual(detect_pack_runtime(self.srv), ("1.21.4", None, None))
        os.makedirs(os.path.join(self.srv, "libraries", "net", "fabricmc", "fabric-loader", "0.16.10"))
        self.assertEqual(detect_pack_runtime(self.srv), ("1.21.4", "fabric-loader", "0.16.10"))

    def test_write_servers_dat_nbt_layout(self):
        data = write_servers_dat([("Srv", "a.ply.gg:1")])
        self.assertEqual(data[:3], b"\x0a\x00\x00")
        self.assertIn(b"\x09\x00\x07servers\x0a" + struct.pack(">i", 1), data)
        self.assertIn(b"\x00\x02ip\x00\x0aa.ply.gg:1", data)
        self.assertTrue(data.endswith(b"\x00\x00"))

    def test_join_pack_takes_only_the_client_side_of_kubejs(self):
        self._forge_server()
        for rel in ("startup_scripts/a.js", "server_scripts/b.js", "config/web_server.json"):
            _write(os.path.join(self.srv, "kubejs", *rel.split("/")))
        out = os.path.join(self.tmp.name, "p.mrpack")
        build_join_pack(self.srv, "S", "1.2.3.4", out, transport=mock.Mock(
            get_versions_by_hashes=lambda *a, **k: {}, get_projects=lambda *a: []))
        with zipfile.ZipFile(out) as z:
            self.assertEqual([n for n in z.namelist() if "kubejs" in n], ["overrides/kubejs/startup_scripts/a.js"])

    def test_build_join_pack_links_known_and_bundles_unknown(self):
        import hashlib
        self._forge_server()
        known_sha = hashlib.sha512(b"known").hexdigest()
        out = os.path.join(self.tmp.name, "pack.mrpack")
        res = build_join_pack(self.srv, "Srv", "a.ply.gg:1", out,
                              transport=_FakeModrinth({known_sha: "https://cdn/known.jar"}))
        self.assertEqual((res.linked, res.bundled, res.warning), (1, 1, None))
        with zipfile.ZipFile(out) as z:
            index = json.loads(z.read("modrinth.index.json"))
            names = z.namelist()
        self.assertEqual(index["dependencies"], {"minecraft": "1.20.1", "forge": "47.4.28"})
        self.assertEqual(index["files"][0]["path"], "mods/known.jar")
        self.assertIn("overrides/mods/custom.jar", names)
        self.assertIn("overrides/servers.dat", names)
        self.assertFalse(os.path.exists(out + ".part"))

    def test_build_join_pack_offline_bundles_everything_with_warning(self):
        self._forge_server()
        res = build_join_pack(self.srv, "Srv", "x", os.path.join(self.tmp.name, "p.mrpack"),
                              transport=_FakeModrinth(fail=True))
        self.assertEqual((res.linked, res.bundled), (0, 2))
        self.assertTrue(res.warning)

    def test_server_only_mods_are_left_out_and_guide_is_written(self):
        import hashlib
        self._forge_server()
        _write(os.path.join(self.srv, "mods", "srvonly.jar"), b"srvonly")
        _write(os.path.join(self.srv, "server.properties"), b"online-mode=false\nwhite-list=true\n")
        known, srv = hashlib.sha512(b"known").hexdigest(), hashlib.sha512(b"srvonly").hexdigest()
        out = os.path.join(self.tmp.name, "Srv-join.mrpack")
        res = build_join_pack(self.srv, "Srv", "a.ply.gg:1", out, lang="tr",
                              transport=_FakeModrinth({known: "https://cdn/k.jar", srv: "https://cdn/s.jar"},
                                                      client_side={known: "required", srv: "unsupported"}))
        self.assertEqual((res.linked, res.bundled, res.server_only), (1, 1, ["srvonly.jar"]))
        with zipfile.ZipFile(out) as z:
            index = json.loads(z.read("modrinth.index.json"))
            self.assertNotIn("overrides/mods/srvonly.jar", z.namelist())
        self.assertEqual([f["path"] for f in index["files"]], ["mods/known.jar"])
        self.assertEqual(res.guide_path, os.path.join(self.tmp.name, "Srv-join-KURULUM.txt"))
        with open(res.guide_path, encoding="utf-8-sig") as f:
            guide = f.read()
        for needed in ("a.ply.gg:1", "1.20.1", "Forge 47.4.28", "Zip'ten Kur", "Prism", "Modrinth App",
                       "çevrimdışı", "beyaz liste"):
            self.assertIn(needed, guide)

    def test_projects_lookup_failure_keeps_every_mod(self):
        import hashlib
        self._forge_server()
        known = hashlib.sha512(b"known").hexdigest()
        fake = _FakeModrinth({known: "https://cdn/k.jar"})
        fake.get_projects = lambda ids: (_ for _ in ()).throw(OSError("down"))
        res = build_join_pack(self.srv, "Srv", "a.ply.gg:1", os.path.join(self.tmp.name, "p.mrpack"), transport=fake)
        self.assertEqual((res.linked, res.bundled, res.server_only), (1, 1, []))

    def test_the_files_own_label_decides_the_side(self):
        from join_pack import _client_sides
        fake = type("T", (), {"get_projects": staticmethod(lambda ids: [
            {"id": "create", "environment": ["client_and_server", "server_only_client_optional"]}])})
        self.assertEqual(_client_sides(fake, {"h": {"project_id": "create", "environment": "client_and_server"}}),
                         {"create": "required"})
        for label in ("server_only", "server_only_client_optional", "dedicated_server_only"):  # EasyAuth, BlueMap: the last
            self.assertEqual(_client_sides(fake, {"h": {"project_id": "x", "environment": label}})["x"], "unsupported", label)

    def test_environment_field_marks_server_only(self):
        from join_pack import _client_sides
        fake = type("T", (), {"get_projects": staticmethod(lambda ids: [
            {"id": "a", "client_side": "optional", "environment": ["server_only"]},
            {"id": "b", "client_side": "optional", "environment": ["client_or_server_prefers_both"]}])})
        sides = _client_sides(fake, {"h1": {"project_id": "a"}, "h2": {"project_id": "b"}})
        self.assertEqual(sides, {"a": "unsupported", "b": "optional"})

    def test_year_based_server_version_is_detected(self):
        os.makedirs(os.path.join(self.srv, "versions", "26.1"))
        os.makedirs(os.path.join(self.srv, "libraries", "net", "neoforged", "neoforge", "26.1.0.5"))
        self.assertEqual(detect_pack_runtime(self.srv), ("26.1", "neoforge", "26.1.0.5"))

    def test_address_warnings(self):
        self.assertIsNone(address_warning("abc.ply.gg:25565"))
        self.assertIsNone(address_warning("85.105.1.2"))
        for local in ("localhost", "127.0.0.1:25565", "0.0.0.0", "[::1]:25565"):
            self.assertIn("Playit", address_warning(local, "en"), local)
        self.assertIn("Wi-Fi", address_warning("192.168.1.20:25565", "en"))
        self.assertIn("Tailscale", address_warning("100.72.3.4:25565", "en"))
        self.assertIsNone(address_warning("100.128.0.1"))  # just past the shared range

    def test_build_join_pack_unknown_version_raises(self):
        os.makedirs(self.srv)
        with self.assertRaises(JoinPackError):
            build_join_pack(self.srv, "Srv", "x", os.path.join(self.tmp.name, "p.mrpack"))


if __name__ == "__main__":
    unittest.main()
