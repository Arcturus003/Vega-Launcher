from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from net import requests

from PySide6.QtCore import Qt, Signal, QThread
from PySide6.QtGui import QColor, QFont, QTextCharFormat
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from i18n import tx
from sound_manager import ui_sound
from ui_components import park_thread, safe_open_path


@dataclass
class CrashReport:
    exit_code: int
    title: str
    severity: str
    diagnosis: str
    suggested_action: str
    culprit_mod: Optional[str] = None
    culprit_file: Optional[str] = None
    culprit_path: Optional[str] = None
    can_auto_fix: bool = False
    raw_log: str = ""
    log_file_path: Optional[str] = None
    recognized: bool = True  # False: no known crash signature in the text


class CrashAnalyzer:
    """
    Intelligent AST & log signature diagnostic engine for Minecraft crashes.
    Parses crash-reports, latest.log, and JVM logs to pinpoint conflicting
    mods, missing dependencies, Java version mismatches, and memory exhaustion.
    """

    # "create.mixins.json", "create.mixins.common.json" or, written the other way round, "mixins.oculus.json"
    _RE_MIXIN_CONFIG = re.compile(
        r"(?<![\w.\-])mixins?\.([\w\-]+)(?:\.[\w\-]+)*\.json|([\w\-]+)\.mixins?(?:\.[\w\-]+)*\.json", re.IGNORECASE)

    @classmethod
    def _failed_mixin_mod(cls, content: str) -> str:
        """Name in the mixin config of the line that reports the failure, or "". Harmless lines name other mods'
        configs too ("Reference map ... could not be read"), so the rest of the log never counts."""
        for marker in (r"Mixin(?:Apply|Transformer|Prepare)Error|FAILED during", r"InvalidInjectionException|injection failure"):
            for line in content.splitlines():
                m = cls._RE_MIXIN_CONFIG.search(line) if re.search(marker, line) else None
                if m:
                    return m.group(1) or m.group(2)
        return ""

    _RE_MOD_FAILURE = re.compile(r"Failed to (?:register automatic subscribers|create mod instance)\. ModID: ([\w.-]+)")

    @classmethod
    def _first_mod_failure(cls, profile_root: str | Path, since: Optional[float]) -> str:
        """What latest.log says about the first mod that could not be loaded, or "". Forge and NeoForge go on without it
        and then crash in some other mod, so the crash report names an innocent one."""
        log = Path(profile_root) / "logs" / "latest.log"
        found: list[str] = []
        try:
            if since is None or os.path.getmtime(log) >= since:
                with open(log, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if found and (line.startswith("[") or len(found) > 80):
                            break
                        if found or ("[CHAT]" not in line and cls._RE_MOD_FAILURE.search(line)):
                            found.append(line)
        except OSError:
            pass
        return "".join(found)

    @classmethod
    def find_latest_crash_file(
        cls,
        profile_root: str | Path,
        since: Optional[float] = None,
    ) -> Optional[tuple[str, bool]]:
        """(path, is_crash_report) of the file that explains the last run. With `since` (that run's start time)
        older files are ignored: last month's crash report must not blame a mod for today's crash."""
        if not profile_root:
            return None
        root = Path(profile_root)
        if not root.exists():
            return None

        def _fresh(p) -> bool:
            return since is None or os.path.getmtime(p) >= since

        # 1. Check crash-reports/ directory
        crash_dir = root / "crash-reports"
        latest_crash = None
        if crash_dir.is_dir():
            files = [f for f in crash_dir.iterdir() if f.is_file() and f.suffix in (".txt", ".log") and _fresh(f)]
            if files:
                files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                latest_crash = str(files[0])

        # 2. Check logs/latest.log
        latest_log = root / "logs" / "latest.log"
        has_log = latest_log.is_file() and _fresh(latest_log)

        # 3. Check hs_err_pid*.log: only when it is from this run, or an old JVM crash
        #    would hide every later crash report and log
        hs_errs = [p for p in root.glob("hs_err_pid*.log") if _fresh(p)]
        if hs_errs:
            newest_hs = max(hs_errs, key=lambda p: p.stat().st_mtime)
            others = [os.path.getmtime(p) for p in (latest_crash, latest_log if has_log else None) if p]
            if not others or newest_hs.stat().st_mtime >= max(others) - 10:
                return str(newest_hs), True

        if latest_crash:
            if (
                since is not None
                or not has_log
                or os.path.getmtime(latest_crash) >= os.path.getmtime(str(latest_log)) - 10
            ):
                return latest_crash, True

        return (str(latest_log), False) if has_log else None

    @classmethod
    def only_closing_hung(cls, profile_root: str | Path, since: float) -> bool:
        """The player had quit and the game was done ("post-main"), but a mod's leftover thread kept Java open until
        Minecraft's own watchdog ended it with an error code and a crash report."""
        found = cls.find_latest_crash_file(profile_root, since=since) if profile_root else None
        try:
            with open(found[0] if found else "", encoding="utf-8", errors="replace") as f:
                return found[1] and "Description: Client shutdown from post-main" in f.read(2000)
        except OSError:
            return False

    @classmethod
    def analyze_profile(
        cls,
        profile_root: str | Path,
        exit_code: int = 1,
        lang: str = "tr",
        since: Optional[float] = None,
    ) -> CrashReport:
        found = cls.find_latest_crash_file(profile_root, since=since)

        if not found:
            return CrashReport(
                exit_code=exit_code,
                title=tx("Unknown Crash", "Bilinmeyen Çökme", lang),
                severity="ERROR",
                diagnosis=(
                    tx(f"Game process exited with non-zero code {exit_code}, but no crash report or log was created.", f"Oyun {exit_code} kodu ile sonlandı, ancak profil dizininde henüz log veya kaza raporu oluşmadı.", lang)
                ),
                suggested_action=(
                    tx("Verify system memory and Java arguments.", "Sistem belleğini ve Java başlatma parametrelerini kontrol edin.", lang)
                ),
                raw_log="",
            )

        log_path, is_crash = found
        try:
            file_size = os.path.getsize(log_path)
            buffer_size = min(file_size, 350000)
            with open(log_path, "rb") as f:
                if file_size > buffer_size and not is_crash:
                    f.seek(file_size - buffer_size)
                raw_bytes = f.read()
            text = raw_bytes.decode("utf-8", errors="replace")
            lines = text.splitlines(keepends=True)
            # latest.log: the end matters. Crash reports put the exception at the top and
            # a long mod list below it, so keep their head.
            content = "".join(lines[:600] if is_crash else lines[-600:])
        except Exception as e:
            content = f"Error reading log file: {e}"

        failure = cls._first_mod_failure(profile_root, since)
        if failure and failure not in content:
            content = f"{failure}\n{content}"
        return cls.analyze_text(
            content=content,
            exit_code=exit_code,
            profile_root=profile_root,
            log_file_path=log_path,
            lang=lang,
        )

    @classmethod
    def analyze_text(
        cls,
        content: str,
        exit_code: int = 1,
        profile_root: Optional[str | Path] = None,
        log_file_path: Optional[str] = None,
        lang: str = "tr",
    ) -> CrashReport:
        raw_log = content
        # Players type what they like: an error name in the chat must not blame a mod
        content = "".join(line for line in content.splitlines(keepends=True) if "[CHAT]" not in line)

        mods_dir = Path(profile_root) / "mods" if profile_root else None
        installed_jars = []
        if mods_dir and mods_dir.is_dir():
            installed_jars = [f.name for f in mods_dir.iterdir() if f.is_file() and f.suffix.lower() == ".jar"]

        def _resolve_culprit_jar(hint: str) -> Optional[tuple[str, str]]:
            if not mods_dir or not hint:
                return None
            from mod_metadata import read_mod_requirements
            wanted = re.sub(r'[\-_.]mixins?.*|\.jar$', '', hint.lower()).strip().replace("_", "-")
            for jar_name in installed_jars:
                # exact id, not a substring: "create" must not hit createaddition.jar
                ids = read_mod_requirements(str(mods_dir / jar_name))[0]
                if not ids:  # no readable metadata: the file name up to its loader/version part
                    ids = {re.split(r"[-_ +.](?=v?\d|mc\d|fabric|forge|neoforge|quilt|jar$)", jar_name.lower())[0]}
                if wanted in {i.lower().replace("_", "-") for i in ids}:
                    return jar_name, str(mods_dir / jar_name)
            return None

        # 0. Windows itself had no memory left for Java; more RAM for the game makes this worse
        if "There is insufficient memory for the Java Runtime Environment" in content:
            return CrashReport(
                exit_code=exit_code,
                title=tx("Computer Ran Out of Memory", "Bilgisayarın Belleği Doldu", lang),
                severity="CRITICAL",
                diagnosis=tx("Windows could not give Java the memory it asked for. The computer's memory is full, not the game's share of it.",
                             "Windows, Java'nın istediği belleği veremedi. Dolan, oyuna ayrılan pay değil, bilgisayarın kendi belleği.", lang),
                suggested_action=tx("Close other programs (browser, a running server) and lower the RAM of this profile. Raising it makes this worse.",
                                    "Diğer programları (tarayıcı, açık sunucu) kapatın ve bu profilin RAM miktarını düşürün. Artırmak durumu kötüleştirir.", lang),
                raw_log=raw_log,
                log_file_path=log_file_path,
            )

        # 1. OutOfMemoryError
        # not the JVM flag -XX:+HeapDumpOnOutOfMemoryError, which crash reports list
        if re.search(r"(?<!On)OutOfMemoryError", content) or "Java heap space" in content or "GC overhead limit exceeded" in content:
            return CrashReport(
                exit_code=exit_code,
                title=tx("Out of Memory (RAM)", "Bellek (RAM) Yetersizliği", lang),
                severity="CRITICAL",
                diagnosis=(
                    tx("The JVM ran out of heap memory. Minecraft exhausted all allocated RAM.", "Java Sanal Makinesi (JVM) bellek sınırına ulaştı (`OutOfMemoryError`). Minecraft tahsis edilen RAM miktarını tüketti.", lang)
                ),
                suggested_action=(
                    tx("Increase allocated RAM to 6 GB or 8 GB in Launcher Settings or Profile Edit.", "Ayarlar veya Profil Düzenle bölümünden tahsis edilen RAM miktarını 6 GB veya 8 GB'a yükseltin.", lang)
                ),
                raw_log=raw_log,
                log_file_path=log_file_path,
            )

        # 2. UnsupportedClassVersionError (Java Version Mismatch)
        class_ver_match = re.search(r"class file version (\d+\.\d+)", content)
        if "UnsupportedClassVersionError" in content or class_ver_match:
            target_class = class_ver_match.group(1) if class_ver_match else "higher"
            req_java = f"Java {int(float(target_class)) - 44}" if class_ver_match else tx("a newer Java", "daha yeni bir Java", lang)
            return CrashReport(
                exit_code=exit_code,
                title=tx("Incompatible Java Version", "Uyumsuz Java Sürümü", lang),
                severity="CRITICAL",
                diagnosis=(
                    tx(f"A mod or Minecraft version was compiled for a newer runtime (class version {target_class}). Requires {req_java}.", f"Bir mod veya Minecraft sürümü daha yeni bir Java ile derlenmiş (sürüm {target_class}). Bu oyun için {req_java} gereklidir.", lang)
                ),
                suggested_action=(
                    tx(f"Install and select {req_java} in Launcher Settings.", f"Ayarlar menüsünden {req_java} seçin veya sisteminize {req_java} kurun.", lang)
                ),
                raw_log=raw_log,
                log_file_path=log_file_path,
            )

        # 3. Mixin Conflict / Crash
        if "MixinApplyError" in content or "MixinTransformerError" in content or "MixinPrepareError" in content:
            hint = cls._failed_mixin_mod(content)
            culprit_info = _resolve_culprit_jar(hint)
            culprit_file = culprit_info[0] if culprit_info else (hint if hint else None)
            culprit_path = culprit_info[1] if culprit_info else None
            can_fix = bool(culprit_path and os.path.exists(culprit_path))

            mod_name = culprit_file or tx("Unknown Mod", "Bilinmeyen Mod", lang)
            return CrashReport(
                exit_code=exit_code,
                title=tx(f"Mixin Conflict: {mod_name}", f"Mixin Mod Çakışması: {mod_name}", lang),
                severity="CRITICAL",
                diagnosis=(
                    tx(f"Mixin transformation failed caused by '{mod_name}'. The mod attempted to patch bytecode in an incompatible manner.", f"'{mod_name}' modunun sebep olduğu Mixin çakışması tespit edildi. Mod oyun kodunu enjekte ederken başka bir modla çakıştı.", lang)
                ),
                suggested_action=(
                    tx(f"Disable or update '{mod_name}'. You can click the button below to quarantine it.", f"'{mod_name}' modunu devre dışı bırakın veya güncelleyin. Aşağıdaki butona tıklayarak modu otomatik olarak kapatabilirsiniz.", lang)
                    if can_fix else
                    tx("Find the mod named in the log below, then disable or update it.", "Aşağıdaki logda adı geçen modu bulup kapatın veya güncelleyin.", lang)
                ),
                culprit_mod=mod_name,
                culprit_file=culprit_file,
                culprit_path=culprit_path,
                can_auto_fix=can_fix,
                raw_log=raw_log,
                log_file_path=log_file_path,
            )

        # 3b. A mod that (Neo)Forge could not load
        failed = cls._RE_MOD_FAILURE.search(content)
        if failed:
            culprit_file, culprit_path = _resolve_culprit_jar(failed.group(1)) or (failed.group(1), None)
            lost = re.search(r"NoClassDefFoundError: ([\w/$.-]+)", content[failed.end():])
            reason = (tx(f"It needs a part of another mod that is missing or changed in the installed version:\n{lost.group(1)}",
                         f"Başka bir modun, kurulu sürümünde olmayan veya değişmiş bir parçasını arıyor:\n{lost.group(1)}", lang)
                      if lost else content[failed.end():].partition("\n")[2].partition("\n")[0].strip())
            return CrashReport(
                exit_code=exit_code,
                title=tx(f"Mod Could Not Load: {culprit_file}", f"Mod Yüklenemedi: {culprit_file}", lang),
                severity="CRITICAL",
                diagnosis=tx(f"'{culprit_file}' could not be loaded, and the game stopped because of it.\n{reason}",
                             f"'{culprit_file}' yüklenemedi ve oyun bu yüzden durdu.\n{reason}", lang),
                suggested_action=tx(f"Update '{culprit_file}' and the mod it belongs to from the Mods tab. If that does not help, disable it.",
                                    f"'{culprit_file}' modunu ve bağlı olduğu modu Modlar sekmesinden güncelleyin. Düzelmezse devre dışı bırakın.", lang),
                culprit_mod=failed.group(1),
                culprit_file=culprit_file,
                culprit_path=culprit_path,
                can_auto_fix=bool(culprit_path),
                raw_log=raw_log,
                log_file_path=log_file_path,
            )

        # 4. Missing Mandatory Dependencies
        # Only the loaders' own wording: Fabric/Quilt "requires version X of Y", "requires {y @ [*]}",
        # Forge "Mod x requires y 1.0 or above". Plain "requires" is in many harmless log lines.
        dep_match = re.search(
            r"\brequires (?:(?:any |at least |exactly )?version\b|any \S+ version of\b|\{\S+ @)[^\n]{0,120}"
            r"|\bMod \S+ requires \S+ \S+ or above", content, re.IGNORECASE)
        missing_match = re.search(r"Missing or unsupported mandatory dependencies[^\n]*\n([^\n]+)", content, re.IGNORECASE)
        if dep_match or missing_match or "ModResolutionException" in content:
            detail = (missing_match.group(1) if missing_match else (dep_match.group(0) if dep_match else "")).strip()
            return CrashReport(
                exit_code=exit_code,
                title=tx("Missing Mod Dependency", "Eksik Mod Bağımlılığı (Kütüphane)", lang),
                severity="ERROR",
                diagnosis=(
                    tx(f"One or more installed mods require missing libraries:\n{detail}", f"Kurulu modlardan biri eksik bir kütüphaneye ihtiyaç duyuyor:\n{detail}", lang)
                ),
                suggested_action=(
                    tx("Install the missing dependency (e.g., Fabric API, Cloth Config, Architecturey) from the Mods tab.", "Modlar sekmesinden eksik olan kütüphane modunu (ör. Fabric API, Cloth Config) indirip kurun.", lang)
                ),
                raw_log=raw_log,
                log_file_path=log_file_path,
            )

        # 5. Duplicate Mod ID
        dup_match = re.search(r"Duplicate mod ID found:\s*([a-zA-Z0-9_\-]+)", content, re.IGNORECASE)
        if dup_match or "DuplicateModsFoundException" in content:
            dup_id = dup_match.group(1) if dup_match else "duplicate mod"
            return CrashReport(
                exit_code=exit_code,
                title=tx(f"Duplicate Mod: {dup_id}", f"Çift / Yinelenen Mod: {dup_id}", lang),
                severity="ERROR",
                diagnosis=(
                    tx(f"Two different files for '{dup_id}' exist in your mods folder.", f"Mods klasörünüzde '{dup_id}' moduna ait birden fazla farklı sürüm veya dosya bulunuyor.", lang)
                ),
                suggested_action=(
                    tx("Open the mods directory and delete the older duplicate .jar file.", "Mods klasörünü açarak eski sürüm kopyayı silin.", lang)
                ),
                culprit_mod=dup_id,
                raw_log=raw_log,
                log_file_path=log_file_path,
            )

        # 6. GLFW / OpenGL / Graphics Driver
        if "GLFW error 65542" in content or "Pixel format not accelerated" in content or "WGL:" in content:
            return CrashReport(
                exit_code=exit_code,
                title=tx("Graphics Driver / OpenGL Error", "Ekran Kartı / OpenGL Hatası", lang),
                severity="CRITICAL",
                diagnosis=(
                    tx("Minecraft failed to initialize OpenGL window (GLFW error 65542). Your GPU driver may lack OpenGL 3.2+ support.", "Minecraft OpenGL penceresi başlatamadı (GLFW hatası 65542). Ekran kartı sürücünüz güncel olmayabilir veya entegre grafik kartı yetersiz.", lang)
                ),
                suggested_action=(
                    tx("Update your graphics card driver (NVIDIA, AMD, or Intel) and ensure Minecraft runs on the dedicated GPU.", "Ekran kartı sürücünüzü (NVIDIA / AMD / Intel) güncelleyin ve Windows Grafik Ayarları'ndan Minecraft'ı Yüksek Performanslı GPU'ya atayın.", lang)
                ),
                raw_log=raw_log,
                log_file_path=log_file_path,
            )

        # 7. Corrupt Config File
        config_match = re.search(r"(?:JsonSyntaxException|MalformedJsonException).*?(?:config[/\\]([a-zA-Z0-9_\-\.]+))", content)
        if "JsonSyntaxException" in content and config_match:
            bad_cfg = config_match.group(1)
            return CrashReport(
                exit_code=exit_code,
                title=tx(f"Corrupted Config: {bad_cfg}", f"Bozuk Ayar Dosyası: {bad_cfg}", lang),
                severity="ERROR",
                diagnosis=(
                    tx(f"The configuration file '{bad_cfg}' is corrupted and has invalid JSON syntax.", f"'{bad_cfg}' ayar dosyası bozulmuş veya geçersiz JSON sözdizimine sahip.", lang)
                ),
                suggested_action=(
                    tx(f"Delete or rename 'config/{bad_cfg}' so Minecraft can regenerate clean defaults.", f"'config/{bad_cfg}' dosyasını silin veya adını değiştirin; oyun varsayılan ayarları yeniden oluşturacaktır.", lang)
                ),
                raw_log=raw_log,
                log_file_path=log_file_path,
            )

        # 8. JVM / Native Crash (EXCEPTION_ACCESS_VIOLATION / SIGSEGV)
        if "EXCEPTION_ACCESS_VIOLATION" in content or "SIGSEGV" in content or "fatal error has been detected" in content:
            return CrashReport(
                exit_code=exit_code,
                title=tx("JVM / Native Crash", "JVM / Yerel Çökme (Native Crash)", lang),
                severity="CRITICAL",
                diagnosis=(
                    tx("A fatal native memory access violation (SIGSEGV/0xc0000005) occurred in the JVM runtime or a native graphics library.", "Java Sanal Makinesi veya yerel bir grafik kütüphanesinde ölümcül bellek erişim hatası (0xc0000005) meydana geldi.", lang)
                ),
                suggested_action=(
                    tx("Update graphics drivers and ensure your Java version matches your Minecraft loader.", "Ekran kartı sürücülerinizi güncelleyin ve Java sürümünüzün Minecraft sürümüyle uyumlu olduğunu doğrulayın.", lang)
                ),
                raw_log=raw_log,
                log_file_path=log_file_path,
            )

        # 9. Fallback Generic Crash with snippet
        snippet_lines = []
        # Offline sessions always log authlib 401 / profile key pair errors; they never crash the game.
        benign = ("authlib", "MinecraftClientHttpException", "profile key pair", "Status: 401")
        for line in content.splitlines():
            if any(k in line for k in ("Exception:", "Error:", "FATAL", "Caused by:")) and not any(b in line for b in benign):
                snippet_lines.append(line.strip())
        snippet = "\n".join(snippet_lines[:3]) if snippet_lines else f"Process return code: {exit_code}"

        return CrashReport(
            exit_code=exit_code,
            title=tx("Game Crash Detected", "Oyun Çökmesi Tespit Edildi", lang),
            severity="ERROR",
            diagnosis=(
                tx(f"Minecraft terminated unexpectedly (Exit Code: {exit_code}).\n{snippet}", f"Minecraft beklenmedik biçimde kapandı (Çıkış Kodu: {exit_code}).\n{snippet}", lang)
            ),
            suggested_action=(
                tx("Inspect the full session log below or upload to mclo.gs for assistance.", "Aşağıdaki tam oturum logunu inceleyin veya destek almak için tek tıkla mclo.gs'e yükleyin.", lang)
            ),
            raw_log=raw_log,
            log_file_path=log_file_path,
            recognized=False,
        )

    @classmethod
    def disable_culprit_mod(cls, report: CrashReport) -> tuple[bool, str]:
        if not report.culprit_path or not os.path.exists(report.culprit_path):
            return False, "File not found."

        try:
            disabled_path = report.culprit_path + ".disabled"
            if os.path.exists(disabled_path):
                os.remove(disabled_path)
            os.rename(report.culprit_path, disabled_path)
            report.culprit_path = disabled_path
            report.can_auto_fix = False
            return True, os.path.basename(disabled_path)
        except Exception as e:
            return False, str(e)

    @classmethod
    def sanitize_log(cls, log_content: str) -> str:
        """Redacts Windows/Unix usernames, tokens, and session identifiers before public upload."""
        if not log_content:
            return ""
        s = log_content
        # 1. Windows & Unix user directory paths (escape backslashes in replacement string)
        s = re.sub(r'(?i)([a-z]:[\\/]+(?:users|documents and settings)[\\/]+)[^\\/\r\n:;,"\']+', r'\g<1><user>', s)
        s = re.sub(r'(?i)(?<![a-z]:)(/(?:home|users)/[^\\/\s:;,]+)', r'/home/<user>', s)
        s = re.sub(r'(?im)^(USERNAME=).*$', r'\g<1><user>', s)  # Java's own crash file lists the environment
        # 2. Auth tokens, access tokens, bearer headers
        s = re.sub(r'(?i)(bearer\s+)[a-zA-Z0-9_\-\.]{20,}', r'\g<1><redacted_token>', s)
        s = re.sub(r'(?i)([\?&]?(?:access_token|sessionToken|token|auth)=)[a-zA-Z0-9_\-\.]{16,}', r'\g<1><redacted>', s)
        # Minecraft up to 1.12 logs "(Session ID is token:<access token>:<uuid>)"
        s = re.sub(r'(?i)(session id is\s+)[^\s)]+', r'\g<1><redacted>', s)
        # 3. Minecraft launcher argument session IDs
        s = re.sub(r'(?i)(--uuid[\s=,]+)[a-f0-9\-]{32,36}', r'\g<1><redacted_uuid>', s)
        s = re.sub(r'(?i)(--accessToken[\s=,]+)[^\s,\]]+', r'\g<1><redacted_token>', s)
        s = re.sub(r'(?i)("(?:access_?token|refresh_?token)"\s*:\s*")[^"]+', r'\g<1><redacted>', s)
        return s

    @classmethod
    def upload_to_mclogs(cls, log_content: str) -> Optional[dict]:
        """Upload log to open-source mclo.gs service and return URL."""
        if not log_content or not log_content.strip():
            return None
        url = "https://api.mclo.gs/1/log"
        sanitized = cls.sanitize_log(log_content)
        try:
            from version_info import __version__
            r = requests.post(
                url,
                data={"content": sanitized[:350000]},
                headers={"User-Agent": f"VegaLauncher/{__version__}"},
                timeout=15,
            )
            if r.status_code == 200:
                data = r.json()
                if data.get("success"):
                    return {"url": data.get("url"), "raw": data.get("raw"), "id": data.get("id")}
        except Exception as e:
            print(f"[CrashAnalyzer] upload_to_mclogs failed: {e}")
        return None


class McloGsUploadThread(QThread):
    upload_finished = Signal(bool, object)

    def __init__(self, log_content: str, parent=None):
        super().__init__(parent)
        self.log_content = log_content

    def run(self):
        try:
            res = CrashAnalyzer.upload_to_mclogs(self.log_content)
            if res and res.get("url"):
                self.upload_finished.emit(True, res)
            else:
                self.upload_finished.emit(False, "Service rejected or unavailable.")
        except Exception as e:
            self.upload_finished.emit(False, str(e))


class VegaCrashDetectiveModal(QDialog):
    """
    Modern obsidian-surfaced Game Crash Detective modal dialog.
    Presents intelligent diagnosis, one-click culprit mod quarantine,
    mclo.gs pastebin upload, and syntax-highlighted error logs.
    """
    mod_disabled = Signal(str)

    def __init__(self, report: CrashReport, parent=None, lang: str = "tr"):
        super().__init__(parent)
        self.report = report
        self.lang = lang
        self._upload_thread = None

        self.setWindowTitle(tx("Crash Detective", "Kaza Dedektifi"))
        self.setWindowFlags(Qt.Dialog | Qt.WindowCloseButtonHint)
        self.resize(760, 560)
        self.setMinimumSize(640, 480)

        self.setStyleSheet("""
            QDialog {
                background-color: #121218;
                color: #F8FAFC;
                font-family: 'Segoe UI', sans-serif;
            }
            QLabel {
                background: transparent;
                color: #F8FAFC;
            }
            QTabWidget::pane {
                border: 1px solid #282834;
                background-color: #161620;
                border-radius: 8px;
            }
            QTabBar::tab {
                background-color: #1A1A24;
                color: #94A3B8;
                font-size: 11px;
                font-weight: 600;
                padding: 6px 14px;
                margin-right: 4px;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
            }
            QTabBar::tab:selected {
                background-color: #182B52;
                color: #8CC4F5;
                font-weight: bold;
                border: 1px solid #24427F;
                border-bottom: none;
            }
            QPushButton {
                background-color: #22222E;
                color: #E2E8F0;
                font-size: 11px;
                font-weight: 600;
                border: 1px solid #333344;
                border-radius: 6px;
                padding: 6px 14px;
            }
            QPushButton:hover {
                background-color: #2D2D3E;
                color: #FFFFFF;
                border-color: #444458;
            }
            QLineEdit {
                background-color: #1A1A24;
                color: #F8FAFC;
                border: 1px solid #2E2E3E;
                border-radius: 6px;
                padding: 4px 8px;
                font-size: 11px;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        # Header: Danger Title + Exit Code Badge
        header = QHBoxLayout()
        header.setSpacing(10)

        title_lbl = QLabel(f"⚠️  {self.report.title}", self)
        title_lbl.setStyleSheet("font-size: 16px; font-weight: 800; color: #F87171;")
        header.addWidget(title_lbl, 1)

        code_badge = QLabel(tx(f"Exit Code: {self.report.exit_code}", f"Çıkış Kodu: {self.report.exit_code}"), self)
        code_badge.setStyleSheet("background: rgba(239, 68, 68, 0.18); color: #FCA5A5; border: 1px solid rgba(239, 68, 68, 0.35); border-radius: 4px; padding: 3px 8px; font-size: 10px; font-weight: 700;")
        header.addWidget(code_badge)
        layout.addLayout(header)

        # Diagnosis Banner Box
        diag_box = QFrame(self)
        diag_box.setStyleSheet("background-color: rgba(30, 20, 28, 0.85); border: 1.5px solid #EF4444; border-radius: 8px; padding: 4px;")
        diag_layout = QVBoxLayout(diag_box)
        diag_layout.setContentsMargins(12, 10, 12, 10)
        diag_layout.setSpacing(6)

        self.diag_desc = QLabel(self.report.diagnosis, diag_box)
        self.diag_desc.setWordWrap(True)
        self.diag_desc.setStyleSheet("color: #FECACA; font-size: 12px; font-weight: 600; line-height: 1.4;")
        diag_layout.addWidget(self.diag_desc)

        action_hint = QLabel(f"💡 {self.report.suggested_action}", diag_box)
        action_hint.setWordWrap(True)
        action_hint.setStyleSheet("color: #FDE047; font-size: 11px; font-weight: 600;")
        diag_layout.addWidget(action_hint)

        layout.addWidget(diag_box)

        # Tabs: Tab 1 (Log Viewer) & Tab 2 (Details)
        self.tabs = QTabWidget(self)

        # Tab 1: Highlighted Log Console
        log_tab = QWidget()
        log_layout = QVBoxLayout(log_tab)
        log_layout.setContentsMargins(8, 8, 8, 8)
        log_layout.setSpacing(6)

        # Filter row
        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        search_lbl = QLabel(tx("Filter:", "Filtrele:"), log_tab)
        search_lbl.setStyleSheet("color: #94A3B8; font-size: 11px;")
        search_row.addWidget(search_lbl)

        self.log_search_input = QLineEdit(log_tab)
        self.log_search_input.setPlaceholderText(tx("Search error or mod name...", "Hata veya mod adı ara..."))
        self.log_search_input.textChanged.connect(self._filter_log_view)
        search_row.addWidget(self.log_search_input, 1)
        log_layout.addLayout(search_row)

        self.log_text_edit = QTextEdit(log_tab)
        self.log_text_edit.setReadOnly(True)
        self.log_text_edit.setStyleSheet("""
            QTextEdit {
                background-color: #0B0B10;
                color: #CBD5E1;
                border: 1px solid #1E1E28;
                border-radius: 6px;
                font-family: 'Consolas', 'Courier New', monospace;
                font-size: 11px;
                line-height: 1.3;
            }
        """)
        self._populate_highlighted_log(self.report.raw_log)
        log_layout.addWidget(self.log_text_edit, 1)

        self.tabs.addTab(log_tab, tx("Session Log", "Oturum Logu"))
        layout.addWidget(self.tabs, 1)

        # Action Buttons Row
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        # One-click Auto-fix button if culprit detected
        if self.report.can_auto_fix and self.report.culprit_path:
            self.fix_btn = QPushButton(
                tx(f"🚨 Disable Culprit ({self.report.culprit_file})", f"🚨 Suçlu Modu Kapat ({self.report.culprit_file})"),
                self
            )
            self.fix_btn.setCursor(Qt.PointingHandCursor)
            self.fix_btn.setStyleSheet("""
                QPushButton {
                    background-color: #DC2626;
                    color: white;
                    font-weight: bold;
                    border: 1px solid #B91C1C;
                    border-radius: 6px;
                    padding: 6px 14px;
                }
                QPushButton:hover {
                    background-color: #EF4444;
                }
            """)
            self.fix_btn.clicked.connect(self._on_disable_culprit_clicked)
            btn_row.addWidget(self.fix_btn)

        # mclo.gs upload button
        self.btn_mclogs = QPushButton(tx("🌐 Upload to mclo.gs", "🌐 mclo.gs'e Yükle ve Link Al"), self)
        self.btn_mclogs.setCursor(Qt.PointingHandCursor)
        self.btn_mclogs.clicked.connect(self._on_upload_mclogs_clicked)
        btn_row.addWidget(self.btn_mclogs)

        # Copy log button
        btn_copy = QPushButton(tx("📋 Copy Log", "📋 Logu Kopyala"), self)
        btn_copy.setCursor(Qt.PointingHandCursor)
        btn_copy.clicked.connect(self._on_copy_clicked)
        btn_row.addWidget(btn_copy)

        # Open logs folder
        if self.report.log_file_path:
            btn_open_folder = QPushButton(tx("📁 Open Logs Folder", "📁 Log Klasörünü Aç"), self)
            btn_open_folder.setCursor(Qt.PointingHandCursor)
            btn_open_folder.clicked.connect(self._on_open_folder_clicked)
            btn_row.addWidget(btn_open_folder)

        btn_row.addStretch()

        btn_close = QPushButton(tx("Close", "Kapat"), self)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.close)
        btn_row.addWidget(btn_close)

        layout.addLayout(btn_row)

    def _populate_highlighted_log(self, text: str):
        self.log_text_edit.clear()
        if not text:
            self.log_text_edit.setPlainText("No log lines available.")
            return

        cursor = self.log_text_edit.textCursor()
        lines = text.splitlines()

        fmt_fatal = QTextCharFormat()
        fmt_fatal.setForeground(QColor("#EF4444"))
        fmt_fatal.setFontWeight(QFont.Bold)

        fmt_warn = QTextCharFormat()
        fmt_warn.setForeground(QColor("#FBBF24"))

        fmt_info = QTextCharFormat()
        fmt_info.setForeground(QColor("#94A3B8"))

        fmt_normal = QTextCharFormat()
        fmt_normal.setForeground(QColor("#E2E8F0"))

        for line in lines:
            # Minecraft writes "[Render thread/WARN]", other tools "[WARN]"
            if any(k in line for k in ("FATAL]", "ERROR]", "Exception:", "Caused by:")):
                cursor.insertText(line + "\n", fmt_fatal)
            elif "WARN]" in line:
                cursor.insertText(line + "\n", fmt_warn)
            elif "INFO]" in line:
                cursor.insertText(line + "\n", fmt_info)
            else:
                cursor.insertText(line + "\n", fmt_normal)

        sb = self.log_text_edit.verticalScrollBar()
        if sb and os.path.basename(self.report.log_file_path or "") == "latest.log":  # a crash report has its exception at the top
            sb.setValue(sb.maximum())

    def _filter_log_view(self, query: str):
        q = query.strip().lower()
        if not q:
            self._populate_highlighted_log(self.report.raw_log)
            return

        filtered_lines = [
            line for line in self.report.raw_log.splitlines()
            if q in line.lower()
        ]
        self._populate_highlighted_log("\n".join(filtered_lines))

    def _on_disable_culprit_clicked(self):
        ok, res = CrashAnalyzer.disable_culprit_mod(self.report)
        if ok:
            ui_sound("levelup")
            if hasattr(self, "fix_btn"):
                self.fix_btn.setEnabled(False)
                self.fix_btn.setText(tx("✓ Disabled", "✓ Devre Dışı Bırakıldı"))
                self.fix_btn.setStyleSheet("background-color: #059669; color: white; border: none; border-radius: 6px; padding: 6px 14px;")
            self.diag_desc.setText(
                tx(f"Culprit mod '{self.report.culprit_file}' has been safely renamed to '{res}'. You can launch the game again!", f"Suçlu mod '{self.report.culprit_file}' güvenle '{res}' olarak adlandırıldı. Oyunu tekrar başlatabilirsiniz!")
            )
            self.mod_disabled.emit(self.report.culprit_file or "")
        else:
            QMessageBox.warning(self, tx("Error", "Hata"), res)

    def _on_upload_mclogs_clicked(self):
        self.btn_mclogs.setEnabled(False)
        self.btn_mclogs.setText(tx("Uploading...", "Yükleniyor..."))

        self._upload_thread = McloGsUploadThread(self.report.raw_log, parent=self)

        def _on_done(success: bool, data_or_err):
            self.btn_mclogs.setEnabled(True)
            if success and isinstance(data_or_err, dict) and data_or_err.get("url"):
                url = data_or_err["url"]
                self.btn_mclogs.setText(tx("✓ Link Copied!", "✓ Link Kopyalandı!"))
                QApplication.clipboard().setText(url)
                QMessageBox.information(
                    self,
                    tx("Log Uploaded", "Log Yüklendi"),
                    tx(f"Log uploaded successfully to mclo.gs!\n\nLink copied to clipboard:\n{url}", f"Log mclo.gs'e başarıyla yüklendi!\n\nLink panoya kopyalandı:\n{url}")
                )
            else:
                self.btn_mclogs.setText(tx("🌐 Upload to mclo.gs", "🌐 mclo.gs'e Yükle ve Link Al"))
                QMessageBox.warning(
                    self,
                    tx("Upload Failed", "Yükleme Başarısız"),
                    tx("Could not upload log to mclo.gs. Check your internet connection.", "Log mclo.gs'e yüklenemedi. İnternet bağlantınızı kontrol edin.")
                )

        self._upload_thread.upload_finished.connect(_on_done)
        self._upload_thread.start()

    def _on_copy_clicked(self):
        txt = (
            f"=== VEGA CRASH REPORT ===\n"
            f"Title: {self.report.title}\n"
            f"Exit Code: {self.report.exit_code}\n"
            f"Diagnosis: {self.report.diagnosis}\n"
            f"Suggested Action: {self.report.suggested_action}\n"
            f"Culprit Mod: {self.report.culprit_mod or 'None'}\n\n"
            f"=== SESSION LOG ===\n"
            f"{CrashAnalyzer.sanitize_log(self.report.raw_log)}\n"  # pasted into chats; no names or tokens
        )
        QApplication.clipboard().setText(txt)
        ui_sound("pop")
        QMessageBox.information(self, tx("Copied", "Kopyalandı"), tx("Report copied to clipboard!", "Rapor panoya kopyalandı!"))

    def _on_open_folder_clicked(self):
        if self.report.log_file_path and os.path.exists(self.report.log_file_path):
            safe_open_path(os.path.dirname(self.report.log_file_path))

    def _cleanup_worker(self):
        if getattr(self, "_upload_thread", None):
            park_thread(self._upload_thread, self._upload_thread.upload_finished)
            self._upload_thread = None

    def reject(self):
        self._cleanup_worker()
        super().reject()

    def closeEvent(self, event):
        self._cleanup_worker()
        super().closeEvent(event)
