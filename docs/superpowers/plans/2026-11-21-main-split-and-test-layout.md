# main.py Bölme ve Test Düzeni — Uygulama Planı

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `main.py`'den ~2.800 satırı üç modüle taşımak ve denetim-sürümü test dosyalarını konu dosyalarına dağıtmak; davranış birebir aynı kalacak.

**Architecture:** Bağımsız sınıflar (diyaloglar) düz modüle taşınır ve `main.py`'de yeniden import edilir. `VegaLauncher` metotları mixin sınıflarına satır satır taşınır (`class VegaLauncher(SettingsPageMixin, LaunchFlowMixin, QMainWindow)`). Yeni test yazılmaz (spec kapsam dışı); doğrulama mevcut 282 test + yapısal kontrol komutlarıyla yapılır.

**Tech Stack:** Python 3.14 (sistem `python`), PySide6, unittest (`python tests/run_tests.py`).

**Spec:** `docs/superpowers/specs/2026-11-21-main-split-and-test-layout-design.md`

## Global Constraints

- Davranış, UI, QSS, metin değişikliği yok. Diff = taşıma + import. Taşırken bulunan hata not edilir, düzeltilmez.
- Testler yalnızca `python tests/run_tests.py` ile; `unittest discover`/`pytest` doğrudan çalıştırılmaz. Beklenen: `Ran 282 tests` ve `OK`.
- Yeni modüller `main`'i import etmez (döngüsel import yasak).
- Taşınan her public ad `main.py`'de yeniden import edilir; `from main import X` yapan testler değişmeden çalışır.
- Her task sonunda **dur**: kullanıcıya el ile denenecek ekranları bildir, onay gelmeden commit atma ve sonraki task'a geçme (spec: el ile kontrol kullanıcıda).
- Commit'lerde `credentials.json`, `token.json`, `launcher_config.json`, `CLAUDE.md.bak` stage edilmez; `git add` yalnızca adı geçen dosyalarla.
- Commit mesajı sonu: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`

## Review Focus

Spec yeni test yazmayı kapsam dışı bıraktığı için bu maddeler test yerine sahibi olan task'ta bir kontrol komutuyla sabitlenir:

1. **Etkisiz mock:** `patch("main.X")` ile mock'lanan bir isim, taşınan kod tarafından yeni modülde aranırsa test gerçek diyalog/thread açar ve headless'ta takılır. Bugün tüm `patch("main.…")` hedefleri `main.py`'de kalan metotları test ediyor (`install_engine_for_profile`, `handle_dungeons_download`, `add_profile`, `handle_cli_args`, ModrinthBrowser akışları); her task bu durumun korunduğunu kontrol eder (Task 1/3/4 Step "patch denetimi").
2. **Font bayrağı kopyası:** `_MAIN_FONTS_LOADED` `main.py`'de yeniden export edilirse bayatlamış kopya oluşur. Yalnızca `load_custom_fonts` re-export edilir (Task 1).
3. **Mixin çözümü:** `MagicMock(spec=VegaLauncher)` + `VegaLauncher.metot(mock)` kalıbı kalıtılan metotlarla çalışmalı; mixin'ler `__init__` tanımlamaz (Task 3/4 hasattr kontrolü).
4. **Döngüsel import:** yeni modülde `import main`/`from main` olmamalı (her task'ta grep).
5. **Sürüm yükseltme aracı:** `release_helper.py` `__version__`'ı `main.py`'de regex ile arıyor; sabitler taşınınca "Could not find __version__" ile release kırılır. Task 3 Step 2'deki `get_current_version` kontrolü bunu sabitler.
6. **Paketleme:** yeni modüller `main.spec` `hiddenimports`'a eklenir; `.exe` kontrolü kullanıcının son el ile kontrolünde (Task 5).

---

### Task 1: Diyaloglar → `profile_dialogs.py`

**Files:**
- Create: `profile_dialogs.py`
- Modify: `main.py:63-1517` (blok kaldırılır), `main.py:1-61` (import'lar), `main.spec:12-37`

**Interfaces:**
- Produces: `profile_dialogs` modülünde `TokenValidationThread`, `EditProfileDialog`, `AddProfileDialog`, `ProfileWidget`, `VegaInstallModal`, `EndermanInstallModal` (= `VegaInstallModal`), `CustomProgressOverlay`, `load_custom_fonts(base_dir=None)`, `_MAIN_FONTS_LOADED`. `main.py` bunları (bayrak hariç) `from profile_dialogs import (...)` ile yeniden import eder. Task 4 `TokenValidationThread`'i `profile_dialogs`'tan import eder.

- [ ] **Step 1: Başlangıç ölçümü** — Run: `python tests/run_tests.py` → `Ran 282 tests … OK`. Farklıysa dur ve kullanıcıya bildir.
- [ ] **Step 2: Blok taşı** — `main.py` satır 63–1517'yi (`TokenValidationThread`'den `load_custom_fonts` sonuna kadar) aynen `profile_dialogs.py`'ye taşı. Satır 1201–1207'deki `from content_browser import (DetailPanel, ModrinthBrowser, ContentBrowserPanel, _MODRINTH_CACHE, _MODRINTH_CACHE_TTL)` bloğu bu aralıkta; onu `main.py`'nin üst import bölümünde bırak (main'in kendi kullanımı ve `from main import DetailPanel, ModrinthBrowser` testleri için).
- [ ] **Step 3: Yeni modülün import'ları** — taşınan kodun kullandığı (ölçülmüş) isimler: Qt'den `QCheckBox QColor QComboBox QDialog QFileDialog QFontDatabase QFormLayout QFrame QGridLayout QHBoxLayout QLabel QLineEdit QListWidget QListWidgetItem QMessageBox QProgressBar QPushButton QSize QSizePolicy QSpinBox QTabWidget QThread QVBoxLayout QWidget Qt Signal`; projeden `AuthenticationVault`, `DEFAULT_META_PROVIDER`, `MetaFetchWorker`, `PrismInstanceImporter`, `InstanceImportWorkerThread`, `PrismInstanceInfo`, `RuntimeProvisioner`, `SoundManager`, `theme_manager`; stdlib `os`, `sys`. Kaynak modüller `main.py:28-61`'deki import satırlarıyla aynı.
- [ ] **Step 4: main.py re-export ve temizlik** — `main.py`'ye `from profile_dialogs import (TokenValidationThread, EditProfileDialog, AddProfileDialog, ProfileWidget, VegaInstallModal, EndermanInstallModal, CustomProgressOverlay, load_custom_fonts)` ekle. `main.py`'de artık hiç kullanılmayan import'ları kaldır (pyflakes yoksa her ismi `grep -c` ile say; şüphede bırak).
- [ ] **Step 5: main.spec** — `hiddenimports` listesine `'profile_dialogs',` ekle.
- [ ] **Step 6: Yapısal kontroller**
  - `python -c "import main, profile_dialogs; assert main.AddProfileDialog is profile_dialogs.AddProfileDialog; assert not hasattr(main, '_MAIN_FONTS_LOADED')"` → çıktısız.
  - `grep -n "import main\|from main" profile_dialogs.py` → boş.
- [ ] **Step 7: Patch denetimi** — `grep -rn 'patch("main\.' tests/ | grep -v 'main\.os\|main\.QMessageBox\|main\.QTimer'` → her satırdaki ismin, test edilen metodun bulunduğu modülde (hâlâ `main.py`) aranıyor olduğunu doğrula. `CustomProgressOverlay` ve `AddProfileDialog` `main.py`'de re-export edildiği ve onları çağıran `handle_dungeons_download`/`add_profile` `main.py`'de kaldığı için mevcut patch'ler geçerli.
- [ ] **Step 8: Testler** — `python tests/run_tests.py` → `Ran 282 tests … OK`.
- [ ] **Step 9: Dur, kullanıcı kontrolü** — Kullanıcıya bildir: `python main.py` aç; profil ekle (Prism içe aktarma sekmesi dahil), profil düzenle, profil kartı görünümü, bir kurulum modalı. Onay bekle.
- [ ] **Step 10: Commit**
```bash
git add profile_dialogs.py main.py main.spec
git commit -m "refactor: move profile dialogs out of main.py"
```

### Task 2: Test düzeni

**Files:**
- Delete: `tests/test_audit_fixes.py`, `tests/test_audit_fixes_v2.py`, `tests/test_audit_fixes_v4.py`, `tests/test_audit_fixes_v7.py`, `tests/test_audit_fixes_v9.py`, `tests/test_audit_ponytail_fixes.py`, `tests/test_audit_ponytail_v8.py` … `v13.py`
- Create (yalnızca içerik çıkanlar): `tests/test_profiles.py`, `tests/test_launch_flow.py`, `tests/test_settings.py`, `tests/test_updater.py`, `tests/test_auth.py`
- Modify (varsa buraya ekle): `tests/test_server_instance.py`, `tests/test_content_browser.py`, `tests/test_sound_manager.py` (yoksa oluştur), mevcut diğer konu dosyaları

**Interfaces:**
- Consumes: Task 1 (testler `from main import …` ile çalışmaya devam eder; import satırları değişmez).
- Produces: denetim-sürümü dosyası kalmamış `tests/`; Task 3/4'ün patch denetimi bu yeni dosya adları üzerinden yapılır.

- [ ] **Step 1: Eşleme tablosu** — Her denetim dosyasındaki her test metodu için hedef konu dosyasını, metodun test ettiği kod alanına göre seç (hangi modül/metot çağrılıyor). `test_audit_fixes_v9.py`'deki sınıflar (`TestGameLaunchPipeline`, `TestServerConsoleParser`, `TestAuthenticationVault`, `TestPlaytimeTrackerSafety`, `TestDungeonsModsResolver`, `TestServerProcessCoordinator`, `TestSoundManagerSafeHelpers`) bütün olarak taşınır. Tabloyu commit mesajının gövdesine koy (eski dosya → yeni dosya), geçmiş izlenebilsin.
- [ ] **Step 2: Taşı** — Metot gövdelerine dokunma. Konu dosyalarında sınıf adı `Test<Konu>` (örn. `TestProfiles`); birden çok kaynak sınıfın `setUp`/`setUpClass`/modül düzeyi yardımcıları (ör. `QApplication` oluşturma) farklıysa, kaynak sınıfı ayrı sınıf olarak koru (`TestProfilesFromV2` değil, anlamlı ad: `TestProfileDialogGuards`).
- [ ] **Step 3: Sayım** — `python tests/run_tests.py` → `Ran 282 tests … OK`. Sayı farklıysa kayıp/çift metodu bul (taşımadan önce/sonra `grep -c "    def test_"` toplamı).
- [ ] **Step 4: Kalıntı kontrolü** — `ls tests | grep -i audit` → boş.
- [ ] **Step 5: Dur, kullanıcı kontrolü** — Kullanıcıya eşleme tablosunu göster; uygulama kodu değişmediği için el ile ekran kontrolü gerekmez. Onay bekle.
- [ ] **Step 6: Commit** — `git add -A tests/` (önce `git status --short tests/` ile yalnızca test dosyaları olduğunu doğrula), mesaj: `test: regroup audit-version tests by domain`.

### Task 3: Ayarlar sayfası → `settings_page.py` (mixin)

**Files:**
- Create: `settings_page.py`
- Modify: `main.py` (satır numaraları Task 1 sonrası kayar; metot adlarıyla bul), `main.spec`

**Interfaces:**
- Produces: `class SettingsPageMixin:` — `__init__` yok, sınıf özniteliği yok. Metotlar (aynı imzalarla): `_build_settings_page(self)`, `_refresh_temurin_ui(self)`, `_install_temurin_manual(self, major: int)`, `_refresh_account_status_label(self)`, `_on_theme_changed(self)`, `_on_particles_toggled(self, checked)`, `_on_particle_preset_changed(self)`, `_on_particle_opacity_changed(self, value)`, `_on_sounds_toggled(self, checked)`, `_on_volume_changed(self, value)`, `_test_sound(self)`, `_on_winsize_changed(self)`, `_on_settings_changed(self)`, `_apply_ram_to_all_profiles(self)`, `_browse_java_path(self)`, `_settings_login_microsoft(self)`, `_settings_logout_microsoft(self)`, `_choose_custom_bg(self)`, `_reset_custom_bg(self)`, `_clear_launcher_cache(self)`, `_manual_check_updates(self)`.
- `main.py`: `class VegaLauncher(SettingsPageMixin, QMainWindow)`. `apply_language`, `apply_theme` ve diğerleri `main.py`'de kalır.

- [ ] **Step 1: Taşı** — Yukarıdaki 21 metodu (`_build_settings_page`'den `_on_settings_changed` sonuna kadar olan bitişik blok + `_apply_ram_to_all_profiles`'tan `_manual_check_updates` sonuna kadar olan bitişik blok; arada kalan `apply_language` taşınmaz) aynen `SettingsPageMixin`'e taşı.
- [ ] **Step 2: Sürüm sabitleri → `version_info.py`** — Taşınan kod `__version__`/`__author__` kullanıyor (ayarlar etiketi, güncelleme kontrolü; Task 4'te `_continue_launch`) ve yeni modül `main`'i import edemez (`python main.py` ile çalışınca modül adı `__main__`; `import main` dosyayı ikinci kez yükler). `main.py:1-4` dört satırı (`__app_name__`, `__author__`, `__version__`, `__copyright__`) `version_info.py`'ye taşı; `main.py` başına `from version_info import __app_name__, __author__, __version__, __copyright__`. `main.__version__` okuyanlar (`launch_pipeline.py:59`, `tests/test_audit_ponytail_fixes.py:447`) re-export sayesinde değişmez. Sürümü **metin olarak** `main.py`'den okuyan/yazan araçları `version_info.py`'ye çevir:
  - `.claude/skills/build_vega_launcher/scripts/release_helper.py:60-95` ve `.agents/skills/build_vega_launcher/scripts/release_helper.py` aynı satırlar (`main_py` yolu ve hata mesajı; regex aynı kalır). Bu iki dosya git'te izlenmiyor — commit'e girmez, kullanıcıya ayrıca bildir.
  - `.claude/skills/build_vega_launcher/SKILL.md:78`, `.agents/skills/build_vega_launcher/SKILL.md` aynı madde, `RELEASING.md:4,11,29`, `setup.iss:1` yorum satırı: `main.py` → `version_info.py`.
  - Kontrol: `python -c "import sys; sys.path.insert(0,'.claude/skills/build_vega_launcher/scripts'); import release_helper as r; print(r.get_current_version())"` → `2.0.5` (fonksiyon adı farklıysa dosyadaki satır 59'daki adı kullan).
- [ ] **Step 2b: Import'lar** — ölçülmüş bağımlılıklar: Qt'den `QCheckBox QComboBox QDialog QFileDialog QFrame QGridLayout QHBoxLayout QLabel QLineEdit QMessageBox QProgressDialog QPushButton QScrollArea QSlider QSpinBox QVBoxLayout QWidget Qt`; `MicrosoftLoginDialog` (`auth_window`), `safe_open_path` (`ui_components`), `theme_manager`, `os`, `__version__`, `__author__` (`version_info`). Metotların fonksiyon içi import'ları (ör. `RuntimeInstallThread`) olduğu gibi kalır.
- [ ] **Step 3: Sınıf tanımı** — `main.py`: `from settings_page import SettingsPageMixin`; `class VegaLauncher(SettingsPageMixin, QMainWindow):`. `main.spec` `hiddenimports`'a `'settings_page'`, `'version_info'` ekle.
- [ ] **Step 4: Yapısal kontroller**
  - `python -c "import main; V=main.VegaLauncher; assert all(hasattr(V,m) for m in ['_build_settings_page','_on_settings_changed','_manual_check_updates']); assert 'SettingsPageMixin' in [c.__name__ for c in V.__mro__]; assert main.__version__"` → çıktısız.
  - `grep -n "import main\|from main\|def __init__" settings_page.py` → boş.
- [ ] **Step 5: Patch denetimi** — Task 1 Step 7 komutu; ek olarak taşınan metotlardan birini test eden ve `main.X` patch'leyen test olmadığını doğrula (bugün yok: `QProgressDialog`/`RuntimeInstallThread` patch'i `install_engine_for_profile`'ı test ediyor, o `main.py`'de). Varsa hedefi `settings_page.X`'e çevir; isim iki modülde de kullanılıyorsa ikisini de patch'le.
- [ ] **Step 6: Testler** — `python tests/run_tests.py` → `Ran 282 tests … OK`.
- [ ] **Step 7: Dur, kullanıcı kontrolü** — Kullanıcıya bildir: Ayarlar sekmesini aç; tema/vurgu rengi değiştir, parçacık aç/kapa + preset + opaklık, ses aç/kapa + ses düzeyi + test sesi, pencere boyutu, RAM'i tüm profillere uygula, Java yolu seç, özel arka plan seç/sıfırla, önbellek temizle, güncelleme kontrolü, dil değiştir (TR↔EN, ayar sayfası metinleri). Onay bekle.
- [ ] **Step 8: Commit** — `git add settings_page.py version_info.py main.py main.spec RELEASING.md setup.iss`, mesaj: `refactor: move settings page into SettingsPageMixin`.

### Task 4: Başlatma akışı → `launch_flow.py` (mixin)

**Files:**
- Create: `launch_flow.py`
- Modify: `main.py` (`on_launch_error`'dan `on_game_closed` sonuna kadar bitişik blok; Task 1 öncesi 4582–5093), `main.spec`

**Interfaces:**
- Consumes: `TokenValidationThread` (Task 1, `profile_dialogs`), `__version__` (Task 3, `version_info`).
- Produces: `class LaunchFlowMixin:` — `__init__` yok. Metotlar: `on_launch_error(self, msg: str = "")`, `on_play(self)`, `_on_token_validated(self, res, pid, pdata)`, `_continue_launch(self, pid, pdata)`, `_download_temurin_and_continue(self, pid, pdata, req_major: int)`, `_do_launch(self, options, version, mc_dir, pid, pdata)`, `on_game_started(self)`, `on_game_closed(self, pid, elapsed_seconds)`. İç içe fonksiyonlar (`_launch_after_vanilla`, `_on_java_dl_finished`) ebeveynleriyle gelir. `handle_dungeons_download` ve iç fonksiyonları (`update_dl`, `on_finished`, `_on_download_state`) **taşınmaz** (Dungeons akışı, `main.CustomProgressOverlay` patch'li testi var).
- `main.py`: `class VegaLauncher(SettingsPageMixin, LaunchFlowMixin, QMainWindow)`.

- [ ] **Step 1: Taşı** — 8 metodu aynen `LaunchFlowMixin`'e taşı.
- [ ] **Step 2: Import'lar** — ölçülmüş bağımlılıklar: `DownloadVanillaThread` (`vanilla_thread`), `MicrosoftLoginDialog`, `PlaytimeTrackerThread`, `RuntimeProvisioner`, `TokenValidationThread` (`profile_dialogs`), Qt'den `QDialog QMessageBox QProgressDialog QTimer Qt`, `__version__` (`version_info`), `os`, `subprocess`, `traceback`. Fonksiyon içi import'lar olduğu gibi kalır.
- [ ] **Step 3: Sınıf tanımı ve spec** — `main.py` import + taban sınıf listesi; `main.spec` `hiddenimports`'a `'launch_flow'`.
- [ ] **Step 4: Yapısal kontroller**
  - `python -c "import main; V=main.VegaLauncher; assert all(hasattr(V,m) for m in ['on_play','_continue_launch','on_game_closed','handle_dungeons_download'])"` → çıktısız.
  - `grep -n "import main\|from main\|def __init__" launch_flow.py` → boş.
- [ ] **Step 5: Patch denetimi** — Task 3 Step 5 ile aynı; `QTimer`/`QProgressDialog`/`QMessageBox` hem `main.py` hem `launch_flow.py`'de kullanıldığından, taşınan metotları test eden bir `patch("main.<isim>")` varsa `launch_flow.<isim>` de patch'lenir.
- [ ] **Step 6: Testler** — `python tests/run_tests.py` → `Ran 282 tests … OK`.
- [ ] **Step 7: Dur, kullanıcı kontrolü** — Kullanıcıya bildir: Vanilla bir profili başlat ve kapat (oynama süresi güncellenmeli); Java'sı eksik bir sürümde otomatik Java indirme yolu; oturum süresi dolmuşsa giriş penceresi; `--launch <profil>` CLI ile başlatma. Onay bekle.
- [ ] **Step 8: Commit** — `git add launch_flow.py main.py main.spec`, mesaj: `refactor: move launch flow into LaunchFlowMixin`.

### Task 5: Harita ve son kontrol

**Files:**
- Modify: `CLAUDE.md`, `.claude/rules/testing.md` yalnızca dosya adı referansı varsa

- [ ] **Step 1: CLAUDE.md haritası** — mevcut maddelerin altına:
```markdown
- Kod haritası: `main.py` (pencere iskeleti, navigasyon, profil listesi, tema/dil, Dungeons) · `profile_dialogs.py` (profil ekle/düzenle, kurulum/ilerleme modalları, font yükleme) · `settings_page.py` (Ayarlar sekmesi, `SettingsPageMixin`) · `launch_flow.py` (Oyna→token→Java→başlat→kapanış, `LaunchFlowMixin`) · `version_info.py` (sürüm sabitleri). Testler konu adlı: `tests/test_<konu>.py`.
```
- [ ] **Step 2: Grafik** — `python -m graphify update .` → hatasız.
- [ ] **Step 3: Satır sayısı raporu** — `wc -l main.py profile_dialogs.py settings_page.py launch_flow.py` çıktısını kullanıcıya ver (beklenen: `main.py` ~2.800 civarı).
- [ ] **Step 4: Dur, kullanıcı kontrolü** — Kullanıcıdan `build_vega_launcher` ile derleme alıp `.exe`'yi açmasını ve Ayarlar + Oyna akışını bir kez denemesini iste. Onay bekle.
- [ ] **Step 5: Commit** — `git add CLAUDE.md` (+ değiştiyse rules dosyası), mesaj: `docs: add code map for split main.py modules`.
