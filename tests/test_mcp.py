import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

import legacy_mcp_server as lm
import vega_mcp_server as vm
from profile_store import ProfileAndConfigStore


def _run(coro):
    return asyncio.run(coro)


class _McpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.store = ProfileAndConfigStore(data_dir=os.path.join(self.root, "data"),
                                           mc_dir=os.path.join(self.root, "mc"),
                                           protect_fn=lambda s: s, unprotect_fn=lambda s: s)
        self.svc = vm.VegaMCPService(store=self.store, catalog=mock.Mock(), provisioner=mock.Mock())
        vm.set_service(self.svc)
        self.not_running = mock.patch.object(vm, "launcher_is_running", return_value=False)
        self.not_running.start()

    def tearDown(self):
        self.not_running.stop()
        vm.set_service(None)
        lm.set_legacy_service(None)
        self.tmp.cleanup()


class VegaToolTests(_McpTest):
    def test_settings_keep_their_types(self):
        out = _run(vm.vega_update_settings(vm.UpdateSettingsInput(updates={"default_ram": "lots"})))
        self.assertTrue(out.startswith("Error: Wrong value type"), out)
        self.assertEqual(self.store.get_setting("default_ram"), 4096)
        out = json.loads(_run(vm.vega_update_settings(vm.UpdateSettingsInput(updates={"default_ram": 8192}))))
        self.assertEqual(out["settings"]["default_ram"], 8192)
        self.assertTrue(_run(vm.vega_update_settings(vm.UpdateSettingsInput(updates={"ms_login": {}}))).startswith("Error"))

    def test_bad_saved_ram_does_not_break_loading(self):
        self.store.update_setting("default_ram", "lots")
        os.makedirs(os.path.join(self.store.profiles_dir, "Found"))
        profiles, _, _ = self.store.load()
        self.assertEqual([p["ram"] for p in profiles.values()], [4096])

    def test_server_passwords_stay_private(self):
        srv = os.path.join(self.svc.servers_dir, "MySrv")
        os.makedirs(srv)
        with open(os.path.join(srv, "server.properties"), "w", encoding="utf-8") as f:
            f.write("motd=Hi\nrcon.password=hunter2\nenable-rcon=true\n")
        details = _run(vm.vega_get_server_details(vm.GetServerDetailsInput(server_name="MySrv", response_format="json")))
        self.assertNotIn("hunter2", details)
        self.assertIn("Hi", details)
        upd = _run(vm.vega_update_server_properties(vm.UpdateServerPropertiesInput(
            server_name="MySrv", properties={"motd": "Hello"})))
        self.assertNotIn("hunter2", upd)
        with open(os.path.join(srv, "server.properties"), encoding="utf-8") as f:
            self.assertIn("rcon.password=hunter2", f.read())  # redacted in output only

    def test_server_name_cannot_escape(self):
        out = _run(vm.vega_get_server_details(vm.GetServerDetailsInput(server_name="../data")))
        self.assertTrue(out.startswith("Error"), out)


class LegacyToolTests(_McpTest):
    def setUp(self):
        super().setUp()
        self.legacy = lm.LegacyLauncherMCPService(
            legacy_root=os.path.join(self.root, "legacy"), game_dir=os.path.join(self.root, "game"),
            catalog=mock.Mock(), provisioner=mock.Mock(), vega_store=self.store)
        lm.set_legacy_service(self.legacy)

    def test_values_cannot_inject_new_keys(self):
        out = json.loads(_run(lm.legacy_update_settings(lm.UpdateLegacySettingsInput(
            updates={"minecraft.xmx": "4096\nlogin.auto=true", "minecraft.gamedir": "C:\\Games\\MC"}))))
        self.assertTrue(out["ok"])
        props = lm.read_tl_properties(self.legacy.tl_properties_path)
        self.assertEqual(props["minecraft.xmx"], "4096\nlogin.auto=true")  # one value, round-trips
        self.assertNotIn("login.auto", props)
        self.assertEqual(props["minecraft.gamedir"], "C:\\Games\\MC")

    def test_only_known_settings_are_shown(self):
        os.makedirs(self.legacy.legacy_root, exist_ok=True)
        with open(self.legacy.tl_properties_path, "w", encoding="utf-8") as f:
            f.write("minecraft.xmx=4096\nconnection.proxy.pass=hunter2\nlogin.version=1.21.1\n")
        self.assertEqual(self.legacy.get_safe_properties(), {"login.version": "1.21.1", "minecraft.xmx": "4096"})
        self.assertTrue(_run(lm.legacy_update_settings(lm.UpdateLegacySettingsInput(
            updates={"connection.proxy.pass": "x"}))).startswith("Error"))


if __name__ == "__main__":
    unittest.main()
