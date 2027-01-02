import unittest
from unittest import mock

from server_console_parser import ServerConsoleParser
from server_process_coordinator import ServerProcessCoordinator, ServerState


def _types(events):
    return [e.event_type for e in events]


class ConsoleParserTests(unittest.TestCase):
    def setUp(self):
        self.p = ServerConsoleParser(max_history=3)

    def test_classify_log_level(self):
        cases = {
            "[main/ERROR] boom": "ERROR",
            "[main/FATAL] x": "ERROR",
            "java.lang.NullPointerException": "ERROR",
            "[HATA] bir şey": "ERROR",
            "[Server/WARN] slow": "WARN",
            "[UYARI] Sunucu beklenmedik şekilde çöktü!": "WARN",
            "[Server/INFO] hi": "INFO",
            "[BİLGİ] Sunucu kapandı.": "INFO",
            "<Steve> hello": "NORMAL",
        }
        for text, level in cases.items():
            self.assertEqual(ServerConsoleParser.classify_log_level(text), level, text)

    def test_errors_are_red(self):
        self.assertEqual(ServerConsoleParser.line_color("[ERROR] x"), "#EF4444")

    def test_lifecycle_events(self):
        self.assertEqual(_types(self.p.feed_line('[Server/INFO]: Done (12.3s)! For help, type "help"')), ["online"])
        self.assertEqual(_types(self.p.feed_line("[Server/INFO]: Stopping the server")), ["stopping"])

    def test_player_join_and_leave(self):
        ev = self.p.feed_line("[12:00:00] [Server thread/INFO]: Steve_01 joined the game")
        self.assertEqual((ev[0].event_type, ev[0].data), ("player_joined", "Steve_01"))
        ev = self.p.feed_line("[12:00:05] [Server thread/INFO]: Steve_01 left the game")
        self.assertEqual((ev[0].event_type, ev[0].data), ("player_left", "Steve_01"))

    def test_renamed_player_join_is_seen(self):
        ev = ServerConsoleParser().feed_line("[12:00:00] [Server thread/INFO]: Bob (formerly known as Rob) joined the game")
        self.assertEqual([(e.event_type, e.data) for e in ev], [("player_joined", "Bob")])

    def test_tunnel_address(self):
        ev = self.p.feed_line("[e4mc/INFO]: Domain assigned: cool-fox.gl.joinmc.link")
        self.assertIn(("tunnel_detected", "cool-fox.gl.joinmc.link"), [(e.event_type, e.data) for e in ev])

    def test_players_cannot_fake_server_messages(self):
        self.p.feed_line("[12:00:00] [Server thread/INFO]: Bob_1 joined the game")
        for said in ("Stopping server", "All dimensions are saved", "join evil-1.ply.gg", "Done (1s)!"):
            for line in (f"[12:00:01] [Server thread/INFO]: <Bob_1> {said}",
                         f"[12:00:01 INFO]: Bob_1: {said}",  # chat plugin format
                         f"[12:00:01] [Server thread/INFO]: * Bob_1 {said}",
                         f"[12:00:01 INFO]: Bob_1 issued server command: /msg Al {said}"):
                self.assertEqual(self.p.feed_line(line), [], line)
                self.assertTrue(self.p.is_player_text(line), line)
        for real in ("[12:00:02] [Server thread/INFO]: Stopping server", "[12:00:02 INFO]: Stopping the server",
                     "[12:00:02] [Server thread/INFO]: [Bob_1: Stopping the server]",
                     "[12:00:02] [Server thread/INFO] (Minecraft) Stopping server",
                     "[12:00:02] [Server thread/INFO] [minecraft/MinecraftServer]: Stopping server"):
            self.assertEqual(_types(self.p.feed_line(real)), ["stopping"], real)

    def test_a_player_named_like_a_save_line_does_not_hide_it(self):
        for name in ("All", "Saved"):
            self.p.feed_line(f"[12:00:00] [Server thread/INFO]: {name} joined the game")
        for prefix in ("[12:00:01] [Server thread/INFO]: ", "[12:00:01 INFO]: ", "[12:00:01] [Server thread/INFO] [minecraft/MinecraftServer]: "):
            for saved in ("Saved the game", "ThreadedAnvilChunkStorage: All dimensions are saved"):
                self.assertFalse(self.p.is_player_text(prefix + saved))
                for said in (f"[All] {saved}", f"[All]: {saved}", f"<All> {saved}", f"All: {saved}", f"[All] x]: {saved}", f"{saved} All"):
                    self.assertTrue(self.p.is_player_text(prefix + said), said)

    def test_playit_claim_url_emitted_once_and_chat_ignored(self):
        line = "[playit_companion/]: Visit https://playit.gg/claim/abc-123 to link"
        self.assertEqual(_types(self.p.feed_line(line)), ["claim_url"])
        self.assertEqual(self.p.feed_line(line), [])
        chat = "[Server/INFO]: <Griefer> [playit/] https://playit.gg/claim/evil-1"
        self.assertEqual(self.p.feed_line(chat), [])

    def test_fatal_start_failure_detected(self):
        line = "[13Dec2026 15:06:46.072] [main/ERROR] [net.minecraft.server.Main/FATAL]: Failed to start the minecraft server"
        self.assertIn("start_failed", _types(self.p.feed_line(line)))
        self.assertIn("start_failed", _types(self.p.feed_line("[15:06:46] [main/ERROR] [minecraft/Main]: Failed to start the minecraft server")))
        self.assertNotIn("start_failed", _types(self.p.feed_line("[Server thread/INFO]: <Bob> Failed to start the minecraft server")))
        for saved in ("[19:34:29] [Server thread/ERROR] [minecraft/MinecraftServer]: This crash report has been saved to: C:\\a.txt",
                      "[19:30:20] [Server thread/ERROR]: This crash report has been saved to: C:\\a.txt"):
            self.p.reset()
            self.assertIn("start_failed", _types(self.p.feed_line(saved)))
            self.p.feed_line("[Server thread/INFO]: Done (1s)! For help")
            self.assertNotIn("start_failed", _types(self.p.feed_line(saved)))  # its world may still be saving
        self.assertNotIn("start_failed", _types(self.p.feed_line("[Server thread/INFO]: [Bob] Failed to start the minecraft server")))

    def test_chat_cannot_fake_a_failed_start_or_a_join(self):
        self.p.feed_line("[12:00:00] [Server thread/INFO]: Bob_1 joined the game")
        for chat in ("[12:00:01] [Server thread/INFO]: <Bob_1> x]: ", "[12:00:01 INFO]: Bob_1: x]: "):
            for said in ("Failed to start the minecraft server", "Incompatible mods found!",
                         "Saved joined the game", "Bob_1 left the game"):
                self.assertEqual(self.p.feed_line(chat + said), [], chat + said)
        self.assertFalse(self.p.is_player_text("[12:00:02] [Server thread/INFO]: Saved the game"))
        for real, kind in (("Bob_1 left the game", "player_left"), ("Bob_1 (formerly known as Al) joined the game", "player_joined")):
            self.assertEqual(_types(self.p.feed_line(f"[12:00:03] [Server thread/INFO] [minecraft/MinecraftServer]: {real}")), [kind])

    def test_failed_start_names_the_mods_to_blame(self):
        for line in ("[main/ERROR]: Incompatible mods found!",
                     "- Mod 'Cull Less Leaves' (cull-less-leaves) 1.4.2 requires any version before 0.6 of sodium, which is missing!",
                     "Suppressed: net.minecraftforge.fml.ModLoadingException: Dawn of the Flood (dotf) encountered an error during the common_setup event phase",
                     "Suppressed: net.minecraftforge.fml.ModLoadingException: Dawn of the Flood (dotf) encountered an error during the common_setup event phase"):
            self.p.feed_line(line)
        self.assertEqual(self.p.failing_mods(), ["Cull Less Leaves", "Dawn of the Flood"])

    def test_outdated_loader_and_neoforge_requires(self):
        p = ServerConsoleParser()
        p.feed_line("[20:33:09] [main/FATAL] [ne.ne.fm.ModLoader/CORE]: Error during pre-loading phase: Mod createdeco requires neoforge 21.1.268 or above")
        p.feed_line("Currently, neoforge is 21.1.267")
        self.assertEqual(p.outdated_loader(), ("NeoForge", "createdeco", "21.1.268 or above"))
        self.assertEqual(p.failing_mods(), [])

        p2 = ServerConsoleParser()
        p2.feed_line("Error during pre-loading phase: Mod createdeco requires create 6.0.7 or above")
        self.assertIsNone(p2.outdated_loader())
        self.assertEqual(p2.failing_mods(), ["createdeco"])

        p3 = ServerConsoleParser()
        p3.feed_line("- Mod 'Sodium' (sodium) 0.6 requires version 0.16.0 or later of fabricloader, which is missing!")
        self.assertEqual(p3.outdated_loader(), ("Fabric", "Sodium", "version 0.16.0 or later"))

    def test_fabric_playit_claim_logged_by_timer_thread(self):
        line = "[14:56:31] [Timer-1/INFO]: https://playit.gg/claim/6d6xhx"
        self.assertEqual([e.data for e in self.p.feed_line(line)], ["https://playit.gg/claim/6d6xhx"])
        said = "[14:57:00] [Server thread/INFO]: [Griefer] https://playit.gg/claim/evil-2"
        self.assertNotIn("claim_url", _types(self.p.feed_line(said)))

    def test_playit_ip_deduplicated(self):
        line = "[playit_companion/]: tunnel ready at fox-cat.ply.gg:12345"
        ips = [e.data for e in self.p.feed_line(line) if e.event_type == "playit_ip"]
        self.assertEqual(ips, ["fox-cat.ply.gg:12345"])
        self.assertFalse([e for e in self.p.feed_line(line) if e.event_type == "playit_ip"])

    def test_history_is_capped_and_blank_lines_skipped(self):
        for i in range(5):
            self.p.feed_line(f"line {i}")
        self.assertEqual(self.p.feed_line("   "), [])
        self.assertEqual(self.p.history, ["line 2", "line 3", "line 4"])
        snapshot = self.p.history
        self.p.max_history = 2
        self.p.feed_line("line 5")
        self.assertEqual(self.p.history, ["line 4", "line 5"])
        self.assertEqual(snapshot, ["line 2", "line 3", "line 4"])
        self.p.reset()
        self.assertEqual(self.p.history, [])


class _FakeThread:
    def __init__(self):
        self.is_running = True
        self.commands = []
        self.stopped = False
        self.killed = False

    def send_command(self, cmd):
        self.commands.append(cmd)

    def stop_server(self):
        self.stopped = True

    def kill_process_tree(self):
        self.killed = True
        self.is_running = False


class ProcessCoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.c = ServerProcessCoordinator()
        self.t = _FakeThread()

    def test_state_machine_through_clean_stop(self):
        self.c.attach_thread(self.t)
        self.assertEqual(self.c.state, ServerState.STARTING)
        self.c.handle_stdout_line('Done (3.2s)! For help, type "help"')
        self.assertEqual(self.c.state, ServerState.RUNNING)
        self.c.stop()
        self.assertTrue(self.t.stopped)
        self.assertEqual(self.c.state, ServerState.STOPPING)
        self.c.on_process_exited(0)
        self.assertEqual(self.c.state, ServerState.STOPPED)

    def test_nonzero_exit_without_stop_is_crash(self):
        self.c.attach_thread(self.t)
        self.c.on_process_exited(1)
        self.assertEqual(self.c.state, ServerState.CRASHED)
        self.assertFalse(self.c.is_running())

    def test_send_command_requires_running_and_text(self):
        self.assertFalse(self.c.send_command("say hi"))
        self.c.attach_thread(self.t)
        self.assertFalse(self.c.send_command("   "))
        self.assertTrue(self.c.send_command("  say hi "))
        self.assertEqual(self.t.commands, ["say hi"])

    def test_force_kill(self):
        self.c.attach_thread(self.t)
        self.c.force_kill()
        self.assertTrue(self.t.killed)
        self.assertEqual(self.c.state, ServerState.STOPPED)

    def test_quiesce_for_backup_toggles_saving(self):
        self.c.attach_thread(self.t)
        self.c.handle_stdout_line("[x/INFO]: Saved the game")  # an older save must not count
        waited = []

        def later(_seconds):
            waited.append(1)
            line = "ThreadedAnvilChunkStorage (world): All chunks are saved" if len(waited) < 3 else "Saved the game"
            self.c.handle_stdout_line(f"[x/INFO]: {line}")

        with mock.patch("server_process_coordinator.time.sleep", side_effect=later):
            with self.c.quiesce_for_backup(flush_timeout_sec=5.0):
                self.assertEqual(self.t.commands, ["save-off", "save-all flush"])
        self.assertEqual(len(waited), 3)
        self.assertEqual(self.t.commands[-1], "save-on")

    def test_quiesce_refuses_an_unfinished_save_and_turns_saving_back_on(self):
        self.c.attach_thread(self.t)
        with self.assertRaises(TimeoutError):
            with self.c.quiesce_for_backup(flush_timeout_sec=0.0):
                self.fail("the zip must not start")
        self.assertEqual(self.t.commands[-1], "save-on")

    def test_quiesce_when_stopped_sends_nothing(self):
        with self.c.quiesce_for_backup(flush_timeout_sec=0.1):
            pass
        self.assertEqual(self.t.commands, [])


if __name__ == "__main__":
    unittest.main()
