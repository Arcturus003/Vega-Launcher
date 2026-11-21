# Çift Dilli Metin Yardımcısı (`tx`) — Uygulama Planı

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ~670 satır içi `"EN" if en else "TR"` ifadesini tek kaynaklı `tx(en, tr, lang=None)` çağrısına dönüştürmek.

**Architecture:** `i18n.py` dilin tek kaynağıdır (`_current`). Widget/diyalog metinleri global'i okur; dili başlangıçta saklayan thread'ler ve `lang` parametreli fonksiyonlar dili açıkça geçirir. Dönüşüm dosya grubu bazında üç birimde, betikle yapılır; her birim literal korunumu ve taraf eşleştirmesi ile doğrulanır.

**Tech Stack:** Python 3.14 (sistem `python`), PySide6, unittest (`python tests/run_tests.py`).

**Spec:** `docs/superpowers/specs/2026-11-22-bilingual-text-helper-design.md`

## Global Constraints

- Metinlerin hiçbir karakteri değişmez; TR/EN tarafları yer değiştirmez. Bulunan yazım hatası not edilir, düzeltilmez.
- Tek kabul edilmiş davranış değişikliği: `self.lang` kopyası geç senkronize olan widget'ların metni global'den okuması (spec "`self.lang` → global").
- Thread/worker `lang`'i `__init__`'te saklıyorsa `tx(EN, TR, self.lang)`; `lang` parametreli fonksiyonlar `tx(EN, TR, lang)` (varsayılan `"tr"` korunur; "None = global" yolu yok).
- Testlerde yalnızca dil hazırlığı satırı değişebilir (`i18n.set_language("en")` + temizlikte `"tr"`); doğrulama satırlarına dokunulmaz.
- MCP sunucuları (`vega_mcp_server.py`, `legacy_mcp_server.py`) kapsam dışı.
- Testler yalnızca `python tests/run_tests.py`; beklenen `OK`. `unittest discover`/`pytest` yasak.
- Her task sonunda **dur**: kullanıcı TR ve EN arayüzü el ile kontrol eder; onaydan sonra commit.
- `credentials.json`, `token.json`, `launcher_config.json`, `CLAUDE.md.bak` stage edilmez. Commit mesajı sonu: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`

## Review Focus

1. **Taraf karışması** (İngilizce arayüzde Türkçe metin): her task'ta controller'ın IfExp→tx eşleştirme kontrolü; `test_i18n` koruma testi eski kalıbın geri dönmesini engeller.
2. **Ters yazımlar** (`"TR" if not en else "EN"`, `if lang == "tr" else`): dönüşümde argüman sırası çevrilmeli — eşleştirme kontrolü bunu `not`/`"tr"` karşılaştırmasını normalize ederek yakalar (Task 1 Step 6).
3. **Açılışta dil:** İngilizce kullanıcıda `init_ui` sırasında kurulan metinler İngilizce olmalı — `test_i18n.test_main_sets_language_before_init_ui` (Task 1).
4. **Test sırası bağımlılığı:** global'i `"en"` yapıp geri almayan test sonraki testleri Türkçe beklentide bozabilir — `test_i18n` her testten sonra `"tr"`'ye döndüğünü doğrular; dil hazırlığı eklenen testler `addCleanup(i18n.set_language, "tr")` kullanır.
5. **f-string değerlendirme:** `tx(f"...", f"...")` iki tarafı da değerlendirir; bugünkü ternary yalnızca birini. Bir taraf yalnızca o dilde tanımlı bir değişkene başvuruyorsa `NameError`/yan etki — Task 1 Step 6'daki eşleştirme betiği her f-string çiftinde iki tarafın referans verdiği adları karşılaştırır ve farklıysa raporlar.

---

### Task 1: `i18n.py` + çekirdek pencere

**Files:**
- Create: `i18n.py`, `tests/test_i18n.py`
- Modify: `main.py`, `settings_page.py`, `launch_flow.py`, `profile_dialogs.py`; gerekirse dil hazırlığı satırı için ilgili testler

**Interfaces:**
- Produces (`i18n.py`, proje modülü import etmez):
  - `_current: str = "tr"`
  - `set_language(lang: str) -> None` — `_current = "en" if lang == "en" else "tr"`
  - `current() -> str`
  - `is_en(lang: str | None = None) -> bool` — `(lang if lang is not None else _current) == "en"`
  - `tx(en: str, tr: str, lang: str | None = None) -> str` — `en if is_en(lang) else tr`
- `tests/test_i18n.py` içinde `CONVERTED_FILES: list[str]` (Task 2 ve 3 genişletir) ve AST koruma testi.

- [ ] **Step 1: Başlangıç** — `python tests/run_tests.py` → `Ran 282 tests … OK`.
- [ ] **Step 2: Failing testleri yaz** — `tests/test_i18n.py`, `class TestI18n(unittest.TestCase)`, `tearDown`: `i18n.set_language("tr")`:
  ```python
  def test_tx_explicit_lang(self):
      self.assertEqual(i18n.tx("A", "B", "en"), "A")
      self.assertEqual(i18n.tx("A", "B", "tr"), "B")
  def test_tx_global(self):
      i18n.set_language("en"); self.assertEqual(i18n.tx("A", "B"), "A")
      i18n.set_language("tr"); self.assertEqual(i18n.tx("A", "B"), "B")
  def test_unknown_lang_is_turkish(self):
      i18n.set_language("de"); self.assertEqual(i18n.current(), "tr")
      self.assertEqual(i18n.tx("A", "B", "de"), "B")
  def test_explicit_lang_beats_global(self):
      i18n.set_language("en"); self.assertEqual(i18n.tx("A", "B", "tr"), "B")
  def test_main_sets_language_before_init_ui(self):
      src = open("main.py", encoding="utf-8").read()
      self.assertLess(src.index("i18n.set_language(self.settings"), src.index("self.init_ui()"))
  def test_no_inline_bilingual_ternaries(self):
      # AST: CONVERTED_FILES içinde testi en/is_en Name, `not en`, ya da "en"/"tr" ile Compare olan
      # ve iki kolu da Constant(str) veya JoinedStr olan hiçbir IfExp kalmamalı.
  ```
  `CONVERTED_FILES = ["main.py", "settings_page.py", "launch_flow.py", "profile_dialogs.py"]`.
- [ ] **Step 3: Kırmızı** — `python tests/run_tests.py` → `test_i18n` hataları (modül yok / ternary var); diğerleri geçer.
- [ ] **Step 4: `i18n.py`** — Interfaces'teki imzalar.
- [ ] **Step 5: Dil kaynağı** — `main.py` `VegaLauncher.__init__`: `self.load_config()`'ten sonra, `self.init_ui()`'den önce `i18n.set_language(self.settings.get("language", "tr"))`. `apply_language(self, lang="tr")`'in ilk satırı `i18n.set_language(lang)`. `import i18n` dört dosyaya; dosyalar `from i18n import tx` (ve gerekirse `is_en`) kullanır.
- [ ] **Step 6: Dönüşüm (betikle)** — spec'teki kurallar tablosu ve istisnalar. Her `en`/`is_en` tanımının kaynağını sınıflandır: (a) fonksiyon parametresi `lang` → `tx(EN, TR, lang)`; ama `set_language(self, lang)`/`apply_language(self, lang)` gövdesinde global zaten `lang` ile aynı olduğundan `tx(EN, TR)`; (b) `QThread` alt sınıfı metodu ve `self.lang` `__init__`'te parametreden atanıyorsa → `tx(EN, TR, self.lang)`; (c) diğer `self.lang`/`getattr(self|parent, "lang", …)`/settings kaynakları → `tx(EN, TR)`. Ters yazımda argümanları çevir. `en` artık kullanılmıyorsa satırı sil; metin dışı kullanılıyorsa aynı kaynak kuralıyla `en = is_en(...)`.
- [ ] **Step 7: Testlerde dil hazırlığı** — `python tests/run_tests.py`; İngilizce beklentisiyle kırılan her test için hazırlığa `i18n.set_language("en")` + `self.addCleanup(i18n.set_language, "tr")` ekle. Yalnızca bu iki satır; değiştirilen her test `dosya::Sınıf::metot` olarak rapora.
- [ ] **Step 8: Yeşil** — `python tests/run_tests.py` → `OK`, `Ran 288 tests` (282 + 6).
- [ ] **Step 9: Kontroller (implementer çalıştırır, çıktıyı rapora koyar)**
  - Literal korunumu: her dönüştürülen dosyada `git show HEAD:<f>` ve çalışma ağacı için `ast.Constant(str)` + `JoinedStr` içindeki sabit parçaların çoklu kümesi; fark yalnızca `"en"`, `"tr"`, `"language"` sayılarında azalma olabilir.
  - Taraf eşleştirmesi: HEAD'de dil ternary'leri (`IfExp`, Step 2'deki tanım) kaynak sırasıyla `(EN, TR)` çiftlerine normalize edilir (ters yazım çevrilir); yeni dosyada `tx(...)` çağrılarının ilk iki argümanı sırayla aynı listeyi vermeli (`ast.unparse` karşılaştırması).
  - f-string çiftlerinde iki tarafın Name kümeleri farklıysa listele (Review Focus 5).
  - Tanımsız ad / kullanılmayan import AST taraması temiz; `python -c "import main"`.
- [ ] **Step 10: Dur, kullanıcı kontrolü** — dil TR iken ve EN iken: ana ekran (hero kart, profil listesi düğmeleri), profil ekle/düzenle pencereleri, Ayarlar sekmesi, oyunu başlatma mesajları ve hata pencereleri; Ayarlar'dan TR→EN→TR geçişi; uygulamayı EN ayarıyla yeniden açınca ilk ekranın İngilizce gelmesi.
- [ ] **Step 11: Commit** — `git add i18n.py tests/test_i18n.py main.py settings_page.py launch_flow.py profile_dialogs.py` + Step 7'de değişen test dosyaları; mesaj `refactor: add i18n.tx and convert core window texts`.

### Task 2: Sunucu ve içerik ekranları

**Files:** Modify `server_widget.py`, `server_pages.py`, `server_console.py`, `server_lifecycle.py`, `server_content.py`, `installed_mods.py`, `ui_components.py`, `content_browser.py`, `card_widget.py`, `server_downloader.py`, `engine_installer.py`, `auth_window.py`, `tests/test_i18n.py` (`CONVERTED_FILES`'a 12 dosya eklenir); gerekirse dil hazırlığı için test dosyaları.

**Interfaces:** Consumes Task 1 `i18n.tx`, `i18n.is_en`. `server_content.py`'deki `BackupThread`/`RestoreThread`, `installed_mods.py`'deki `WorldBackupThread`/`WorldScannerThread`, `content_browser.py`/`card_widget.py`'deki thread'ler: kural (b) — `lang` saklamıyorlarsa ve `run()`'da ternary varsa kural (c).

- [ ] **Step 1:** `CONVERTED_FILES` genişlet → `python tests/run_tests.py` → yalnızca koruma testi kırmızı.
- [ ] **Step 2:** Task 1 Step 6 kurallarıyla dönüşüm.
- [ ] **Step 3:** Task 1 Step 7 (test dil hazırlığı).
- [ ] **Step 4:** `python tests/run_tests.py` → `Ran 288 tests … OK`.
- [ ] **Step 5:** Task 1 Step 9 kontrolleri bu 12 dosya için.
- [ ] **Step 6: Dur, kullanıcı kontrolü** — TR ve EN: sunucu ekranı 6 sekme (konsol mesajları, oyuncu işlemleri, yedek mesajları dahil), Yüklü Modlar paneli, içerik tarayıcı (arama, detay paneli, kart), motor kurulum penceresi, sunucu yazılımı seçme penceresi, Microsoft giriş penceresi. EN ayarıyla açılışta Yüklü Modlar ve sunucu ekranının ilk görünüşte İngilizce olması (kabul edilen değişiklik).
- [ ] **Step 7: Commit** — 12 dosya + `tests/test_i18n.py` + değişen testler; mesaj `refactor: convert server and content screen texts to i18n.tx`.

### Task 3: Arka plan ve yardımcı modüller

**Files:** Modify `crash_analyzer.py`, `mod_manager.py`, `runtime_provisioner.py`, `app_updater.py`, `backup_manager.py`, `prism_meta_provider.py`, `java_provisioner.py`, `vanilla_thread.py`, `theme_manager.py`, `server_thread.py`, `tests/test_i18n.py` (`CONVERTED_FILES` + 10 dosya).

**Interfaces:** Consumes `i18n.tx`. Bu modüllerin çoğu `lang: str = "tr"` parametreli fonksiyonlar veya `lang` saklayan thread'ler: kural (a)/(b), varsayılan `"tr"` korunur. Parametresiz ve `self.lang` saklamayan bir `en` kaynağı varsa kural (c).

- [ ] **Step 1–5:** Task 2 Step 1–5 ile aynı, bu 10 dosya için.
- [ ] **Step 6: Dur, kullanıcı kontrolü** — TR ve EN: bir çökme raporu penceresi (bilerek bozuk bir mod veya mevcut bir crash log ile), modpack/mod indirme ilerleme mesajları, güncelleme kontrolü mesajı, Java/runtime kurulum mesajları, bir sunucu yedeği ve dünya yedeği mesajı, tema değiştirme.
- [ ] **Step 7: Commit** — mesaj `refactor: convert background module texts to i18n.tx`.

### Task 4: Kapanış

- [ ] **Step 1:** Repo genelinde kalan dil ternary'si: `CONVERTED_FILES` dışındaki `.py` dosyalarında (MCP sunucuları ve testler hariç) aynı AST taraması → kalan varsa listele ve kullanıcıya bildir.
- [ ] **Step 2:** `CLAUDE.md`'ye satır: `- Arayüz metni: \`tx("English", "Türkçe")\` (\`i18n.py\`); dil \`i18n.set_language\` ile tek yerden. \`"..." if en else "..."\` yazma.` (CLAUDE.md git'te izlenmez; yerel.)
- [ ] **Step 3:** `python -m graphify update .`; dönüştürülen dosyaların satır sayısı farkını (`git diff --stat <plan-başı>`) kullanıcıya ver.
- [ ] **Step 4: Dur** — kullanıcıdan `.exe` derleyip EN ve TR ile bir kez açmasını iste.
