# Profil Ekranı — Parça 2 (Mod Listesi) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Kurulu Modlar listesini okunur hâle getirmek: temiz mod adları, ekranı ezmeyen `AÇIK`/`KAPALI` butonları, filtre çipleri ve güncellenebilir modlarda rozet.

**Architecture:** Arayüz önce dosya adından hızlı bir tahminle çiziliyor (bugünkü davranış ve URL kodlamasının çözülmesi). Arka planda bir `QThread` jar içindeki metadata'yı okuyup satırları sinyalle güncelliyor. Başka bir `QThread` de Modrinth'e SHA-1 ile toplu güncelleme sorgusu atıyor. Bütün dosya ve ağ işleri ana thread'in dışında yapılıyor.

**Tech Stack:** Python 3.14, PySide6, `zipfile`, `tomllib`, `json`, `hashlib`, `urllib.parse.unquote`, `ModrinthAPI` (requests).

**Spec:** `docs/superpowers/specs/2026-11-22-profile-screen-redesign-design.md` (Hedefler 6–7, 12; "Parça 2"; "Yazarın kararları")

## Global Constraints

- **Arayüz yazıları mevcut hâlinde kalıyor.** `AÇIK`/`KAPALI` metni ve Minecraft fontu, `MODLAR`/`DÜNYALAR`/…, "Modlarda ara...", `KURULU MODLAR`, `Motor Kur (Forge/Fabric)` değişmiyor. Yeni çip etiketleri aynı büyük harf stilinde: `TÜMÜ`, `KAPALI`, `GÜNCELLEME VAR`.
- Yeni metinler `tx("English", "Türkçe")` ile yazılıyor.
- Thread kuralları (`.claude/rules/pyside6.md`): arayüz yalnızca sinyal ile güncelleniyor. Thread nesneleri panelde tutuluyor (`self._meta_thread`, `self._update_thread`). Bitiş sinyalleri `finished` olarak adlandırılmıyor. Her sinyal bir nesil sayacı (`gen`) taşıyor; eski bir profile ait sonuç gelirse yok sayılıyor.
- Renkler `theme_manager` temasından geliyor.
- Test: `QT_QPA_PLATFORM=offscreen python -m unittest tests.<modül> -v`, parça sonunda `python tests/run_tests.py`. Ağ testlerde her zaman mock'lanıyor.

## Review Focus

1. **Bozuk ya da şifreli jar.** `zipfile.BadZipFile`, boş toml veya geçersiz JSON çökmeye yol açmamalı; dosya adından yapılan tahmine düşülmeli. → Görev 1'de test var.
2. **Metadata okunurken profil değişiyor.** Eski profilin sonuçları yeni listeye yazılmamalı (nesil sayacı). → Görev 2'de test var.
3. **Ağ yok ya da Modrinth hata veriyor.** "GÜNCELLEME VAR" çipi ve rozetler gizli kalmalı, hata kutusu açılmamalı. → Görev 4'te test var.
4. **Mod açılıp kapatılınca dosya adı değişiyor** (`.disabled`). "KAPALI" sayısı ve filtre anında güncellenmeli, satırın adı kaybolmamalı. → Görev 3'te test var.
5. **`${file.jarVersion}` gibi yer tutucu sürümler** (Forge toml'unda sık görülüyor). Sürüm olarak gösterilmemeli; Manifest'teki `Implementation-Version` ya da dosya adı kullanılmalı. → Görev 1'de test var.

---

### Task 1: Mod adı ve sürümünü jar'dan okumak

**Files:**
- Create: `mod_metadata.py`
- Test: `tests/test_mod_metadata.py`

**Interfaces:**
- Produces: `read_jar_metadata(path: str) -> tuple[str, str] | None`. Dönen değer `(ad, sürüm)`. Okuma sırası:
  1. `META-INF/neoforge.mods.toml`
  2. `META-INF/mods.toml` (ilk `[[mods]]` girdisinin `displayName` ve `version` alanları)
  3. `fabric.mod.json`
  4. `quilt.mod.json` (`quilt_loader.metadata.name`, `quilt_loader.version`)

  `${...}` içeren sürüm yerine `META-INF/MANIFEST.MF` içindeki `Implementation-Version` kullanılıyor; o da yoksa sürüm boş. Hata durumunda `None` dönüyor.
- Produces: `display_name_for(path: str) -> tuple[str, str, bool]`. Dönen değer `(başlık, alt satır, bilinmiyor_mu)`.
  - Jar metadata'sı varsa → `(ad, "v<sürüm>" ya da "Mod", False)`.
  - Yoksa → `installed_mods._format_mod_display_name(unquote(dosya_adı))`.
  - Başlık yalnızca sayı ve boşluktan oluşuyorsa (`^\d+(?:[\s_-]+\d+)*$`) → `(tx("Unknown mod", "Bilinmeyen mod"), dosya_adı, True)`.
- Produces: `fast_display_name(filename: str) -> tuple[str, str, bool]`. Aynı yedek kural, jar açmadan (ilk çizim için).

- [ ] **Step 1: Failing testleri yaz.** Jar'ları `zipfile` ile geçici dizinde üret.

```python
def test_neoforge_toml(self):
    p = make_jar("a.jar", {"META-INF/neoforge.mods.toml": '[[mods]]\nmodId="sc"\ndisplayName="SecurityCraft"\nversion="1.10.2.1"\n'})
    self.assertEqual(read_jar_metadata(p), ("SecurityCraft", "1.10.2.1"))
def test_forge_placeholder_version_uses_manifest(self):
    p = make_jar("b.jar", {"META-INF/mods.toml": '[[mods]]\ndisplayName="Create"\nversion="${file.jarVersion}"\n',
                           "META-INF/MANIFEST.MF": "Manifest-Version: 1.0\nImplementation-Version: 6.0.4\n"})
    self.assertEqual(read_jar_metadata(p), ("Create", "6.0.4"))
def test_fabric_json(self): ...   # {"name": "Sodium", "version": "0.6.0"} -> ("Sodium", "0.6.0")
def test_quilt_json(self): ...    # quilt_loader.metadata.name / quilt_loader.version
def test_corrupt_jar_returns_none(self):  # b"not a zip" yazılmış dosya -> None
def test_bad_toml_returns_none(self):     # 'displayName = ' -> None
def test_url_encoded_filename_fallback(self):
    t, s, unknown = fast_display_name("%5B1.21.1%5D%20Security%20Craft%20v1.10.2.1.jar")
    self.assertNotIn("%", t); self.assertFalse(unknown)
def test_numeric_id_is_unknown(self):
    self.assertEqual(fast_display_name("1277995-9103929.jar"), ("Bilinmeyen mod", "1277995-9103929.jar", True))
def test_disabled_suffix_kept_out_of_name(self):
    self.assertEqual(fast_display_name("1277995-9103929.jar.disabled")[1], "1277995-9103929.jar")
```

- [ ] **Step 2: Testlerin başarısız olduğunu gör.** Run: `python -m unittest tests.test_mod_metadata -v`. Expected: `ModuleNotFoundError: mod_metadata`.
- [ ] **Step 3: `mod_metadata.py` dosyasını yaz.** `tomllib.loads` ve `json.loads` kullanılıyor. Bütün okuma `try/except (zipfile.BadZipFile, KeyError, ValueError, tomllib.TOMLDecodeError, OSError)` içinde.
- [ ] **Step 4: Testlerin geçtiğini gör.** Run aynı. Expected: PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: read mod display names from jar metadata"`

---

### Task 2: Metadata'yı arka planda okumak ve satırları güncellemek

**Files:**
- Modify: `installed_mods.py`: `ModItemWidget.__init__` (139-200), `refresh_list` (912-946), `_load_mod_batch` (948-983)
- Test: `tests/test_installed_mods_names.py` (yeni)

**Interfaces:**
- Consumes: `fast_display_name`, `display_name_for` (Görev 1).
- Produces: `ModMetadataThread(QThread)`, sinyali `names_ready = Signal(int, dict)`. Sinyal `(gen, {dosya_adı: (başlık, alt, bilinmiyor)})` taşıyor. Modül düzeyinde `_META_CACHE: dict[tuple[str, float, int], tuple]` önbelleği var; anahtar `(yol, mtime, boyut)`.
- Produces: `ModItemWidget.apply_display_name(title: str, subtitle: str, unknown: bool) -> None`. Bilinmeyen satırda alt satır eş aralıklı fontla, başlık `#94A3B8` renginde gösteriliyor. `name_lbl` tooltip'i her zaman dosya adını içeriyor.
- Produces: `InstalledModsPanel._on_names_ready(gen: int, names: dict) -> None`. `gen` eşleşmiyorsa hiçbir şey yapmıyor. Eşleşiyorsa satır widget'larını ve `item.data(Qt.UserRole)` arama metnini güncelliyor. Ad, `.disabled` sonekinden bağımsız anahtarlanıyor.

**Kararlar:** `ModItemWidget` ilk çizimde `fast_display_name` kullanıyor. `refresh_list` sonunda (mod varsa) `ModMetadataThread(self.current_dir, mods, gen)` başlatılıyor; önceki thread çalışıyorsa nesil sayacı onun sonucunu zaten geçersiz kılıyor.

- [ ] **Step 1: Failing testler**

```python
def test_rows_get_jar_names_after_thread(self):
    # tmp mods dir: "1277995-9103929.jar" (neoforge toml displayName="Create"), panel = InstalledModsPanel()
    panel.load_mods(mods_dir); drain_batches(panel)          # QTimer batch'lerini bitiren yardımcı
    t = panel._meta_thread; t.wait(5000); app.processEvents()
    w = first_row_widget(panel)
    self.assertEqual(w.name_lbl.text(), "Create")
    self.assertIn("create", panel.mod_list.item(0).data(Qt.UserRole))
def test_stale_generation_ignored(self):                     # Review Focus 2
    panel._on_names_ready(panel._mod_load_gen - 1, {"x.jar": ("Wrong", "", False)})
    self.assertNotEqual(first_row_widget(panel).name_lbl.text(), "Wrong")
```

- [ ] **Step 2: Başarısız olduğunu gör.** Run: `python -m unittest tests.test_installed_mods_names -v`.
- [ ] **Step 3: Uygula** (yukarıdaki kararlar).
- [ ] **Step 4: Geçtiğini gör**, ardından `python -m unittest tests.test_installed_mods_names tests.test_localization_en -v`.
- [ ] **Step 5: Commit.** `git commit -m "feat: load mod names from jar metadata in the background"`

---

### Task 3: Sade AÇIK/KAPALI, soluk çöp kutusu, filtre çipleri

**Files:**
- Modify: `installed_mods.py`: `ModItemWidget` (toggle/delete butonları, `toggle_mod`), `_get_toggle_styles` (621-694), arama satırı (396-428), `_filter_mods` (879-910)
- Create: `assets/icons/actions/trash.svg` (Parça 1'in ikon stiliyle)
- Test: `tests/test_installed_mods_names.py` (ekleme)

**Interfaces:**
- Produces: `InstalledModsPanel.mod_filter: str`, değerleri `"all" | "disabled" | "updates"`. Çipler `self.filter_chips: dict[str, QPushButton]` (checkable, aynı anda biri seçili). Etiketler `TÜMÜ N`, `KAPALI N`, `GÜNCELLEME VAR N`.
- Produces: `InstalledModsPanel._refresh_filter_counts() -> None`. `toggle_mod` sonrası ve her batch sonunda çağrılıyor.
- Changes: `_get_toggle_styles` → **on**: saydam zemin, 1px `primary` çerçeve, yazı `glow`. **off**: saydam zemin, 1px `#334155` çerçeve, yazı `#64748B`. Font ve metin aynı. Buton `72x26`. Ekranda dolgulu mor yalnızca OYNA kalıyor.
- Changes: `del_btn` metinsiz; `ui_icon("actions", "trash")`, saydam zemin, hover'da `rgba(239,68,68,0.2)`.

- [ ] **Step 1: Failing testler**

```python
def test_toggle_styles_are_outlined_not_filled(self):
    on, off = panel._get_toggle_styles()
    self.assertIn("background-color: transparent", on)
    self.assertNotIn(theme_manager.get_theme("electric_amethyst")["gradient_start"], on.split("QPushButton:hover")[0])
def test_toggle_keeps_original_text(self):  w.toggle_mod(); self.assertEqual(w.toggle_btn.text(), "KAPALI")
def test_filter_disabled_and_counts_update_on_toggle(self):   # Review Focus 4
    w.toggle_mod(); panel.filter_chips["disabled"].click()
    self.assertEqual(visible_rows(panel), 1); self.assertTrue(panel.filter_chips["disabled"].text().endswith("1"))
def test_updates_chip_hidden_until_results(self): self.assertTrue(panel.filter_chips["updates"].isHidden())
def test_delete_button_is_icon(self): self.assertEqual(w.del_btn.text(), ""); self.assertFalse(w.del_btn.icon().pixmap(16,16).isNull())
```

- [ ] **Step 2: Başarısız olduğunu gör.**
- [ ] **Step 3: Uygula.**
- [ ] **Step 4: Geçtiğini gör** ve `tests.test_customization_system` testini de çalıştır (tema testleri `_get_toggle_styles`'a dokunuyor olabilir).
- [ ] **Step 5: Commit.** `git commit -m "feat: outlined mod toggles, icon delete, mod filter chips"`

---

### Task 4: Modrinth güncelleme kontrolü ve rozet

**Files:**
- Modify: `mod_manager.py` (`ModrinthAPI`: yeni `check_version_updates`)
- Modify: `installed_mods.py` (`ModUpdateCheckThread`, rozet, "GÜNCELLEME VAR" çipi)
- Test: `tests/test_installed_mods_names.py` (ekleme), `tests/test_mod_update_check.py` (yeni)

**Interfaces:**
- Produces: `ModrinthAPI.check_version_updates(file_hashes: list[str], loaders: list[str] | None = None, game_versions: list[str] | None = None, algorithm: str = "sha1") -> dict`. Bu metot `POST {BASE_URL}/version_files/update` çağrısını `json={"hashes", "algorithm", "loaders", "game_versions"}` ve `timeout=30` ile yapıyor; hata durumunda `raise_for_status` ile exception fırlatıyor. Bu, `vega_mcp_server.py:1019` ve `legacy_mcp_server.py:775`'in zaten çağırdığı ama var olmayan metodu da tamamlıyor.
- Produces: `find_mod_updates(mods_dir: str, filenames: list[str], loader: str, mc_version: str, api=ModrinthAPI) -> dict[str, str]`. `mod_manager.py` içinde; dönen değer `{dosya_adı: yeni_sürüm_numarası}`. SHA-1 64 KB parça parça hesaplanıyor; yalnızca birincil dosyanın sha1'i farklı olanlar alınıyor (MCP ile aynı kural). `quilt` → `["quilt","fabric"]`, `vanilla`/boş → güncelleme yok (`{}`).
- Produces: `ModUpdateCheckThread(QThread)`, sinyali `updates_ready = Signal(int, dict)`. Exception olursa hiçbir sinyal yaymıyor. Panel sonucu `self._updates: dict[str, str]` olarak tutuyor ve `(current_dir, dir_mtime)` anahtarıyla oturum boyunca önbelleğe alıyor.
- Produces: `ModItemWidget.set_update_badge(version: str | None) -> None`. Adın yanında siyan bir `↑ <sürüm>` etiketi gösteriyor; `None` gelince gizliyor.
- Kararlar: loader ve MC sürümü `pdata`'dan `detect_profile_loader(pdata)` ve `RuntimeProvisioner.extract_base_version(pdata["version"])` ile alınıyor. Kontrol yalnızca `pdata` varken (Dungeons değil) ve mod sekmesi yüklendiğinde başlıyor.

- [ ] **Step 1: Failing testler**

```python
# test_mod_update_check.py
def test_find_mod_updates_reports_changed_primary_sha1(self):
    api = FakeApi({sha1_of("a.jar"): {"version_number": "2.0", "files": [{"primary": True, "hashes": {"sha1": "zzz"}}]},
                   sha1_of("b.jar"): {"version_number": "1.0", "files": [{"primary": True, "hashes": {"sha1": sha1_of("b.jar")}}]}})
    self.assertEqual(find_mod_updates(d, ["a.jar", "b.jar"], "neoforge", "1.21.1", api=api), {"a.jar": "2.0"})
    self.assertEqual(api.calls[0]["loaders"], ["neoforge"]); self.assertEqual(api.calls[0]["algorithm"], "sha1")
def test_vanilla_skips_network(self): self.assertEqual(find_mod_updates(d, ["a.jar"], "vanilla", "1.21.1", api=api), {}); self.assertEqual(api.calls, [])
def test_check_version_updates_posts_update_endpoint(self):  # requests.post mock -> url endswith "/version_files/update"
# test_installed_mods_names.py
def test_update_results_show_badge_and_chip(self):
    panel._on_updates_ready(panel._mod_load_gen, {"a.jar": "2.0"})
    self.assertFalse(panel.filter_chips["updates"].isHidden()); self.assertIn("2.0", row("a.jar").update_badge.text())
def test_network_error_keeps_chip_hidden(self):            # Review Focus 3
    with mock.patch("mod_manager.ModrinthAPI.check_version_updates", side_effect=OSError):
        t = ModUpdateCheckThread(...); t.run()            # emits nothing
    self.assertTrue(panel.filter_chips["updates"].isHidden())
```

- [ ] **Step 2: Başarısız olduğunu gör.**
- [ ] **Step 3: Uygula.**
- [ ] **Step 4: Bütün test paketini çalıştır.** Run: `python tests/run_tests.py`. Expected: `OK`.
- [ ] **Step 5: Commit.** `git commit -m "feat: show Modrinth update badges for installed mods"`

---

## Elle kontrol (parça sonu)

389 modlu profili aç ve şunları kontrol et:
1. Liste açılırken arayüz donuyor mu?
2. Adlar birkaç saniye içinde temizleniyor mu?
3. AÇIK/KAPALI butonuna bas; "KAPALI" sayacı artıyor mu?
4. "GÜNCELLEME VAR" çipi birkaç saniye içinde beliriyor mu?
5. İnterneti kapatıp profili yeniden aç; hata kutusu çıkmadan çip gizli kalıyor mu?
