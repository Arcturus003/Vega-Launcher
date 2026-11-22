# Profil Ekranı — Parça 1 (Düzen, Profil Seçici, OYNA) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Profiller ekranını "üstte profil kartı + OYNA, altında tam genişlikte mod paneli" düzenine getirmek; profil listesini aramalı açılır seçiciye taşımak; diğer ekranlarda ince bir OYNA çubuğu bırakmak.

**Architecture:** `launch_flow.py` değişmiyor. Başlatma akışı hâlâ `self.action_bar.play_btn` ve `self.action_bar.progress` ile konuşuyor. `ActionBar` ince çubuğa dönüşüyor. Butonu, `setText`/`setEnabled` çağrılarını profil kartındaki büyük `CardPlayButton`'a aynalıyor. İlerleme çubuğu da değer ve görünürlüğünü aynı karta aynalıyor. Mevcut `self.profile_list` ve arama/yeni profil/zip butonları yeniden yaratılmıyor; yalnızca yeni bir `Qt.Popup` çerçevesine taşınıyor. `installed_mods_panel` sağdaki `right_stack`'ten çıkıp profil sayfasında kartın altına yerleşiyor.

**Tech Stack:** Python 3.14, PySide6 (Qt 6), QSS, `theme_manager`, `i18n.tx`.

**Spec:** `docs/superpowers/specs/2026-11-22-profile-screen-redesign-design.md` (Hedefler 1–5, 11–12; "Parça 1"; "Yazarın kararları")

## Global Constraints

- `launch_flow.py` bu planda **değiştirilmiyor**. `test_customization_system`, `test_localization_en` ve `test_repeated_click_guards` testleri değiştirilmeden geçmeli.
- **Arayüz yazıları mevcut hâlinde kalıyor.** Font aileleri, büyük harf kullanımı ve etiket metinleri değişmiyor (`SEÇİLİ PROFİL`, Minecraft fontlu `OYNA`, `+ YENİ PROFİL`, `ZİP'TEN KUR`, "Profillerde ara...", `Profili Düzenle`, `Masaüstü Kısayolu`, `Klasörü Aç`, `.MİNECRAFT`). Mevcut bir buton menü öğesine ya da tooltip'e dönüşse bile metni aynı kalıyor.
- Yeni metinler `tx("English", "Türkçe")` ile yazılıyor.
- Renkler `theme_manager.get_theme(key)` içinden alınıyor (`primary`, `primary_light`, `rgb`, `glow`). Mor sabit kodlanmıyor; mevcut `set_theme` kalıbı izleniyor.
- Thread kuralları (`.claude/rules/pyside6.md`): bu parçada yeni thread yok. Sinyal–lambda bağlantılarında `lambda checked=False: ...` kullanılıyor.
- Test: tek modül için `python -m unittest tests.<modül> -v`, parça sonunda `python tests/run_tests.py`. Kısıtsız `unittest discover` / `pytest` çalıştırılmıyor.

## Review Focus

1. **Başlatma hata ve iptal yolları.** `on_launch_error` ya da Java indirme iptalinden sonra hem ince çubuktaki hem karttaki OYNA metni `OYNA`'ya dönmeli, ikisi de etkin olmalı ve kartın dolgusu kaybolmalı. → Görev 2'de test var.
2. **Dil değişimi indirme sürerken.** `ActionBar.set_language` buton metnini çevirdiğinde kart da aynı metni göstermeli. → Görev 2'de test var.
3. **Profil yokken.** Kart "Profil Seçilmedi" diyor ve seçici yine açılıyor; "+ YENİ PROFİL" oradan erişilebilir olmalı. → Görev 3'te test var.
4. **Çok uzun profil adı.** Başlık kısaltılıyor (`…`), tam ad tooltip'te görünüyor, butonlar itilmiyor. → Görev 3'te test var.
5. **Seçici açıkken `Delete`.** Onay diyaloğu açılmadan önce popup kapanmalı ki diyalog odak kaybıyla kapanmasın. Profil ekranında `Return`, seçici kapalı olsa da oyunu başlatmalı. → Görev 3'te test var.

---

### Task 1: `last_played` alanı ve son oynanana göre sıralama

**Files:**
- Modify: `profile_store.py:553-576` (`ProfileStore.add_playtime`), `profile_store.py:715-744` (`ProfileSession.add_playtime`)
- Modify: `main.py:1643`, `main.py:2042` (yeni profil sözlükleri), `main.py:1180-1210` (`refresh_profile_list`)
- Test: `tests/test_profile_store.py` (ekleme), `tests/test_profile_switcher.py` (yeni)

**Interfaces:**
- Produces: `profile_store.sort_profiles_by_recent(profiles: dict[str, dict]) -> list[str]`. Bu fonksiyon profil kimliklerini `last_played` değerine göre azalan sırada döndürüyor. `last_played` olmayanlar sona gidiyor ve kendi aralarında mevcut sözlük sırasını koruyor.
- Produces: profil sözlüğünde `"last_played": int` (unix saniye).

- [ ] **Step 1: Failing testleri yaz**

```python
# tests/test_profile_store.py
def test_add_playtime_sets_last_played(self):
    # mevcut ProfileStore fixture'ı ile; time.time mock = 1_700_000_000
    store.add_playtime(profiles, "p1", 120)
    self.assertEqual(profiles["p1"]["last_played"], 1_700_000_000)
    self.assertEqual(profiles["p1"]["playtime"], 120)

def test_add_playtime_zero_seconds_does_not_touch_last_played(self):
    store.add_playtime(profiles, "p1", 0)
    self.assertNotIn("last_played", profiles["p1"])

# tests/test_profile_switcher.py
def test_sort_profiles_by_recent(self):
    profiles = {"a": {}, "b": {"last_played": 10}, "c": {"last_played": 30}, "d": {}}
    self.assertEqual(sort_profiles_by_recent(profiles), ["c", "b", "a", "d"])
```

- [ ] **Step 2: Testlerin başarısız olduğunu gör**

Run: `python -m unittest tests.test_profile_store tests.test_profile_switcher -v`
Expected: FAIL. Hata nedenleri: `KeyError 'last_played'` ve `ImportError sort_profiles_by_recent`.

- [ ] **Step 3: Uygula**

1. Her iki `add_playtime`'da `update_profile`'a giden sözlük `{"playtime": new_total, "last_played": int(time.time())}` oluyor.
2. `sort_profiles_by_recent`'i `profile_store.py`'ye ekle.
3. Yeni profil sözlüklerine (`main.py:1643`, `main.py:2042`) `"last_played": int(time.time())` ekle.
4. `refresh_profile_list`, `self.profiles.items()` yerine `sort_profiles_by_recent(self.profiles)` sırasıyla dolaşıyor.

- [ ] **Step 4: Testlerin geçtiğini gör**

Run: `python -m unittest tests.test_profile_store tests.test_profile_switcher -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add profile_store.py main.py tests/test_profile_store.py tests/test_profile_switcher.py
git commit -m "feat: record last_played and sort profiles by most recent"
```

---

### Task 2: Aynalanan OYNA ve ilerleme çubuğu, `CardPlayButton`

**Files:**
- Modify: `ui_components.py:335-345` (`PlayButton`), `ui_components.py:346-415` (`ActionBar.__init__`), `ActionBar.set_theme`
- Test: `tests/test_profile_card_play.py` (yeni)

**Interfaces:**
- Produces: `PlayButton.add_mirror(target: QPushButton) -> None`. `PlayButton.setText(text)` ve `PlayButton.setEnabled(bool)` önce kendini, sonra her aynayı güncelliyor.
- Produces: `MirrorProgressBar(QProgressBar)`, sinyalleri `visibility_changed = Signal(bool)`. `setVisible` bu sinyali yayıyor; `valueChanged` zaten Qt'de var. `ActionBar.progress` artık bu sınıfın örneği (sabit boyut `180x4` aynı kalıyor).
- Produces: `CardPlayButton(QPushButton)`:
  - `set_progress(value: int | None) -> None` (`None` dolgu yok demek, 0–100 dolgu oranı)
  - `progress_value() -> int | None`
  - `set_subtext(text: str) -> None`, `subtext() -> str`
  - `set_theme(theme_key: str) -> None`
  - Sabit boyut `190x52`.
- Produces: `ActionBar.attach_card_button(card: CardPlayButton) -> None`. Bu metot `play_btn.add_mirror(card)` çağırıyor, `progress.valueChanged` sinyalini `card.set_progress`'e bağlıyor, `progress.visibility_changed(False)` gelince `card.set_progress(None)` ve `card.set_subtext("")` çağırıyor, kartın o anki durumunu da `play_btn`'den kopyalıyor.

- [ ] **Step 1: Failing testleri yaz**

```python
class TestCardPlayMirror(unittest.TestCase):
    def setUp(self):
        self.bar = ActionBar(); self.card = CardPlayButton()
        self.bar.attach_card_button(self.card)

    def test_text_and_enabled_mirror(self):
        self.bar.play_btn.setText("İndiriliyor...")
        self.bar.play_btn.setEnabled(False)
        self.assertEqual(self.card.text(), "İndiriliyor...")
        self.assertFalse(self.card.isEnabled())

    def test_progress_mirror_and_reset_on_hide(self):
        self.bar.progress.setVisible(True); self.bar.progress.setRange(0, 100)
        self.bar.progress.setValue(40)
        self.assertEqual(self.card.progress_value(), 40)
        self.card.set_subtext("Java")
        self.bar.progress.setVisible(False)
        self.assertIsNone(self.card.progress_value())
        self.assertEqual(self.card.subtext(), "")

    def test_language_switch_mirrors(self):          # Review Focus 2
        self.bar.play_btn.setText("İndiriliyor...")
        self.bar.set_language("en")
        self.assertEqual(self.card.text(), "Downloading...")

    def test_launch_error_resets_both(self):         # Review Focus 1
        host = _HostWithActionBar(self.bar)          # LaunchFlowMixin + statusBar stub + sound_mgr=None
        self.bar.play_btn.setEnabled(False); self.bar.progress.setVisible(True); self.bar.progress.setValue(55)
        host.on_launch_error("x")
        self.assertEqual(self.card.text(), "OYNA")
        self.assertTrue(self.card.isEnabled())
        self.assertIsNone(self.card.progress_value())

    def test_card_theme_uses_theme_primary(self):
        self.card.set_theme("nether_crimson")
        self.assertEqual(self.card._fill_color.name().lower(),
                         theme_manager.get_theme("nether_crimson")["primary"].lower())
```

`_HostWithActionBar`: test dosyasında tanımlı küçük bir sınıf, `(LaunchFlowMixin)`'den türüyor. `action_bar`, `statusBar()` (MagicMock döndüren), `isVisible()` ve `isMinimized()` sağlıyor; `particle_overlay`, `sound_mgr` ise `None`.

- [ ] **Step 2: Testlerin başarısız olduğunu gör**

Run: `python -m unittest tests.test_profile_card_play -v`
Expected: FAIL. Hata nedeni: `ImportError: CardPlayButton`.

- [ ] **Step 3: Uygula**

- `PlayButton`, aynaları bir listede tutuyor ve `setText`/`setEnabled`'ı override ediyor.
- `CardPlayButton.paintEvent` şu sırayla çiziyor:
  1. Yuvarlak köşeli zemin (temanın `primary`'sinin koyu tonu).
  2. `progress_value` varsa soldan o oranda `_fill_color` dolgusu; yoksa tam dolgu.
  3. Ana metin, Minecraft fontuyla (`profile_dialogs.load_custom_fonts` ile yüklenen mevcut aile).
  4. `subtext` boş değilse ana metnin altında 11px normal font.
- Hover ve pressed durumları mevcut `PlayButton` QSS'indeki kalıbı izliyor.

- [ ] **Step 4: Testlerin ve mevcut ActionBar testlerinin geçtiğini gör**

Run: `python -m unittest tests.test_profile_card_play tests.test_customization_system tests.test_localization_en tests.test_repeated_click_guards -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add ui_components.py tests/test_profile_card_play.py
git commit -m "feat: mirror play button state onto a card play button with in-button progress"
```

---

### Task 3: Profil kartı, açılır profil seçici ve mod panelinin taşınması

**Files:**
- Create: `profile_switcher.py`
- Modify: `main.py:424-569` (profil sayfası kurulumu), `main.py:662-667`, `main.py:1069-1075` (`switch_tab` home dalı), `main.py:1288-1382` (`on_profile_selected`), `main.py:1421-1424` (Dungeons), `main.py:1426-1490` (`show_profile_context_menu`), `main.py:727-750` (`apply_language`), `main.py:186-251` (`apply_theme`)
- Test: `tests/test_profile_switcher.py` (ekleme)

**Interfaces:**
- Consumes: `CardPlayButton`, `ActionBar.attach_card_button` (Task 2); `sort_profiles_by_recent` (Task 1).
- Produces: `ProfileSwitcherPopup(QFrame)` (`profile_switcher.py`):
  - `__init__(search: QLineEdit, profile_list: QListWidget, add_btn: QPushButton, install_btn: QPushButton, parent: QWidget)`. Pencere bayrağı `Qt.Popup`; verilen widget'ları kendi düzenine alıyor (yukarıdan aşağı: arama, liste, iki buton yan yana). Genişlik 420px, liste en fazla 7 satır yüksekliğinde.
  - `open_below(anchor: QWidget) -> None`: anchor'ın altına konumlanıp gösteriyor, arama kutusunu temizleyip ona odaklanıyor.
  - `profile_list.itemClicked` geldiğinde kendini kapatıyor.
- Produces (VegaLauncher öznitelikleri):
  - `self.profile_switcher: ProfileSwitcherPopup`
  - `self.hero_switch_btn: QPushButton`: göz atma satırı; metin `SEÇİLİ PROFİL ▾`. `hero_eyebrow` metni aynı kalıyor, bu buton onu sarıyor; testlerin beklediği `hero_eyebrow.text()` değişmiyor.
  - `self.card_play_btn: CardPlayButton`
  - `self.hero_more_btn: QPushButton`: `⋯` menüsü; içinde `Masaüstü Kısayolu`, `.MİNECRAFT`.
  - `self.hero_subtitle: QLabel`
- Produces: `split_profile_title(name: str) -> tuple[str, str]` (`profile_switcher.py`). İlk çift boşluktan veya ` - ` ayracından bölüyor; ayraç yoksa `(name, "")` döndürüyor.

**Düzen kararları (spec + taslak):**
- Kart: solda ikon kutusu (mevcut `hero_icon_box`). Ortada sırasıyla `hero_switch_btn`, `hero_title` (elide + tooltip = tam ad), `hero_subtitle` ve mevcut rozet satırı. Sağda `card_play_btn`, altında ikon butonlar: `hero_edit_btn` (ikon, tooltip `Profili Düzenle`), `hero_open_folder` (ikon, tooltip `Klasörü Aç`), `hero_more_btn`. `hero_shortcut_btn` nesnesi `⋯` menüsünün eylemi olarak tetiklenmeye devam ediyor.
- `hero_title` tıklanınca da seçici açılıyor.
- `add_profile_btn`, `install_file_btn`, `profile_search` ve `profile_list` sayfa düzeninden çıkıp popup'a geçiyor; metinleri aynı kalıyor.
- `installed_mods_panel`, `right_stack`'ten çıkarılıp profil sayfasında kartın altına (stretch=1) ekleniyor. `on_profile_selected` ve `switch_tab("home")`, `right_stack`'i artık panel için göstermiyor; home'da `right_stack` gizli. Dungeons yolu (`main.py:1421`) önce `switch_tab("home")` çağırıyor, sonra paneli yüklüyor.
- Kısayollar: `shortcut_play` profil sayfasına bağlanıyor (`QShortcut(QKeySequence("Return"), self.profile_page)`, context `Qt.WidgetWithChildrenShortcut`). `shortcut_del` `profile_list`'te kalıyor. `delete_profile` ve sağ tık menüsündeki eylemler çalışmadan önce `self.profile_switcher.hide()` çağrılıyor.

- [ ] **Step 1: Failing testleri yaz**

```python
class TestProfileSwitcher(unittest.TestCase):   # VegaLauncher(data_dir=tmp) fixture, test_localization_en ile aynı kurulum
    def test_split_profile_title(self):
        self.assertEqual(split_profile_title("Create Ultimate Selection 2  Create Aeronautics"),
                         ("Create Ultimate Selection 2", "Create Aeronautics"))
        self.assertEqual(split_profile_title("DeceasedCraft - Urban Zombie Apocalypse"),
                         ("DeceasedCraft", "Urban Zombie Apocalypse"))
        self.assertEqual(split_profile_title("Vanilla"), ("Vanilla", ""))

    def test_list_lives_in_popup_and_texts_unchanged(self):
        L = self.launcher
        self.assertIs(L.profile_list.window(), L.profile_switcher)
        self.assertEqual(L.add_profile_btn.text(), "+ YENİ PROFİL")
        self.assertEqual(L.install_file_btn.text(), "ZİP'TEN KUR")
        self.assertEqual(L.hero_eyebrow.text(), "SEÇİLİ PROFİL")

    def test_mods_panel_under_card_on_home(self):
        L = self.launcher; L.switch_tab("packs"); L.switch_tab("home")
        self.assertTrue(L.right_stack.isHidden())
        self.assertTrue(L.profile_page.isAncestorOf(L.installed_mods_panel))

    def test_no_profiles_switcher_still_opens(self):       # Review Focus 3
        L = self.launcher  # boş data_dir → profil yok
        L.hero_switch_btn.click()
        self.assertTrue(L.profile_switcher.isVisible())
        self.assertEqual(L.hero_title.text(), "Profil Seçilmedi")

    def test_long_title_elided_with_tooltip(self):          # Review Focus 4
        L = self.launcher; long = "X" * 200
        L.profiles["p"] = {"name": long, "version": "1.21.1", "ram": 4096, "path": self.tmp}
        L.refresh_profile_list(); L.profile_list.setCurrentRow(0); L.on_profile_selected(force=True)
        self.assertEqual(L.hero_title.toolTip(), long)
        self.assertLessEqual(L.hero_title.sizeHint().width(), L.hero_card.width())

    def test_delete_closes_popup_first(self):               # Review Focus 5
        L = self.launcher; L.hero_switch_btn.click()
        with mock.patch.object(QMessageBox, "question", side_effect=lambda *a, **k: (
                self.assertFalse(L.profile_switcher.isVisible()), QMessageBox.No)[1]):
            L.delete_profile()

    def test_return_plays_with_switcher_closed(self):       # Review Focus 5
        L = self.launcher
        self.assertEqual(L.shortcut_play.parent(), L.profile_page)
        self.assertEqual(L.shortcut_play.context(), Qt.WidgetWithChildrenShortcut)
```

`delete_profile`'ın gerçekte kullandığı onay çağrısı `QMessageBox.question`'dan farklıysa test o çağrıya göre yamalanmalı.

- [ ] **Step 2: Testlerin başarısız olduğunu gör**

Run: `python -m unittest tests.test_profile_switcher -v`
Expected: FAIL. Hata nedeni: `ImportError: ProfileSwitcherPopup / split_profile_title`.

- [ ] **Step 3: `profile_switcher.py` dosyasını yaz** (`ProfileSwitcherPopup`, `split_profile_title`)

- [ ] **Step 4: `main.py` profil sayfasını yeniden kur.** Yukarıdaki "Düzen kararları"nı uygula, `self.action_bar.attach_card_button(self.card_play_btn)` çağır ve `card_play_btn.clicked`'i `self.on_play`'e bağla. `apply_theme` bunun üzerine `card_play_btn.set_theme` ve popup çerçeve rengini güncelliyor. `apply_language` yalnızca yeni öğelerin tooltip'lerini `tx` ile güncelliyor.

- [ ] **Step 5: Hedef testleri ve etkilenen testleri çalıştır**

Run: `python -m unittest tests.test_profile_switcher tests.test_localization_en tests.test_modpack_tab_redesign tests.test_customization_system -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add profile_switcher.py main.py tests/test_profile_switcher.py
git commit -m "feat: profile card with dropdown switcher and full-width mods panel"
```

---

### Task 4: İnce çubuk ve kart alt satırı

**Files:**
- Modify: `ui_components.py` (`ActionBar`: yükseklik ve stil), `main.py:671-695`, `main.py:1054-1075` (`switch_tab`)
- Test: `tests/test_profile_card_play.py` (ekleme)

**Interfaces:**
- Consumes: `CardPlayButton.set_subtext`, `ActionBar.attach_card_button` (Task 2); `self.card_play_btn` (Task 3).
- Produces: `VegaLauncher._on_status_message(text: str) -> None`. Bu metot `statusBar().messageChanged`'e bağlı. `action_bar.progress` görünürse ya da `play_btn` devre dışıysa `card_play_btn.set_subtext(text)`, değilse `set_subtext("")` çağırıyor. Yüzde, kartın kendi `progress_value`'sünden çiziliyor; alt satır metni yüzde içermek zorunda değil.

**Kararlar:**
- `ActionBar.setFixedHeight(52)`. `play_btn` boyutu `140x36`. Profil adı, rozetler ve `.MİNECRAFT` aynı yerinde ve aynı metinle kalıyor.
- `switch_tab`: `key == "home"` ise `self.action_bar.hide()`, değilse `show()`.
- `self.statusBar().hide()`, kurulumun sonunda çağrılıyor. Mesajlar ve `messageChanged` çalışmaya devam ediyor.

- [ ] **Step 1: Failing testleri yaz**

```python
def test_slim_bar_hidden_only_on_home(self):
    L = self.launcher
    L.switch_tab("home");  self.assertTrue(L.action_bar.isHidden())
    L.switch_tab("packs"); self.assertFalse(L.action_bar.isHidden())
    self.assertEqual(L.action_bar.height(), 52)

def test_status_message_feeds_subtext_only_while_busy(self):
    L = self.launcher
    L.statusBar().showMessage("Aktif Profil: X")
    self.assertEqual(L.card_play_btn.subtext(), "")
    L.action_bar.play_btn.setEnabled(False); L.action_bar.progress.setVisible(True)
    L.statusBar().showMessage("İndiriliyor: libraries")
    self.assertEqual(L.card_play_btn.subtext(), "İndiriliyor: libraries")
    self.assertTrue(L.statusBar().isHidden())
```

- [ ] **Step 2: Testlerin başarısız olduğunu gör**

Run: `python -m unittest tests.test_profile_card_play -v`
Expected: FAIL

- [ ] **Step 3: Uygula** (yukarıdaki kararlar)

- [ ] **Step 4: Bütün test paketini çalıştır**

Run: `python tests/run_tests.py`
Expected: `OK`, başarısız test yok.

- [ ] **Step 5: Commit**

```bash
git add ui_components.py main.py tests/test_profile_card_play.py
git commit -m "feat: slim play bar on non-profile screens and status subtext on card button"
```

---

### Task 5: Kenar çubuğu ikonları ve DESIGN.md

**Files:**
- Create: `assets/icons/nav/{stack-2,package,puzzle,sun,server,settings}.svg` (Tabler Icons, MIT, outline 24px; `stroke="currentColor"` yerine `stroke="#94A3B8"`)
- Modify: `ui_components.py:211-232` (`NavBar`), `DESIGN.md` ("Layout Hierarchy" madde 1–6)
- Test: `tests/test_profile_card_play.py` (ekleme)

**Interfaces:**
- Produces: `NavBar` her `NavButton` için `setIcon(QIcon(<svg yolu>))` ve `setIconSize(QSize(18, 18))` çağırıyor. Etiket metinleri değişmiyor. `settings_btn` metnindeki `⚙️` ve ikonu aynen kalıyor; ona SVG eklenmiyor.

- [ ] **Step 1: Failing test**

```python
def test_nav_buttons_have_icons_and_original_labels(self):
    nav = NavBar()
    for key in ("home", "packs", "mods", "shaders", "server"):
        self.assertFalse(nav.btns[key].icon().isNull())
    self.assertEqual(nav.btns["home"].text(), "Profiller")
```

- [ ] **Step 2: Testin başarısız olduğunu gör.** Run: `python -m unittest tests.test_profile_card_play -v`. Expected: FAIL.
- [ ] **Step 3: SVG'leri ekle ve `NavBar`'ı güncelle.** İkon yolu `get_base_dir()` ile çözülüyor, böylece PyInstaller paketinde de çalışıyor. `build_vega_launcher` / `copy_assets.py`'nin `assets/` klasörünü kopyaladığını doğrula.
- [ ] **Step 4: `DESIGN.md` güncelle.** Madde 3 ve 4: profil kartı + seçici + tam genişlik mod paneli. Madde 6: başlatma çubuğu → "Profiller dışında 52px ince çubuk; Profiller'de OYNA kartın içinde ilerleme gösterir". Durum çubuğu satırını kaldır.
- [ ] **Step 5: Bütün paketi çalıştır.** Run: `python tests/run_tests.py`. Expected: `OK`.
- [ ] **Step 6: Commit**

```bash
git add assets/icons/nav ui_components.py DESIGN.md tests/test_profile_card_play.py
git commit -m "feat: sidebar icons; update DESIGN.md for the new profile screen"
```

---

## Elle kontrol (parça sonu)

Uygulamayı aç ve şunları kontrol et:
1. Profil değiştir.
2. OYNA'ya bas. Kart doluyor ve alt satır değişiyor mu?
3. Modpaketleri sekmesine geç. İnce çubuk görünüyor ve aynı durumu gösteriyor mu?
4. Dili İngilizceye çevir.
5. Temayı değiştir.
6. Seçici açıkken `Delete` ile silme onayını iptal et.
