import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import playit_agent as pa  # noqa: E402

TUNNEL = {"tunnel_type": "minecraft-java", "display_address": "a.tun.ply.gg", "disabled_reason": None,
          "agent_config": {"fields": [{"name": "local_port", "value": "25565"}]}}


class PlayitAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = os.path.join(tmp.name, "playit")

    def test_a_changed_download_is_never_kept(self):
        with mock.patch("playit_agent.requests.get") as get:
            get.return_value.__enter__.return_value.iter_content.return_value = [b"not the checked file"]
            with self.assertRaises(pa.PlayitError):
                pa.download(self.folder)
        self.assertEqual(os.listdir(self.folder), [])

    def test_permission_is_asked_once_per_server(self):
        with mock.patch.object(QMessageBox, "warning", return_value=QMessageBox.Yes) as ask:
            for _ in range(2):
                self.assertTrue(pa.ask_consent(None, self.folder, "srv/A", True))
            self.assertEqual(ask.call_count, 1)
            self.assertIn(pa.open_door_warning(), ask.call_args.args[2])
            ask.return_value = QMessageBox.No
            self.assertFalse(pa.ask_consent(None, self.folder, "srv/B", False))
            self.assertNotIn(pa.open_door_warning(), ask.call_args.args[2])
        self.assertTrue(pa.read_consent(self.folder, "srv/A"))

    def test_revoke_deletes_program_key_and_answers(self):
        pa.write_consent(self.folder, "srv/A", True)
        for path in (pa.exe_path(self.folder), pa.secret_path(self.folder)):
            open(path, "w").close()
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), mock.patch.object(QMessageBox, "information"):
            pa.revoke(None, self.folder)
        self.assertFalse(os.path.exists(self.folder))

    def test_address_belongs_to_the_servers_own_port(self):
        self.assertEqual(pa.find_address({"tunnels": [TUNNEL]}, 25565), "a.tun.ply.gg")
        self.assertEqual(pa.find_address({"tunnels": [TUNNEL]}, 25566), "")
        self.assertEqual(pa.find_address({"tunnels": [{**TUNNEL, "disabled_reason": "x"}]}, 25565), "")

    def test_links_account_creates_one_tunnel_and_stops_with_the_server(self):
        os.makedirs(self.folder)
        with open(pa.secret_path(self.folder), "w") as f:
            f.write("old")  # removed from the account: the launcher must link again
        states, made, too_early = ["WaitingForUserVisit", "UserAccepted"], [], [1, 2]

        def api(path, body, secret=""):
            if path == "/claim/setup":
                return states.pop(0)
            if path == "/claim/exchange":
                return {"secret_key": "new"}
            if secret == "old":
                raise pa.PlayitKeyError("InvalidAgentKey")
            if path == "/tunnels/create":
                if too_early:
                    too_early.pop()
                    raise pa.PlayitError("AgentVersionTooOld")
                made.append(body["origin"]["data"]["local_port"])
                return {}
            return {"agent_id": "id", "pending": [], "tunnels": [TUNNEL] if made else []}

        child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        self.addCleanup(child.kill)
        got, logs = [], []
        thread = pa.PlayitAgentThread(self.folder, 25565)
        thread.address_ready.connect(got.append, Qt.DirectConnection)
        thread.log_ready.connect(logs.append, Qt.DirectConnection)
        real_wait = thread._stop.wait
        with mock.patch("playit_agent.call", api), mock.patch("playit_agent.is_verified", return_value=True), \
             mock.patch("playit_agent.start", return_value=child), mock.patch("playit_agent.webbrowser.open") as browser, \
             mock.patch.object(thread._stop, "wait", lambda t: real_wait(0.02)):
            thread.start()
            deadline = time.monotonic() + 10
            while not got and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertIsNone(child.poll())
            thread.cancel()
            self.assertTrue(thread.wait(10000))
        self.assertEqual((got, made), (["a.tun.ply.gg"], [25565]))
        browser.assert_called_once()
        self.assertEqual(child.poll(), 0)
        self.assertFalse(any("new" in line for line in logs))


if __name__ == "__main__":
    unittest.main()
