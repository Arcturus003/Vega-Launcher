# Vega Launcher (`quick-pythagoras` / `Vega-Launcher`)

PySide6 (Qt 6) Minecraft başlatıcısı ve yerel sunucu yöneticisi. Zorunlu kurallar `.claude/rules/` altında: PySide6 thread/sinyal güvenliği, headless test koşucusu (`.venv/Scripts/python.exe tests/run_tests.py`), sırlar, graphify, spec-driven development.

- Mimariyi anlamak için dosya dosya okumadan önce graphify grafiğini sorgula (`python -m graphify query "<anahtar>" --budget 2000`).
- Alan sözlüğü: `GLOSSARY.md` · ürün vizyonu: `PRODUCT.md` · tasarım tokenları: `DESIGN.md`.
- Kod haritası: `main.py` (pencere iskeleti, navigasyon, profil listesi, tema/dil) · `profile_dialogs.py` (profil ekle/düzenle, kurulum/ilerleme modalları, font yükleme) · `settings_page.py` (Ayarlar sekmesi, `SettingsPageMixin`) · `launch_flow.py` (Oyna→token→Java→başlat→kapanış, `LaunchFlowMixin`) · `version_info.py` (sürüm sabitleri) · `installed_mods.py` (Yüklü Modlar paneli) · `server_widget.py` (sunucu ekranı iskeleti, liste/seçim, tema/dil) · `server_pages.py` (6 sunucu sekmesinin kurulumu) · `server_console.py` (konsol, oyuncular) · `server_lifecycle.py` (başlat/durdur/izleme) · `server_content.py` (sunucu kurma, ayarlar, yedekler, Modrinth). Testler konu adlı: `tests/test_<konu>.py`.
- Arayüz metni: `tx("English", "Türkçe")` (`i18n.py`); dil `i18n.set_language` ile tek yerden. `"..." if en else "..."` yazma. Başlarken dili saklayan thread'ler ve `lang` parametreli fonksiyonlar `tx(en, tr, lang)` kullanır.
- Derleme/sürüm: `build_vega_launcher` skill'i ve `RELEASING.md`. Kurulum paketinde `build_out\main\token.json` ve `build_out\main\_internal\token.json` **asla** bulunmamalı.
