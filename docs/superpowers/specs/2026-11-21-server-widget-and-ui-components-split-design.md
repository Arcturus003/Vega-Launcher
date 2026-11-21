# server_widget.py ve ui_components.py Bölme — Tasarım

Tarih: 2026-11-21 · Durum: onay bekliyor · Önceki iş: `2026-11-21-main-split-and-test-layout-design.md` (aynı yöntem)

## Amaç ve neden

Geliştirme hızı: sunucu ekranında veya "Yüklü Modlar" panelinde bir değişiklik için okunması gereken kodu küçültmek. Ayrıca sıradaki proje (sunucuya profil eşleştirme) arayüzünü sunucu ekranına ekleyecek; o işin `server_widget.py`'nin küçük ve sayfa sayfa ayrılmış hâline yazılması hedefleniyor. **Uygulamanın davranışı, görünümü ve metinleri değişmez.**

Ölçüm (commit `0d0b537`):
- `server_widget.py` 2.427 satır. `ServerWidget` tek sınıf, 55 metot, 2.261 satır. **`__init__` tek başına 900 satır** (168–1067) ve sunucu ekranının 6 sayfasını tek blokta kuruyor.
- `ui_components.py` 1.881 satır. Bunun ~1.270 satırı Yüklü Modlar paneli (`InstalledModsPanel` 1.028 satır, `ModItemWidget`, `WorldBackupThread`, `WorldScannerThread`, `_format_mod_display_name`).
- `__init__` bölümleri arasında yerel değişken bağımlılığı ölçüldü (AST): 6 sayfa bloğu yerel değişkenler açısından birbirinden **bağımsız**. Bölümler arası tek ortak yerel değişken `main_layout` (giriş → Sol Panel, Sağ İçerik); bu iki bölüm `__init__`'te kalır. `__init__` içinde 16 lambda ve 4 iç fonksiyon var; hepsi kendi bölümünün yerellerini kullanıyor.

## Hedefler
- Yüklü Modlar panelini `ui_components.py`'den ayırmak.
- `ServerWidget` metotlarını konu mixin'lerine taşımak.
- `ServerWidget.__init__`'teki 6 sayfa bloğunu ayrı `_build_*_page` metotlarına çıkarmak.
- Her birimden sonra `python tests/run_tests.py` → `Ran 282 tests … OK`.

## Hedef dışı
- Davranış, UI, QSS, metin, ses değişikliği; hata düzeltmesi (bulunan hata not edilir).
- Metinlerin sözlüğe taşınması (sıradaki proje).
- `ServerWidget`'ı ayrı `QWidget` alt bileşenlerine bölmek (sayfaları ayrı sınıf yapmak). Sayfalar `ServerWidget` içinde metot olarak kalır.
- Yeni test yazmak.

## Anti-hedefler
- Bir sayfanın widget'larının yaratılma veya sinyal bağlanma sırasının değişmesi (Qt'de bağlantı sırası slot çağrı sırasını belirler).
- Bir mock'un sessizce etkisiz kalıp headless testte gerçek pencere/thread açması.
- Döngüsel import.

## Yaklaşımlar
1. **A — Yalnızca taşıma:** mixin'ler + panel ayırma. `server_widget.py` ~1.300 satır; 900 satırlık `__init__` kalır.
2. **B — A + `__init__` sayfalarını metotlara çıkarma (seçilen):** `server_widget.py` ~350 satır. Sayfa blokları birebir taşınmaz, metot gövdesine alınır; ölçüm bunu güvenli kılıyor (sayfalar arası yerel değişken yok). Kullanıcı B'yi seçti.

## Birimler (sırayla; her biri sonunda kullanıcı el ile kontrol eder, onaydan sonra commit)

### Birim 1 — Yüklü Modlar paneli → `installed_mods.py`
Taşınır (birebir): `_format_mod_display_name`, `WorldBackupThread`, `WorldScannerThread`, `ModItemWidget`, `InstalledModsPanel` (ui_components.py 67–1396 aralığındaki bu tanımlar).
- `ui_components.py`'de kalır: `safe_open_path`, `_LAST_OPEN_TIMES` (ve `safe_open_path`'in kullandığı diğer modül düzeyi adlar), `_ensure_minecraft_fonts`, `UserCard`, `NavButton`, `NavBar`, `PlayButton`, `ActionBar`.
- `installed_mods.py`, `safe_open_path` ve `_ensure_minecraft_fonts`'u `ui_components`'tan import eder.
- **Yeniden export yapılmaz** (karar): `ui_components` → `installed_mods` → `ui_components` döngüsü, `installed_mods` önce import edildiğinde `ImportError` verir. Bunun yerine taşınan adları import eden satırlar `installed_mods`'a çevrilir: `main.py:44` ve testlerdeki import satırları (`test_backup_manager`, `test_content_browser`, `test_core`, `test_customization_system`, `test_localization_en`, `test_profiles`, `test_repeated_click_guards`, `test_sound_manager`). Test **gövdeleri** değişmez; yalnızca import satırları.
- `patch("ui_components.os.startfile")` ve `ui_components._LAST_OPEN_TIMES` kullanan test geçerli kalır: `safe_open_path`'in global'leri hâlâ `ui_components` modülü.
- Kullanıcı kontrolü: bir profilin Yüklü Modlar paneli (mod listesi, aç/kapa, sil, dünyalar ve yedek, ekran görüntüleri klasörü), alt aksiyon çubuğu ve navigasyon.

### Birim 2 — `ServerWidget` metotları → üç mixin
Desen önceki işle aynı: `__init__`'siz, sınıf özniteliksiz mixin; `class ServerWidget(ServerConsoleMixin, ServerLifecycleMixin, ServerContentMixin, QWidget)`. Metotlar birebir taşınır.
- `server_console.py` → `ServerConsoleMixin`: `_classify_log`, `_passes_log_filter`, `_format_log_html`, `_on_filter_toggled`, `_refilter_consoles`, `log`, `send_command`, `send_mini_command`, `refresh_player_list`, `on_player_joined`, `on_player_left`, `toggle_op_player`, `send_message_to_player`, `execute_player_command`.
- `server_lifecycle.py` → `ServerLifecycleMixin`: `start_server`, `_do_start_server`, `stop_server`, `_arm_force_stop`, `_start_stop_watchdog`, `_on_stop_watchdog_timeout`, `on_server_stopped`, `force_kill_server`, `_update_resource_usage`.
- `server_content.py` → `ServerContentMixin`: `import_client_profile`, `create_new_server`, `load_server_properties`, `save_server_properties`, `refresh_backup_list`, `take_backup`, `on_backup_finished`, `restore_backup`, `on_restore_finished`, `search_modrinth`, `on_search_finished`, `download_modrinth_project`, `on_download_finished`, `open_software_dialog`, `open_server_folder`.
- `server_widget.py`'de kalır: `__init__`, `is_running`, `set_theme`, `set_language`, `cleanup`, `delete_server`, yapılandırma/profil/instance yardımcıları, sunucu listesi ve seçimi, dosya izleyici, `copy_server_address`, `update_dashboard_cards`, `ProfileSelectDialog`, `BackupThread`, `RestoreThread`, `get_base_dir`, `detect_server_loader_and_version`.
- Testlerin `from server_widget import ServerProperties, ServerInstance, ServerWidget, ProfileSelectDialog` ve `sw.SoundManager` erişimleri bozulmamalı: bu adlar `server_widget`'ta import edilmiş/tanımlı kalır.
- Patch denetimi: `grep -rn 'patch("server_widget\.' tests/` ile taşınan metotlarda aranan bir ad mock'lanıyorsa hedef ilgili mixin modülüne çevrilir; ad iki modülde de kullanılıyorsa ikisi de patch'lenir (önceki işin kuralı). Bugün böyle bir patch yok.
- Kullanıcı kontrolü: sunucu başlat/durdur (zorla durdurma dahil), konsol filtreleri ve komut gönderme, oyuncu listesi/op/mesaj, yedek al/geri yükle, Modrinth'ten mod indir, `server.properties` kaydet, profil içe aktararak yeni sunucu kur.

### Birim 3 — `__init__` sayfaları → `server_pages.py` (`ServerPagesMixin`)
`__init__`'teki 6 bölüm (`# 1. Sayfa: Kontrol Paneli` … `# 6. Sayfa: Modlar/Eklentiler`) şu metotlara taşınır, imzalar parametresiz: `_build_control_page(self)`, `_build_console_page(self)`, `_build_settings_page(self)`, `_build_players_page(self)`, `_build_backups_page(self)`, `_build_mods_page(self)`.
- Her bölümün satırları metot gövdesine **olduğu gibi** konur (girinti aynı kalır, çünkü `__init__` gövdesiyle metot gövdesi aynı seviyede). Bölümün sonunda sayfayı `self.stacked_widget`'a ekleyen satır neyse bölümle birlikte taşınır.
- `__init__` bu altı metodu **orijinal sırayla**, orijinal bölümlerin durduğu yerde çağırır. Giriş, Sol Panel, Sağ İçerik (`self.stacked_widget` oluşturma), dosya izleyici, sekme bağlama ve sonrası `__init__`'te kalır.
- Bölümler arası paylaşılan yerel değişken ölçümde yok; builder taşımadan önce aynı ölçümü tekrar yapar ve bir yerel değişken çıkarsa durup controller'a bildirir (tahminle `self.`'e çevirmez).
- `ServerWidget` taban sınıflarına `ServerPagesMixin` eklenir. Mixin'deki metot adları `SettingsPageMixin`'deki `_build_settings_page` ile çakışmaz (farklı sınıflar); ama `ServerWidget` ve dört mixin arasında ad çakışması olmamalı (AST ile kontrol).
- Kullanıcı kontrolü: sunucu ekranının 6 sekmesini sırayla aç; her sekmede görünüm ve düğmeler eskisiyle aynı; TR↔EN dil değişimi (`set_language` sayfa widget'larına `self.` üzerinden erişir); tema değişimi.

## Her birim için kabul kontrol listesi
- [ ] `python tests/run_tests.py` → `OK`, test sayısı 282.
- [ ] `python -c "import main"` hatasız; yeni modüllerde `import main`/`from main` ve `import server_widget` yok (yeni modüller `server_widget`'ı import etmez).
- [ ] AST kontrolü: Birim 1 ve 2'de taşınan tanımlar HEAD ile özdeş; Birim 3'te `ServerWidget`'ın `__init__` dışındaki metotları değişmemiş, altı yeni metodun gövdeleri birleştirildiğinde eski `__init__`'in ilgili satırlarıyla aynı.
- [ ] Tanımsız ad taraması (AST) yeni ve değişen dosyalarda temiz.
- [ ] `main.spec` `hiddenimports`'a yeni modüller eklendi (dosya git'te izlenmiyor; yerel değişiklik).
- [ ] Kullanıcı el ile kontrolü yaptı ve onayladı; ancak sonra commit.

Son birimden sonra: `CLAUDE.md` kod haritasına yeni dosyalar eklenir, `python -m graphify update .` çalıştırılır, kullanıcı `.exe` derleyip sunucu ekranını dener.

## Builder'a bırakılanlar
- Mixin'lere taşınan metotların import başlıkları (AST taramasıyla).
- Sınırda kalan bir metodun hangi mixin'e gideceği; şüphede `server_widget.py`'de bırak.
- Taşıma sonrası `server_widget.py` / `ui_components.py`'de kullanılmaz hâle gelen import'ların temizliği (AST ile doğrulanarak).
