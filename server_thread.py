import subprocess
import os
import re
import time
from PySide6.QtCore import QThread, Signal
from i18n import tx

class MinecraftServerThread(QThread):
    log_ready = Signal(str)
    server_stopped = Signal()
    restarting = Signal()  # a failed start was repaired; the same thread starts the server again
    player_joined = Signal(str)
    player_left = Signal(str)

    def __init__(self, server_dir, ram_gb=4, jar_name="server.jar", java_path=None, parent=None, lang="tr", coordinator=None, sync_client_path=None):
        super().__init__(parent)
        self.server_dir = server_dir
        self.ram_gb = ram_gb
        self.jar_name = jar_name
        self.java_path = java_path
        self.lang = lang
        self.sync_client_path = sync_client_path
        self.process = None
        self.is_running = False
        self._stop_requested = False
        self.opened_claim_links = set()
        self.playit_ip = None
        self.start_refused = False  # run() ended on purpose, before the server was started
        from server_process_coordinator import ServerProcessCoordinator
        self.coordinator = coordinator or ServerProcessCoordinator()
        from server_console_parser import ServerConsoleParser
        # Private parser for this thread's signals; the shared coordinator is fed only by the GUI's log() slot.
        self._parser = ServerConsoleParser()

    def _write_forge_heap_args(self, java_exe=None):
        """Forge/NeoForge run.bat reads heap flags from user_jvm_args.txt, not from our command line."""
        from launch_pipeline import ENGLISH_JAVA, unlock_arguments
        path = os.path.join(self.server_dir, "user_jvm_args.txt")
        try:
            lines = []
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    # drop only -Xms/-Xmx tokens; other flags on the same line stay
                    lines = [ln if ln.lstrip().startswith("#") else re.sub(r'(?:^|\s)-Xm[sx]\S*', '', ln).strip()
                             for ln in f.read().splitlines()]
                    lines = [ln for ln in lines if ln and "vega-boost.jar" not in ln]
            if not any("-Dfile.encoding=" in ln and not ln.lstrip().startswith("#") for ln in lines):
                lines.append("-Dfile.encoding=UTF-8")  # Java 17 on a Turkish Windows would log in windows-1254
            if not any("-Duser.language=" in ln and not ln.lstrip().startswith("#") for ln in lines):
                lines += ENGLISH_JAVA
            lines += [f"-Xms{self.ram_gb}G", f"-Xmx{self.ram_gb}G"]
            lines += unlock_arguments(java_exe or self.java_path, self.server_dir)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            os.replace(tmp, path)
        except OSError as e:
            self.log_ready.emit(tx(f"[WARN] Could not set RAM in user_jvm_args.txt: {e}",
                                   f"[UYARI] user_jvm_args.txt içine RAM yazılamadı: {e}", self.lang))

    def _launch_env(self, cmd, java_exe=None):
        """run.bat calls plain `java`; put the resolved (or user-chosen) Java first on PATH so it is the one used."""
        exe = java_exe if (java_exe and os.path.isfile(java_exe)) else self.java_path
        if cmd and cmd[0] == "cmd.exe" and exe and os.path.isfile(exe):
            env = dict(os.environ)
            env["PATH"] = os.path.dirname(os.path.abspath(exe)) + os.pathsep + env.get("PATH", "")
            return env
        return None

    def _resolve_java_executable(self) -> str:
        """The Java this server needs, downloaded when the computer has none that fits."""
        try:
            from java_provisioner import DEFAULT_JAVA_PROVISIONER
            from runtime_provisioner import RuntimeProvisioner
            from mod_metadata import mods_min_java
            spec = RuntimeProvisioner.detect_server_runtime(self.server_dir)
            needed, resolved = DEFAULT_JAVA_PROVISIONER.resolve_java_runtime(
                mc_version=spec.mc_version,
                custom_java=self.java_path if (self.java_path and os.path.exists(self.java_path)) else None,
                # only Fabric and Quilt read this entry; a jar for several loaders carries it on Forge too
                min_major=mods_min_java(os.path.join(self.server_dir, "mods")) if spec.loader in ("fabric", "quilt") else 0,
            )
            if not resolved and spec.mc_version and not self._stop_requested:
                self.log_ready.emit(tx(f"[INFO] This server needs Java {needed}. Downloading it, please wait...",
                                       f"[BİLGİ] Bu sunucu Java {needed} istiyor. İndiriliyor, lütfen bekleyin...", self.lang))
                resolved = DEFAULT_JAVA_PROVISIONER.download_and_install_temurin(
                    needed, is_cancelled=lambda: self._stop_requested, lang=self.lang)
            if resolved:
                return resolved
        except Exception as e:
            if not self._stop_requested:
                self.log_ready.emit(tx(f"[WARNING] The right Java could not be prepared: {e}",
                                       f"[UYARI] Doğru Java hazırlanamadı: {e}", self.lang))
        if self.java_path and os.path.exists(self.java_path):
            return self.java_path
        return "java"

    def _ensure_loader_up_to_date(self) -> None:
        """Auto-upgrade NeoForge/Forge/Fabric on the same MC version when a synced mod needs a newer loader build."""
        try:
            from runtime_provisioner import DEFAULT_PROVISIONER, RuntimeProvisioner
            from mod_compat import loader_upgrade_needed
            active = RuntimeProvisioner.active_server_engine(self.server_dir)
            if not active or active.loader not in ("neoforge", "forge", "fabric") or not active.mc_version or not active.loader_version:
                return
            needed = loader_upgrade_needed(
                os.path.join(self.server_dir, "mods"), active.loader, active.loader_version, side="SERVER"
            )
            if not needed or self._stop_requested:
                return
            mod_name, spec = needed
            label = {"neoforge": "NeoForge", "forge": "Forge", "fabric": "Fabric"}[active.loader]
            self.log_ready.emit(tx(
                f"[INFO] Mod '{mod_name}' requires a newer {label} ({spec}; installed: {active.loader_version}). Updating server software...",
                f"[BİLGİ] '{mod_name}' modu daha yeni {label} istiyor ({spec}; kurulu: {active.loader_version}). Sunucu yazılımı otomatik güncelleniyor...",
                self.lang,
            ))
            mods_dir = os.path.join(self.server_dir, "mods")
            DEFAULT_PROVISIONER.provision_server_runtime(
                f"{label} (Mod)",
                active.mc_version,
                os.path.join(self.server_dir, "server.jar"),
                on_log=self.log_ready.emit,
                is_cancelled=lambda: self._stop_requested,
                lang=self.lang,
                accept_loader=lambda v: loader_upgrade_needed(mods_dir, active.loader, v, side="SERVER") is None,
            )
        except Exception as e:
            if not self._stop_requested:
                self.log_ready.emit(tx(
                    f"[WARNING] Could not auto-update server software: {e}",
                    f"[UYARI] Sunucu yazılımı otomatik güncellenemedi: {e}",
                    self.lang,
                ))

    def _set_aside_client_mods(self, since: float) -> bool:
        """After a failed start: True when client-only mods were moved out of the way and another try makes sense."""
        if self._stop_requested:
            return False
        try:
            from crash_analyzer import CrashAnalyzer
            from server_instance import CLIENT_MODS_DIR, ServerInstance
            found = CrashAnalyzer.find_latest_crash_file(self.server_dir, since=since - 2)  # file times are coarser
            report = ""
            if found and found[1]:
                with open(found[0], encoding="utf-8", errors="replace") as f:
                    report = f.read()
            moved, kept = ServerInstance(self.server_dir).set_aside_client_mods(report, "\n".join(self._parser.history))
        except Exception as e:
            self.log_ready.emit(tx(f"[WARN] The crash could not be repaired automatically: {e}",
                                   f"[UYARI] Çökme otomatik onarılamadı: {e}", self.lang))
            return False
        if kept:
            names = ", ".join(kept)
            self.log_ready.emit(tx(
                f"[WARN] These mods crash the server but were left in place, because they add items or your world uses them: "
                f"{names}. Removing them would delete their blocks. Try another version of the mod.",
                f"[UYARI] Şu modlar sunucuyu çökertiyor ama yerinde bırakıldı, çünkü eşya ekliyorlar veya dünyan onları "
                f"kullanıyor: {names}. Çıkarılırlarsa blokları silinir. Modun başka bir sürümünü dene.", self.lang))
        if not moved:
            return False
        names = ", ".join(moved)
        self.log_ready.emit(tx(
            f"[INFO] These mods only work on a player's computer, so they were moved to the server's '{CLIENT_MODS_DIR}' folder: "
            f"{names}. They stay in your game profile.",
            f"[BİLGİ] Şu modlar yalnızca oyuncunun bilgisayarında çalışıyor, bu yüzden sunucudaki '{CLIENT_MODS_DIR}' klasörüne "
            f"taşındı: {names}. Oyun profilinde duruyorlar.", self.lang))
        return self._announce_restart()

    def _file_was_locked(self, locked: list) -> bool:
        """After a failed start: True when another program (perhaps an antivirus) held a file for a moment.
        locked: the files of the earlier tries; each try gets past one, so the same file twice means it stays locked."""
        from server_instance import fatal_part
        found = re.search(r"java\.nio\.file\.FileSystemException: (.+?): ", fatal_part("\n".join(self._parser.history)))
        if not found or found[1] in locked or len(locked) >= 6:
            return False
        locked.append(found[1])
        self.log_ready.emit(tx("[INFO] Another program (such as an antivirus) was using one of the server's files at that moment.",
                               "[BİLGİ] Sunucunun bir dosyasını o anda başka bir program (örneğin virüs koruması) kullanıyordu.", self.lang))
        return self._announce_restart()

    def _loading_slipped(self, slips: list) -> bool:
        """After a failed start: True when old Forge met one of the game's own names untranslated ("field_186802_b") while
        loading classes. RLCraft does so now and then; the world is not open yet, and the next start works."""
        launch = "\n".join(self._parser.history).rpartition("[LaunchWrapper]: Unable to launch")
        if len(slips) >= 2 or not launch[1] or not re.search(r"NoSuch(?:Field|Method)Error: (?:field|func)_\d+", launch[2]):
            return False
        slips.append(1)
        self.log_ready.emit(tx("[INFO] Forge failed while loading the game. This can happen by chance with large packs.",
                               "[BİLGİ] Forge oyunu yüklerken hata verdi. Büyük paketlerde bu ara sıra şans eseri olabiliyor.", self.lang))
        return self._announce_restart()

    def _announce_restart(self) -> bool:
        if self._stop_requested:  # Stop was pressed meanwhile
            return False
        self.log_ready.emit(tx("[INFO] Starting the server again...", "[BİLGİ] Sunucu yeniden başlatılıyor...", self.lang))
        self._parser.reset()
        self.restarting.emit()
        return True

    def run(self):
        self.is_running = True
        if self.sync_client_path:
            try:
                from server_instance import ServerInstance
                diff = ServerInstance(self.server_dir).sync_mods_from_client(self.sync_client_path)
                if diff.added > 0 or diff.removed > 0:
                    self.log_ready.emit(
                        tx(
                            f"[INFO] Sync completed: {diff.added} added, {diff.removed} removed.",
                            f"[BİLGİ] Senkronizasyon tamamlandı: {diff.added} eklendi, {diff.removed} kaldırıldı.",
                            self.lang,
                        )
                    )
                if diff.kept:
                    names = ", ".join(diff.kept)
                    self.log_ready.emit(tx(
                        f"[WARNING] These mods are switched off in the profile but stay on the server, because its world uses them: {names}. "
                        "To join, you may have to switch them on again.",
                        f"[UYARI] Şu modlar profilde kapalı ama dünya onları kullandığı için sunucuda kaldı: {names}. "
                        "Sunucuya girmek için onları yeniden açman gerekebilir.", self.lang))
                try:
                    new_dirs = ServerInstance(self.server_dir).add_missing_pack_dirs(self.sync_client_path)
                except OSError as e:  # unlike missing mods, this cannot damage the world; the next start tries again
                    new_dirs = []
                    self.log_ready.emit(tx(f"[WARN] Some modpack folders could not be added: {str(e)[:300]}",
                                           f"[UYARI] Bazı modpack klasörleri eklenemedi: {str(e)[:300]}", self.lang))
                if new_dirs:
                    names = ", ".join(new_dirs)
                    self.log_ready.emit(tx(f"[INFO] Missing modpack folders were added: {names}",
                                           f"[BİLGİ] Eksik modpack klasörleri eklendi: {names}", self.lang))
                if diff.failed:
                    names = ", ".join(diff.failed)
                    raise OSError(tx(f"these mods could not be copied: {names}", f"şu modlar kopyalanamadı: {names}", self.lang))
            except Exception as e:
                self._stop_requested = self.start_refused = True  # a world opened without its mods loses their blocks for good
                self.log_ready.emit(tx(
                    f"[ERROR] The server was not started, to protect its world: the profile's mods could not be synced ({e}). "
                    "Check free disk space and programs using the files, then start again.",
                    f"[HATA] Dünyayı korumak için sunucu başlatılmadı: profilin modları eşitlenemedi ({e}). "
                    "Boş disk alanını ve dosyaları kullanan programları kontrol edip yeniden başlat.", self.lang))
        if not self._stop_requested:
            self._ensure_loader_up_to_date()
        from java_provisioner import console_java
        java_exe = console_java(self._resolve_java_executable())

        run_bat = os.path.join(self.server_dir, "run.bat")
        if os.path.exists(run_bat) and os.name == 'nt':
            try:
                with open(run_bat, 'r', encoding='utf-8') as f:
                    content = f.read()
                if "pause" in content.lower():
                    content = re.sub(r'(?im)^\s*@?pause\s*$', '', content)
                    with open(run_bat, 'w', encoding='utf-8') as f:
                        f.write(content)
            except Exception:
                pass
            self._write_forge_heap_args(java_exe)
            cmd = ["cmd.exe", "/c", r".\run.bat", "nogui"]  # relative to cwd: cmd splits a full path at "&"
        else:
            from launch_pipeline import ENGLISH_JAVA
            cmd = [
                java_exe,
                *ENGLISH_JAVA,
                f"-Xms{self.ram_gb}G",
                f"-Xmx{self.ram_gb}G",
                "-Dfile.encoding=UTF-8",  # Java 17 on a Turkish Windows would log in windows-1254
                "-jar",
                self.jar_name,
                "nogui"
            ]

        exit_code = 0
        locked, slips = [], []
        try:
            while True:
                if self._stop_requested:  # Stop was pressed while mods were being copied
                    return
                played, started = False, time.time()
                self.process = subprocess.Popen(
                    cmd,
                    cwd=self.server_dir,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.PIPE,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    bufsize=1,
                    env=self._launch_env(cmd, java_exe),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                )
                if self._stop_requested:
                    self.stop_server()  # pressed while the process was being created

                import webbrowser
            
                for line in iter(self.process.stdout.readline, ''):
                    if line:
                        clean_line = line.strip()
                        self.log_ready.emit(clean_line)
                        events = self._parser.feed_line(clean_line)
                        for ev in events:
                            if ev.event_type == "player_joined" and ev.data:
                                played = True
                                self.player_joined.emit(ev.data)
                            elif ev.event_type == "player_left" and ev.data:
                                self.player_left.emit(ev.data)
                            elif ev.event_type == "start_failed":
                                loader_issue = self._parser.outdated_loader()
                                blamed = ", ".join(self._parser.failing_mods())
                                if loader_issue:
                                    loader_name, mod_name, needed = loader_issue
                                    self.log_ready.emit(tx(
                                        f"[ERROR] Server software ({loader_name}) is out of date: mod '{mod_name}' requires {loader_name} {needed}. "
                                        f"Use 'Change Software' to reinstall {loader_name} for this Minecraft version, then start again.",
                                        f"[HATA] Sunucu yazılımı ({loader_name}) eski kaldı: '{mod_name}' modu {loader_name} {needed} istiyor. "
                                        f"Çözüm: 'Yazılım Değiştir' ile aynı Minecraft sürümü için {loader_name} motorunu yeniden kurup güncelleyin, ardından tekrar başlatın.",
                                        self.lang))
                                elif blamed:
                                    self.log_ready.emit(tx(
                                        f"[ERROR] The server could not start because of: {blamed}. Remove or update these mods in the "
                                        "Mods / Plugins tab (a mod that only works on the client can stay in your game profile), then start again.",
                                        f"[HATA] Sunucu şu mod(lar) yüzünden başlatılamadı: {blamed}. Bu modları Modlar / Eklentiler sekmesinden "
                                        "kaldırın veya güncelleyin (yalnızca istemcide çalışan bir mod oyun profilinizde kalabilir), sonra tekrar başlatın.",
                                        self.lang))
                                else:
                                    self.log_ready.emit(tx(
                                        "[ERROR] The server could not start; the reason is in the lines above (usually a mod). Closing it.",
                                        "[HATA] Sunucu başlatılamadı; sebebi yukarıdaki satırlarda (genelde bir mod). Kapatılıyor.", self.lang))
                                import threading
                                proc = self.process
                                killer = threading.Timer(10, lambda: proc.poll() is None and self._kill_tree())
                                killer.daemon = True  # never holds the app open on exit
                                killer.start()
                            elif ev.event_type == "claim_url" and ev.data:
                                claim_url = ev.data
                                if claim_url not in self.opened_claim_links:
                                    self.opened_claim_links.add(claim_url)
                                    webbrowser.open(claim_url)
                                    self.log_ready.emit(
                                        tx("[SYSTEM] Playit.gg verification link opened automatically in your browser!", "[SİSTEM] Playit.gg doğrulama linki tarayıcınızda otomatik açıldı!", self.lang)
                                    )
                            elif ev.event_type == "playit_ip" and ev.data:
                                if getattr(self, 'playit_ip', None) != ev.data:
                                    self.playit_ip = ev.data
                                    self.log_ready.emit(
                                        tx(f"\n==========================================================\n[SYSTEM] IP ADDRESS FOR YOUR FRIENDS TO CONNECT:\n   IP: {self.playit_ip}\n==========================================================\n", f"\n==========================================================\n[SİSTEM] ARKADAŞLARINIZIN BAĞLANACAĞI IP ADRESİ:\n   IP: {self.playit_ip}\n==========================================================\n", self.lang)
                                    )
                            
                try:
                    exit_code = self.process.wait(timeout=5) or 0
                except subprocess.TimeoutExpired:
                    self._kill_tree()
                    exit_code = -1
                # Some mods crash right after "Done", so being online proves nothing; a played session is never repeated
                if played:
                    break
                if not (self._set_aside_client_mods(started) or self._file_was_locked(locked) or self._loading_slipped(slips)):
                    break
        except Exception as e:
            exit_code = 1
            self.log_ready.emit(tx(f"[ERROR] Could not start server: {e}", f"[HATA] Sunucu başlatılamadı: {e}", self.lang))
        finally:
            self.is_running = False
            if self.process and self.process.stdin:
                try:
                    self.process.stdin.close()
                except Exception:
                    pass
            try:
                self.coordinator.on_process_exited(exit_code)
            except Exception:
                pass
            self.server_stopped.emit()


    def send_command(self, cmd, echo=True):
        if self.process and self.is_running and self.process.stdin and not getattr(self.process.stdin, "closed", False):
            try:
                self.process.stdin.write(cmd + "\n")
                self.process.stdin.flush()
                if echo:
                    self.log_ready.emit(f"> {cmd}")
            except Exception as e:
                self.log_ready.emit(tx(f"[ERROR] Could not send command: {e}", f"[HATA] Komut gönderilemedi: {e}", self.lang))

    def stop_server(self):
        self._stop_requested = True
        if self.process and self.is_running:
            self.send_command("stop")
            try:
                if self.process.stdin and not getattr(self.process.stdin, "closed", False):
                    self.process.stdin.close()
            except Exception:
                pass

    def kill_process_tree(self):
        """Forcefully and cleanly kill the process tree on Windows/POSIX."""
        self._stop_requested = True
        self._kill_tree()

    def _kill_tree(self):
        if self.process:
            try:
                if os.name == 'nt':
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(self.process.pid)],
                        capture_output=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    )
                else:
                    self.process.kill()
                self.process.wait(timeout=2)
            except Exception:
                pass
