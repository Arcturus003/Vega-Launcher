# Çift Dilli Metin Yardımcısı (`tx`) — Tasarım

Tarih: 2026-11-22 · Durum: onay bekliyor · Seri: geliştirme hızı projeleri (önceki: main.py ve server_widget.py bölme)

## Amaç ve neden

Kodu kısaltmak ve dil okumayı tek tipe indirmek; böylece bir ajan bir ekranı düzenlerken daha az satır okur ve dili okumanın hangi yolunun doğru olduğunu düşünmek zorunda kalmaz. **Üçüncü dil planlanmıyor** (kullanıcı); metinler bulundukları yerde kalır, ayrı sözlük dosyası yoktur. Görünen metinler ve davranış değişmez.

Ölçüm (commit `49ac37b`):
- 23 dosyada ~670 satır içi `"EN" if en else "TR"` ifadesi; 89'u f-string.
- Dil en az 6 farklı yazımla okunuyor: `en = self.lang == "en"` (36), `en = lang == "en"` (33), `en = getattr(self, "lang", "tr") == "en"` (31), `en = (self.lang == "en")` (13), `en = (getattr(self, "settings", {}) or {}).get("language", "tr") == "en"` (13), `en = (lang == "en")` (9), ayrıca `is_en = ...`, `en = True`.
- 14 ters yazım (`if not en else`, `if lang == "tr" else`); ~108 yerde `en` metin dışı mantıkta da kullanılıyor (`if en:` vb.).
- 12 `set_language`/`apply_language` metodu dil değişince metinleri yeniden yazıyor. `main.py` dili `self.settings["language"]`'den okuyup `__init__`'te `init_ui()`'den **sonra** `apply_language` çağırıyor.

## Hedefler
- Tek modül `i18n.py`: dilin tek kaynağı ve `tx` yardımcısı.
- Tüm satır içi ternary metinlerin `tx(...)` çağrısına dönüşmesi; artık gereksiz `en = ...` satırlarının kalkması.
- Her birimden sonra testler geçer; Türkçe ve İngilizce arayüz eskisiyle aynı görünür.

## Hedef dışı
- Ayrı sözlük dosyası, anahtar adları, üçüncü dil, Qt `QTranslator`.
- Metinlerin içeriğini düzeltmek/yeniden yazmak (yazım hatası bile — not edilir).
- `set_language`/`apply_language` metotlarının yapısını değiştirmek (yalnızca içlerindeki ternary'ler dönüşür).
- MCP sunucuları (`vega_mcp_server.py`, `legacy_mcp_server.py`); testlerde yalnızca aşağıda tanımlı dil hazırlığı satırları değişir.

## Anti-hedefler
- Bir metnin TR/EN tarafının yer değiştirmesi (İngilizce arayüzde Türkçe metin).
- Arka plan thread'inin dil değişiminden sonra ürettiği mesajın, eskiden olduğundan farklı dilde çıkması.
- Bir metnin herhangi bir karakterinin değişmesi.

## Yaklaşımlar
1. **A — Merkezi sözlük (`t("key")`):** en kısa kod, ama metin koddan ayrılır, 670 anahtar adı gerekir; üçüncü dil yokken token kazancı belirsiz.
2. **B — Tek yardımcı `tx(en, tr)` (seçilen):** metin yerinde kalır, dil okuma tek tip olur, dönüşüm mekaniktir.
3. **C — Yalnızca dil okumayı standartlaştırmak:** en küçük iş, en küçük kazanç.
Kullanıcı B'yi seçti.

## `i18n.py` arayüzü

```python
_current = "tr"

def set_language(lang: str) -> None: ...   # _current = "en" if lang == "en" else "tr"
def current() -> str: ...
def is_en(lang: str | None = None) -> bool: ...   # (lang if lang is not None else _current) == "en"
def tx(en: str, tr: str, lang: str | None = None) -> str: ...   # en if is_en(lang) else tr
```

- **Argüman sırası `tx(en, tr)`** — mevcut `"EN" if en else "TR"` sırasıyla aynı; dönüşümde taraf karışma riskini en aza indirir. Ters yazımlar (`"TR" if not en else "EN"`) dönüşürken sıraya göre düzeltilir.
- Modül hiçbir proje modülünü import etmez (her yerden import edilebilir).

## Dilin kaynağı
- `main.py`: `load_config()`'ten hemen sonra, `init_ui()`'den **önce** `i18n.set_language(self.settings.get("language", "tr"))`. `apply_language(lang)`'in ilk satırı `i18n.set_language(lang)`.
- Neden `init_ui`'den önce: bugün `init_ui` sırasında yaratılan widget'lar dili `self.settings`'ten okuyor; global'in o anda doğru olması gerekir.
- Test ortamı: `i18n._current` varsayılanı `"tr"`; İngilizce metin bekleyen testler bugün `lang="en"` geçerek ya da `set_language("en")` çağırarak çalışıyor. Bir test global dili değiştirirse `tearDown`'da geri almayan test sırası bağımlılığı oluşturabilir — dönüşümden sonra testlerde `set_language`/`apply_language("en")` çağrısı yapan her yer kontrol edilir; gerekiyorsa o testin `tearDown`'ına `i18n.set_language("tr")` eklenir (test gövdesine dokunmadan, yalnızca fixture).

## Dönüşüm kuralları (her `en` kaynağı için)

| Mevcut `en` kaynağı | Dönüşüm |
|---|---|
| Fonksiyon parametresi `lang` (`en = lang == "en"`, `is_en = lang == "en"`) — ama `set_language(self, lang)` metotlarında global zaten aynı değer | `tx(EN, TR, lang)`; metin dışı kullanım `is_en(lang)` |
| `self.lang`, `getattr(self, "lang", "tr")`, `getattr(parent, "lang", "tr")` (widget/diyalog) | `tx(EN, TR)` (global); metin dışı `is_en()` — istisnalar aşağıda |
| `self.settings.get("language", ...)`, `getattr(self, "settings", {})...` | `tx(EN, TR)` (global) |
| Thread / arka plan sınıfı `__init__`'te `lang` saklayıp `run()`'da kullanıyorsa | `tx(EN, TR, self.lang)` — başladığı andaki dil korunur |
| `en = True` gibi sabit | dokunulmaz |

- `en` değişkeni dönüşümden sonra fonksiyonda hiç kullanılmıyorsa `en = ...` satırı silinir; hâlâ metin dışı mantıkta kullanılıyorsa `en = is_en(...)` olarak kalır (aynı kaynak kuralıyla).
- f-string'ler olduğu gibi `tx(f"...", f"...")` olur (iki taraf da çağrı anında değerlendirilir — bugünkü davranışla aynı).
- Çok satırlı ternary'ler (parantezli) aynı şekilde dönüşür; satır kırılımı korunabilir.

**`self.lang` → global (kullanıcı kararı: tek kaynak).** Widget'ların `self.lang` kopyaları her zaman global'le aynı değil: bazıları `self.lang = "tr"` ile kurulup dili ancak gösterildiklerinde senkronize ediyor (ör. `installed_mods.py:331` ve `:871`; `ServerWidget`, `ui_components` benzer), bazı diyaloglar `lang=` argümanı alıyor ya da `getattr(parent, "lang", "tr")`'ye düşüyor. Tek kaynağa geçince bu ekranlar İngilizce kullanıcıya ilk andan İngilizce kurulur. **Bu bilinçli ve kabul edilmiş bir davranış değişikliği** (düzeltme yönünde). Widget'ların `self.lang` öznitelikleri ve `set_language(lang)` metotları yerinde kalır (başka mantık onları kullanıyor olabilir); yalnızca metin üretimi global'i okur.

**Kural istisnaları (anlık dil korunur):**
- Arka plan thread/worker sınıfları (`QThread` alt sınıfları ve `run()` içinde çalışan kod): `lang`'i `__init__`'te saklıyorsa `tx(EN, TR, self.lang)`. `lang` almayan bir thread'in `run()`'ında ternary varsa ve `en` kaynağı ayarlar/`self.lang` ise: global'i okur (düz string okuma, thread açısından güvenli; dil çalışma sırasında değişirse mesaj yeni dilde çıkabilir — kabul).
- `lang` parametresi alan (varsayılanı `"tr"` olan) modül fonksiyonları ve sınıf metotları: `tx(EN, TR, lang)` — çağıran `lang` vermezse bugünkü gibi Türkçe döner; "None = global" yolu **eklenmez**.

**Testler:** İngilizce metin bekleyen ve dili `settings = {"language": "en"}`, `lang="en"` widget argümanı veya `set_language("en")` ile veren testler (~18 yer) global'e bağlı hale gelen kodu test ediyorsa, o testin hazırlığına `i18n.set_language("en")` ve `tearDown`/`addCleanup` ile `i18n.set_language("tr")` eklenir. Bu, test gövdesinde yalnızca **dil hazırlığı satırı** değişikliğidir (kullanıcı onayladı); doğrulama satırlarına dokunulmaz. Her değiştirilen test satırı rapora yazılır.

## Birimler (her biri sonunda kullanıcı TR ve EN arayüzü el ile kontrol eder, onaydan sonra commit)

1. **`i18n.py` + çekirdek pencere:** `i18n.py`, `tests/test_i18n.py`, `main.py`, `settings_page.py`, `launch_flow.py`, `profile_dialogs.py`. Kontrol: ana ekran, profil ekle/düzenle, Ayarlar, oyunu başlatma mesajları; dil TR→EN→TR.
2. **Sunucu ve içerik ekranları:** `server_widget.py`, `server_pages.py`, `server_console.py`, `server_lifecycle.py`, `server_content.py`, `installed_mods.py`, `ui_components.py`, `content_browser.py`, `card_widget.py`, `server_downloader.py`, `engine_installer.py`, `auth_window.py`. Kontrol: sunucu ekranı 6 sekme, Yüklü Modlar, içerik tarayıcı, motor kurulum ve giriş pencereleri; iki dilde.
3. **Arka plan ve yardımcı modüller:** `crash_analyzer.py`, `mod_manager.py`, `runtime_provisioner.py`, `app_updater.py`, `backup_manager.py`, `prism_meta_provider.py`, `java_provisioner.py`, `vanilla_thread.py`, `theme_manager.py`, `server_thread.py`. Kontrol: bir çökme raporu, mod/modpack indirme, güncelleme kontrolü, yedekleme mesajları; iki dilde.

## Doğrulama (her birim)
- `python tests/run_tests.py` → `OK`; test sayısı = 282 + `test_i18n.py`'deki yeni testler.
- **`tests/test_i18n.py`** (Birim 1'de eklenir, sonraki birimler genişletir):
  - `tx("A", "B", "en") == "A"`, `tx("A", "B", "tr") == "B"`, `set_language("en"); tx("A","B") == "A"`, bilinmeyen dil → Türkçe; her testten sonra dil `"tr"`'ye döner.
  - Koruma testi (AST tabanlı): dönüştürülen dosyalarda (birim birim listeye eklenir) testi `en`/`is_en` adı, `not en`, ya da herhangi bir ifadenin `"en"`/`"tr"` ile karşılaştırması olan ve iki kolu da string (veya f-string) olan hiçbir `IfExp` kalmadığını doğrular.
- **Literal korunumu (controller kontrolü):** her dönüştürülen dosyada HEAD ile çalışma ağacı arasında string literal çoklu kümesi aynı olmalı; yalnızca `"en"`/`"tr"`/`"language"` gibi dil okuma literallerinin sayısı azalabilir. Bir metnin kaybolması, değişmesi veya kopyalanması bu kontrolde görünür.
- **Taraf kontrolü (controller kontrolü):** her `tx(` çağrısının ilk argümanındaki literal, HEAD'deki ternary'nin `if en` tarafıyla aynı olmalı — AST ile ternary (`IfExp`) → `tx` çağrısı eşleştirmesi. Kısa bir betikle her dosyada HEAD'deki `IfExp` metin çiftleri listesi ile yeni `tx` argüman çiftleri listesi sırayla karşılaştırılır.
- Tanımsız ad / kullanılmayan import AST taraması temiz.

Son birimden sonra: CLAUDE.md'ye bir satır ("Arayüz metni: `tx(en, tr)` — `i18n.py`; `"..." if en else "..."` yazma"), `python -m graphify update .`, kullanıcı `.exe` dener.

## Builder'a bırakılanlar
- Hangi `en = ...` satırının silinebileceği (AST kullanım sayımıyla).
- Dönüşüm betiği ve satır kırılımları.
- Dönüşüm kuralları tablosuna uymayan nadir bir kaynak görülürse: fonksiyon parametresinden geliyorsa `lang=` ile geçir, aksi halde dokunma ve raporla.
