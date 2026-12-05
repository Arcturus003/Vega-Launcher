# Mağaza Izgarası Toparlama (Modpaketleri / Modlar / Shaderlar) — Kısa Tasarım

## Amaç
Mağaza sekmeleri sade ve taranabilir olsun: başlıklar kesilmesin, her kartta tek bir bilgi satırı olsun, filtre alanı daha az yer kaplasın. Kullanıcının hedefi: "sayfanın planlanması daha iyi olsun".

## Kapsam
Üç sekme de aynı bileşenleri kullandığı için (`ModrinthBrowser` — `main.py:619/625/629`, `CardWidget`) değişiklik üçüne birden uygulanır (kullanıcı kararı).

## Yaklaşımlar
- **Seçilen — mevcut bileşenleri yerinde düzenlemek:** `card_widget.py` (`CardWidget`) ve `content_browser.py` (`ModrinthBrowser` üst kısmı).
- Yeni kart sınıfı: ikon yükleme/önbellek/tema kodu kopyalanır, testler eski sınıfa bağlı. Elendi.
- Yalnızca QSS: başlık kırpılması ve "0" düzen/mantık sorunu, stille çözülmez. Elendi.
- Görsel yön (kullanıcı seçti): "A — Toparlanmış ızgara". B (öne çıkan bant) ve C (liste + sabit detay paneli) reddedildi.

## Tasarım
- **Üst satır:** Arama · Sıralama · Sürüm · Yükleyici · Modrinth/CurseForge seçici tek satırda. Açılır menüler içerik genişliğinde, yalnızca arama kutusu genişler. Ayrı filtre satırı kalkar.
- **Kategori çipleri** (yalnızca Modpaketleri): Minecraft fontu yerine gövde fontu; normal yazım ("Tümü", "FPS / Performans", "Macera RPG", "Teknoloji", "Vanilla+"), `tx()` ile iki dilli.
- **Kart:**
  - Başlık 2 satıra kadar tam görünür (kesilmez); daha uzunsa `…` ile kısaltılır ve tooltip'te tam hali gösterilir.
  - Kart yüksekliği ~148px (önceden sabit 132px). *Claude'un kararı.*
  - Sağ üstteki sürüm rozeti kalkar; sürüm alt bilgi satırına taşınır.
  - Bilgi satırı: `⬇ <indirme> · <sürüm> · <kategori>`; takipçi sayısı yalnızca >0 ise gösterilir.
  - Kaynak rozeti (CurseForge/Modrinth) kalkar.
  - "Güncelle" butonu aynen kalır.
- **Yükleyici bilgisi kartta yok:** arama sonuçlarında güvenilir gelmiyor; mevcut kategori bilgisi korunur. *Claude'un kararı.*

## Kapsam Dışı
Sağ detay çekmecesi, arama/filtre mantığı, ince başlatma çubuğu, ikon yükleme hattı, tema sistemi.

## Kabul Kontrol Listesi
- `python tests/run_tests.py` geçer; kart/filtre testleri (`test_content_browser.py`, `test_customization_system.py`, `test_localization_en.py`, `test_modpack_tab_redesign.py`, `test_repeated_click_guards.py`) gerekiyorsa güncellenir.
- Üç sekmede uygulama ekran görüntüsü: başlık kesilmiyor, "0" yok, kaynak rozeti yok, üst kısım tek satır.
- Tema değiştirildiğinde kart renkleri hâlâ güncelleniyor (`set_theme`).
