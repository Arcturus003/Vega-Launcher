# server_widget.py ve ui_components.py Bölme — Uygulama Planı

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Yüklü Modlar panelini `ui_components.py`'den, `ServerWidget`'ın metotlarını ve `__init__` sayfalarını `server_widget.py`'den ayrı modüllere taşımak; davranış birebir aynı.

**Architecture:** Panel düz modüle taşınır (yeniden export yok, import satırları güncellenir). `ServerWidget` metotları `__init__`'siz mixin'lere taşınır; `__init__`'teki 6 sayfa bloğu parametresiz `_build_*_page` metotlarına çıkarılıp aynı sırayla çağrılır. Yeni test yazılmaz; doğrulama 282 test + AST kontrolleri + kullanıcının el ile kontrolüyle yapılır.

**Tech Stack:** Python 3.14 (sistem `python`), PySide6, unittest (`python tests/run_tests.py`).

**Spec:** `docs/superpowers/specs/2026-11-21-server-widget-and-ui-components-split-design.md`

## Global Constraints

- Davranış, UI, QSS, metin, ses değişikliği yok. Diff = taşıma + import (Task 3: + metot sarmalama ve çağrı satırları). Bulunan hata not edilir, düzeltilmez.
- Testler yalnızca `python tests/run_tests.py`; beklenen `Ran 282 tests` ve `OK`. `unittest discover`/`pytest` yasak.
- Yeni modüller `main`'i ve `server_widget`'ı import etmez.
- Test gövdeleri değişmez; yalnızca import satırları (Task 1).
- Her task sonunda **dur**: kullanıcıya el ile denenecek ekranları bildir, onay gelmeden commit atma.
- `credentials.json`, `token.json`, `launcher_config.json`, `CLAUDE.md.bak` stage edilmez; `git add` yalnızca adı geçen dosyalarla. `main.spec` git'te izlenmez (yerel düzenleme).
- Commit mesajı sonu: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`

## Review Focus

Yeni test yazılmadığı için her madde sahibi task'ta bir kontrol komutuyla sabitlenir:

1. **Modül düzeyi önbellek/sabit kopyası:** `_RE_*`, `_FORMAT_NAME_CACHE`, `_SCREENSHOT_ICON_CACHE` panel ile birlikte taşınmazsa veya iki yerde kalırsa ad çözümü bozulur ya da önbellek ikiye bölünür (Task 1, AST tanımsız-ad taraması + `grep -c`).
2. **Import döngüsü:** `installed_mods` önce import edildiğinde açılış (Task 1: `python -c "import installed_mods; import ui_components"` ve ters sıra).
3. **Mixin ad çakışması:** `ServerWidget` + 4 mixin arasında aynı metot adı MRO ile sessizce birini seçer (Task 2/3 AST kontrolü).
4. **Sayfa yaratılma ve sinyal bağlama sırası:** `__init__`'in çağrı sırası orijinal bölüm sırasıyla aynı olmalı; aksi halde sekme indeksleri ve slot sırası kayar (Task 3 metin karşılaştırması).
5. **`set_language`/`set_theme` sayfa widget'larına erişimi:** sayfa metotları `self.` öznitelik adlarını değiştirmemeli (Task 3 öznitelik kümesi karşılaştırması).

---

### Task 1: Yüklü Modlar paneli → `installed_mods.py`

**Files:**
- Create: `installed_mods.py`
- Modify: `ui_components.py` (55–1396 bloğu kaldırılır), `main.py:44`, `main.spec`
- Modify (yalnız import satırları): `tests/test_backup_manager.py:12`, `tests/test_content_browser.py:21,112`, `tests/test_core.py:58`, `tests/test_customization_system.py:32,468,488`, `tests/test_localization_en.py:17`, `tests/test_profiles.py:8`, `tests/test_repeated_click_guards.py:26`, `tests/test_sound_manager.py:7,66`

**Interfaces:**
- Produces: `installed_mods` modülünde `_format_mod_display_name`, `WorldBackupThread`, `WorldScannerThread`, `ModItemWidget`, `InstalledModsPanel`, `_RE_LOADER`…`_RE_API`, `_FORMAT_NAME_CACHE`, `_SCREENSHOT_ICON_CACHE`. `ui_components`'ta kalan: `safe_open_path`, `_LAST_OPEN_TIMES`, `_FONTS_LOADED`, `_ensure_minecraft_fonts`, `UserCard`, `NavButton`, `NavBar`, `PlayButton`, `ActionBar`.

- [ ] **Step 1: Başlangıç** — `python tests/run_tests.py` → `Ran 282 tests … OK`.
- [ ] **Step 2: Blok taşı** — `ui_components.py` satır 55 (`_RE_LOADER` tanımının önündeki boş satır) ile 1396 (`InstalledModsPanel` sonu) arası aynen `installed_mods.py`'ye. Kesin sınırları taşımadan önce `grep -n "^_RE_LOADER\|^class UserCard" ui_components.py` ile doğrula.
- [ ] **Step 3: İmport başlığı** — ölçülmüş: Qt'den `QFont QFrame QHBoxLayout QLabel QLineEdit QListWidget QListWidgetItem QMessageBox QPushButton QSizePolicy QThread QVBoxLayout QWidget Qt Signal`; `os`, `re`; `from ui_components import safe_open_path, _ensure_minecraft_fonts`. Fonksiyon içi import'lar olduğu gibi.
- [ ] **Step 4: Import satırları** — `main.py:44` → `from ui_components import NavBar, ActionBar, safe_open_path` + `from installed_mods import InstalledModsPanel`. Testlerde (yukarıdaki satırlar) taşınan adlar `installed_mods`'tan, kalanlar `ui_components`'tan import edilir; karışık satırlar ikiye bölünür (ör. `test_customization_system.py:32` → `from installed_mods import InstalledModsPanel` + `from ui_components import NavBar, ActionBar`).
- [ ] **Step 5: Temizlik ve spec** — `ui_components.py`'de artık kullanılmayan import'ları AST Load taramasıyla kaldır. `main.spec` `hiddenimports` → `'installed_mods',`.
- [ ] **Step 6: Kontroller**
  - `python -c "import installed_mods, ui_components"` ve `python -c "import ui_components, installed_mods"` → çıktısız.
  - `grep -c "_RE_\|_FORMAT_NAME_CACHE\|_SCREENSHOT_ICON_CACHE" ui_components.py` → `0`.
  - `grep -rn "from ui_components import.*\(InstalledModsPanel\|ModItemWidget\|WorldBackupThread\|WorldScannerThread\|_format_mod_display_name\)" --include=*.py . | grep -v "worktrees\|\.agents"` → boş.
  - AST: taşınan tanımlar `git show HEAD:ui_components.py` ile özdeş; tanımsız ad taraması `installed_mods.py` ve `ui_components.py`'de temiz.
- [ ] **Step 7: Testler** — `Ran 282 tests … OK`.
- [ ] **Step 8: Dur, kullanıcı kontrolü** — bir profilin Yüklü Modlar paneli: mod listesi ve ad biçimlendirme, aç/kapa, sil, arama; dünyalar listesi ve dünya yedeği; ekran görüntüleri klasörü; alt aksiyon çubuğu ve sol navigasyon.
- [ ] **Step 9: Commit** — `git add installed_mods.py ui_components.py main.py tests/`, mesaj `refactor: move installed mods panel out of ui_components`.

### Task 2: `ServerWidget` metotları → üç mixin

**Files:**
- Create: `server_console.py`, `server_lifecycle.py`, `server_content.py`
- Modify: `server_widget.py`, `main.spec`

**Interfaces:**
- Produces: `class ServerConsoleMixin`, `class ServerLifecycleMixin`, `class ServerContentMixin` — `__init__`'siz, sınıf özniteliksiz. `class ServerWidget(ServerConsoleMixin, ServerLifecycleMixin, ServerContentMixin, QWidget)`. Metot listeleri spec Birim 2'de; imzalar aynen.
- `server_content.py`'nin ihtiyaç duyduğu `BackupThread`, `RestoreThread`, `ProfileSelectDialog`, `get_base_dir`, `detect_server_loader_and_version` `server_widget.py`'de tanımlı ve mixin `server_widget`'ı import edemez. **Karar:** bu beş tanım `server_content.py`'ye taşınır ve `server_widget.py` onları `from server_content import ...` ile yeniden import eder (testler `from server_widget import ProfileSelectDialog` yapıyor; `server_widget` içi kullanımlar da var). Döngü oluşmaz: `server_content` `server_widget`'ı import etmez.

- [ ] **Step 1: Taşı** — 14 + 9 + 15 metodu (spec listeleri) aynen ilgili mixin'e; 5 modül düzeyi tanımı `server_content.py`'ye.
- [ ] **Step 2: İmport başlıkları** — ölçülmüş bağımlılıklar:
  - console: Qt `QColor QDialog QHBoxLayout QLabel QLineEdit QListWidgetItem QPushButton QVBoxLayout Qt`; `ServerConsoleParser`, `ServerProcessCoordinator`; `re`.
  - lifecycle: `MinecraftServerThread`, `QTimer`, `ServerProcessCoordinator`, `SoundManager`, `os`.
  - content: `BackupManager`, `ModrinthDownloadThread`, `ModrinthSearchThread`, `QInputDialog QListWidgetItem QMessageBox QProgressDialog Qt`, `RuntimeProvisioner`, `ServerInstance`, `ServerProperties`, `ServerSoftwareDialog`, `SoundManager`, `os`, `re` + taşınan 5 tanımın kendi bağımlılıkları (AST taramasıyla).
  - Kaynak modüller `server_widget.py:1-28` import satırlarıyla aynı.
- [ ] **Step 3: Sınıf, re-export, spec** — `server_widget.py`: üç mixin import'u, taban sınıf listesi, `from server_content import BackupThread, RestoreThread, ProfileSelectDialog, get_base_dir, detect_server_loader_and_version`. Kullanılmaz hâle gelen import'ları AST ile kaldır, ama testlerin `server_widget`'tan aldığı `ServerProperties`, `ServerInstance`, `ServerWidget`, `ProfileSelectDialog` ve `sw.SoundManager` erişimi korunur. `main.spec` → `'server_console'`, `'server_lifecycle'`, `'server_content'`.
- [ ] **Step 4: Kontroller**
  - `python -c "import main, server_widget as s; assert s.ProfileSelectDialog and s.ServerProperties and s.ServerInstance and s.SoundManager"` → çıktısız.
  - `grep -n "import server_widget\|from server_widget\|import main\|from main\|def __init__" server_console.py server_lifecycle.py server_content.py` → yalnızca `server_content.py`'deki taşınan sınıfların (`ProfileSelectDialog`, `BackupThread`, `RestoreThread`) kendi `__init__`'leri.
  - AST: `ServerWidget`'ın 55 metodu (server_widget + 3 mixin) HEAD ile özdeş, ad çakışması yok; taşınan 5 tanım özdeş; tanımsız ad taraması 4 dosyada temiz.
  - Patch denetimi: `grep -rn 'patch("server_widget\.' tests/` → taşınan metotlarda aranan ad mock'lanıyorsa hedefi mixin modülüne çevir (ad iki modülde de kullanılıyorsa ikisi de).
- [ ] **Step 5: Testler** — `Ran 282 tests … OK`.
- [ ] **Step 6: Dur, kullanıcı kontrolü** — sunucu başlat/durdur ve zorla durdur; konsol filtreleri ve komut; oyuncu listesi, op, mesaj; yedek al ve geri yükle; Modrinth'ten mod indir; `server.properties` kaydet; profil içe aktararak yeni sunucu kur; yazılım seçme penceresi; sunucu klasörünü aç.
- [ ] **Step 7: Commit** — `git add server_console.py server_lifecycle.py server_content.py server_widget.py`, mesaj `refactor: split ServerWidget methods into mixins`.

### Task 3: `__init__` sayfaları → `server_pages.py`

**Files:**
- Create: `server_pages.py`
- Modify: `server_widget.py` (`__init__` içindeki `# 1. Sayfa` … `self.stacked_widget.addWidget(page_modlar)` aralığı), `main.spec`

**Interfaces:**
- Consumes: Task 2'nin taban sınıf listesi.
- Produces: `class ServerPagesMixin` — `_build_control_page(self)`, `_build_console_page(self)`, `_build_settings_page(self)`, `_build_players_page(self)`, `_build_backups_page(self)`, `_build_mods_page(self)`; hepsi `None` döner. `class ServerWidget(ServerPagesMixin, ServerConsoleMixin, ServerLifecycleMixin, ServerContentMixin, QWidget)`.

- [ ] **Step 1: Ölçüm** — taşımadan önce AST ile 6 bölümün (sınırlar: `# N. Sayfa` yorum satırları; 6. bölüm `self.stacked_widget.addWidget(page_modlar)` satırında biter) başka bir bölümde veya `__init__`'in kalanında okunan yerel değişken tanımlayıp tanımlamadığını kontrol et. Beklenen: yok. Varsa **dur, BLOCKED bildir** (tahminle `self.`'e çevirme).
- [ ] **Step 2: Taşı** — her bölümün satırları (yorum satırı dahil) aynı girintiyle ilgili metodun gövdesine; `__init__`'te bölümün yerine tek satır `self._build_<ad>_page()`. Bölüm ↔ metot: 1 Kontrol Paneli → control, 2 Konsol → console, 3 Ayarlar → settings, 4 Oyuncular → players, 5 Yedekler → backups, 6 Modlar/Eklentiler → mods.
- [ ] **Step 3: İmport başlığı ve spec** — `server_pages.py` başlığı AST taramasıyla (bölümlerin kullandığı Qt sınıfları vb.); `server_widget.py`'de kullanılmaz hâle gelen import'lar AST ile kaldırılır; `main.spec` → `'server_pages'`.
- [ ] **Step 4: Kontroller**
  - Metin özdeşliği: HEAD'deki `__init__`'in 6 bölüm satırları, yeni 6 metodun gövde satırlarının (def satırı hariç) sırayla birleşimine birebir eşit (boşluk dahil) — kısa bir python karşılaştırmasıyla.
  - Sıra: yeni `__init__`'teki 6 `self._build_*_page()` çağrısı 1→6 sırasında ve orijinal bölüm konumunda; `__init__`'in kalan satırları HEAD'dekiyle aynı.
  - Öznitelik kümesi: HEAD `__init__`'inde atanan `self.<ad>` kümesi = yeni `__init__` + 6 metotta atanan küme.
  - AST: `ServerWidget` + 4 mixin arasında ad çakışması yok; `__init__` dışındaki metotlar HEAD ile özdeş; tanımsız ad taraması temiz.
- [ ] **Step 5: Testler** — `Ran 282 tests … OK`.
- [ ] **Step 6: Dur, kullanıcı kontrolü** — sunucu ekranının 6 sekmesini sırayla aç, görünüm ve düğmeler aynı; Kontrol Panelindeki mini konsol, RAM ayarı ve kaynak göstergesi; TR↔EN dil değişimi; tema değişimi.
- [ ] **Step 7: Commit** — `git add server_pages.py server_widget.py`, mesaj `refactor: extract ServerWidget pages into ServerPagesMixin`.

### Task 4: Harita ve son kontrol

- [ ] **Step 1: CLAUDE.md** — mevcut "Kod haritası" maddesine ekle: `installed_mods.py` (Yüklü Modlar paneli) · `server_widget.py` (sunucu ekranı iskeleti, liste/seçim, tema/dil) · `server_pages.py` (6 sunucu sekmesinin kurulumu) · `server_console.py` (konsol, oyuncular) · `server_lifecycle.py` (başlat/durdur/izleme) · `server_content.py` (sunucu kurma, ayarlar, yedekler, Modrinth). CLAUDE.md git'te izlenmez; yerel düzenleme.
- [ ] **Step 2:** `python -m graphify update .` → hatasız.
- [ ] **Step 3:** `wc -l server_widget.py ui_components.py installed_mods.py server_pages.py server_console.py server_lifecycle.py server_content.py` çıktısını kullanıcıya ver.
- [ ] **Step 4: Dur** — kullanıcıdan `.exe` derleyip sunucu ekranını ve Yüklü Modlar panelini denemesini iste.
