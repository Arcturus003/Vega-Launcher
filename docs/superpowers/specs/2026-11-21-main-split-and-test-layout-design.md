# main.py Bölme ve Test Düzeni — Tasarım

Tarih: 2026-11-21 · Durum: onay bekliyor

## Amaç ve neden

Geliştirme hızını kurtarmak: bir ajanın (ve geliştiricinin) bir değişiklik için okuması gereken kod miktarını, dolayısıyla token harcamasını azaltmak. Uygulamanın **hiçbir özelliği, davranışı veya görünümü değişmeyecek** — yalnızca kodun nerede durduğu değişir.

Ölçülen sorun (commit `0eab6c2`):
- `main.py` 5.635 satır. `VegaLauncher` sınıfı tek başına ~3.930 satır (satır 1518–5446), 138 metot: ayarlar sayfası, profil yönetimi, başlatma akışı, indirme/güncelleme.
- Profil diyalogları ve yardımcı pencereler aynı dosyada ~1.450 satır (satır 63–1517).
- 11 test dosyası (`test_audit_fixes*`, `test_audit_ponytail_*`, toplam ~1.900 satır) konuya göre değil denetim sürümüne göre adlandırılmış; çoğu tek dev sınıfta farklı alanları karıştırıyor. "X'in testi nerede?" her seferinde arama gerektiriyor.
- Test çıktısı zaten kısa (282 test, ~31 sn, 5 satır) — burada iş yok.

## Hedefler
- `main.py` içinden üç uyumlu parçayı ayrı modüllere taşımak.
- Denetim-sürümü test dosyalarını konu bazlı dosyalara dağıtmak.
- Her birimden sonra 282 testin tamamı geçmeli; test sayısı düşmemeli.

## Hedef dışı (bu iş kapsamında dokunulmaz)
- Davranış, UI, QSS, metin, ses, parçacık değişikliği yok. Hata "düzeltmesi" yok — taşırken bulunan hata not edilir, ayrı iş olur.
- `ui_components.py`, `server_widget.py`, `mod_manager.py` gibi diğer büyük dosyalar.
- `VegaLauncher`'ı mixin/servis mimarisine yeniden tasarlamak.
- Yeni test yazmak (yalnızca yer değiştirme ve patch hedefi güncelleme).

## Anti-hedefler (teknik olarak çalışsa bile başarısızlık sayılır)
- Bir testin mock'u sessizce devre dışı kalıp gerçek diyalog/thread açması (headless ortamda takılma).
- Paketlenmiş `.exe`'nin yeni modülü bulamaması.
- Tek seferde dev bir diff: birimler ayrı commit'ler olmalı.

## Kısıtlar
- PySide6 kuralları (`.claude/rules/pyside6.md`): thread referansları ve sinyal bağlantıları taşınırken aynen korunur.
- Testler yalnızca `python tests/run_tests.py` ile çalıştırılır.
- **Patch hedefleri:** testler `patch("main.CustomProgressOverlay")`, `patch("main.RuntimeInstallThread")`, `patch("main.QProgressDialog")`, `patch("main.ProjectDetailsThread")`, `patch("main.ModrinthSearchThread")` gibi isim-yerine-koyma patch'leri kullanıyor. Kod yeni modüle taşınınca bu isimler artık o modülde aranır; `main.X` patch'i etkisiz kalır. Taşınan kodun kullandığı her isim için patch hedefi yeni modüle (`profile_dialogs.X` vb.) güncellenmeli. Bir isim birden fazla modülde kullanılıyorsa (örn. `QProgressDialog` main.py'de 4 yerde geçiyor; Birim 3/4 sonrası farklı modüllere dağılabilir), test **o ismi kullanan her modülde** patch'ler; `grep -n "<İsim>" main.py profile_dialogs.py settings_page.py launch_flow.py` ile doğrulanır *(builder kararı)*. `patch("main.QMessageBox.warning")` ve `patch("main.os.path.exists")` sınıf/modül niteliğini değiştirdiği için her yerden etkilidir; bunlar dokunulmadan kalabilir ama tutarlılık için yeni modüle çevrilebilir.
- **Geriye uyumluluk:** testler `from main import AddProfileDialog, ProfileWidget, TokenValidationThread, EndermanInstallModal, DEFAULT_SETTINGS, ...` yapıyor. Taşınan her ad `main.py`'de yeniden import edilir (re-export), böylece mevcut importlar kırılmaz.
- **Paketleme:** `main.spec` `main.py`'den analiz başlatıyor; `main.py`'nin doğrudan import ettiği yeni modüller PyInstaller tarafından otomatik bulunur. Yine de mevcut düzene uymak için yeni modüller `hiddenimports` listesine eklenir.

## Yaklaşımlar
1. **A — Yalnızca main.py bölme:** en büyük token kazancı, en çok emek.
2. **B — Yalnızca ajan haritası:** CLAUDE.md'ye yön haritası + test yeniden adlandırma. Risk yok ama dosya büyük kaldığı için kazanç sınırlı.
3. **C — A + B'nin test düzeni (seçilen):** kaynak sorunu (dev dosya) ve "test nerede" sorununu birlikte çözer. Kullanıcı C'yi seçti.

## Birimler (sırayla, her biri ayrı commit)

### Birim 1 — Diyaloglar → `profile_dialogs.py`
Taşınır: `TokenValidationThread`, `EditProfileDialog`, `AddProfileDialog`, `ProfileWidget`, `VegaInstallModal` (+ `EndermanInstallModal` takma adı), `CustomProgressOverlay`, `load_custom_fonts` ve `_MAIN_FONTS_LOADED`.
- Bu sınıfların kullandığı importlar (Qt, `theme_manager`, `SoundManager`, `DEFAULT_META_PROVIDER`, `BANNER_PRESETS` vb.) yeni modüle kopyalanır; `main.py`'de artık kullanılmayanlar silinir.
- `_MAIN_FONTS_LOADED` global'i `load_custom_fonts` ile birlikte taşınır; bayrak tek modülde yaşar.
- `main.py` bunları re-export eder.

### Birim 2 — Test düzeni
11 denetim-sürümü dosyasındaki test metotları konu dosyalarına dağıtılır. Önerilen konu dosyaları (builder son halini metotların içeriğine bakarak belirler, mevcut konu dosyası varsa ona eklenir):
`test_profiles.py`, `test_launch_flow.py`, `test_settings.py`, `test_updater.py`, `test_server.py` (mevcut `test_server_*` ile birleşebilir), `test_auth.py`, `test_content_browser.py` (mevcut).
- `test_audit_fixes_v9.py` zaten alan bazlı sınıflara bölünmüş; sınıflar olduğu gibi ilgili dosyalara taşınır.
- Kabul: denetim-sürümü dosyası kalmaz; `Ran N tests` sayısı birim öncesiyle aynı (282).
- Geçmiş bilgisi kaybolmasın diye taşınan test sınıflarına/metotlarına dokunulmaz; isim değişikliği yalnızca dosya ve sınıf düzeyinde.

### Birim 3 — Ayarlar sayfası → `settings_page.py`
Taşınır: `_build_settings_page` (satır ~2163) ve yalnızca ayarlar sayfasına ait işleyiciler (`_make_settings_card`, `_add_field`, `_refresh_temurin_ui`, `_install_temurin_manual`, `_on_manual_done`, `_on_theme_changed`, `_on_particles_*`, `_on_sounds_toggled`, `_on_volume_changed`, `_test_sound`, `_on_winsize_changed`, `_on_settings_changed`, `_apply_ram_to_all_profiles`, `_browse_java_path`, `_settings_login/logout_microsoft`, `_choose/_reset_custom_bg`, `_clear_launcher_cache`, `_manual_check_updates`).
- **Biçim: mixin** (`class SettingsPageMixin:` ve `class VegaLauncher(SettingsPageMixin, QMainWindow)`). Neden: metotlar `self.*` üzerinden ana pencerenin durumuna sıkı bağlı; ayrı bir `QWidget`'a çevirmek davranış değişikliği riski taşır ve hedef dışıdır. Mixin, kodu satır satır taşımaya izin verir.
- `apply_language` ve `apply_theme` başka sayfaları da etkilediği için `main.py`'de kalır.

### Birim 4 — Başlatma ve indirme akışı → `launch_flow.py`
Taşınır (aynı mixin deseni, `LaunchFlowMixin`): `on_play`, `_on_token_validated`, `_continue_launch`, `_launch_after_vanilla`, `_download_temurin_and_continue`, `_on_java_dl_finished`, `_do_launch`, `on_game_started`, `on_game_closed`, `on_launch_error`, `update_dl`, `on_finished`, `_on_download_state`.
- Mevcut `launch_pipeline.py` saf mantık (UI'sız) olarak kalır; `launch_flow.py` UI tarafındaki orkestrasyondur. İkisi birleştirilmez.

### Kapanış — harita güncelleme
- `CLAUDE.md`'ye 4–5 satırlık "nerede ne var" bölümü: `main.py` (pencere iskeleti, navigasyon, profil listesi), `profile_dialogs.py`, `settings_page.py`, `launch_flow.py`, test konu dosyaları.
- `python -m graphify update .` ile grafik yenilenir.

## Her birim için kabul kontrol listesi
- [ ] `python tests/run_tests.py` → `OK`, test sayısı 282.
- [ ] `python -c "import main"` hatasız.
- [ ] Taşınan kodun kullandığı isimler için `patch("main.X")` hedefleri yeni modüle güncellendi (`grep -rn 'patch("main\.' tests/` ile kontrol).
- [ ] `python main.py` ile uygulama açılıyor; birimin ekranı elle bir kez açılıp kapatılıyor (Birim 1: profil ekle/düzenle; Birim 3: ayarlar sekmesi, tema/ses değiştir; Birim 4: bir profili başlat).
- [ ] Diff yalnızca taşıma + import içeriyor (mantık satırı değişmedi).

**El ile kontrolü kullanıcı yapar (kullanıcı kararı).** Ajan her birimde headless testler + `import main` geçince durur, kullanıcıya hangi ekranları deneyeceğini söyler ve onay bekler. Birim commit'i ve bir sonraki birime geçiş ancak kullanıcı onayından sonra yapılır.

Son birimden sonra ek olarak: `build_vega_launcher` ile bir derleme alınıp `.exe` açılır.

## Builder'a bırakılanlar
- Test metotlarının hangi konu dosyasına gideceği (içeriğe bakarak).
- Taşıma sırasında gereksizleşen importların temizlenmesi.
- Birim 3/4'te bir metodun ayarlar/başlatma sınırında kalması durumunda nerede duracağı — şüphede `main.py`'de bırak.
