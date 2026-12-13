# Yeni Sürüm Yayınlama (Vega Launcher)

Uygulama açılışta `https://api.github.com/repos/Arcturus003/Vega-Launcher/releases/latest`
adresini kontrol eder. Release etiketi (ör. `v1.1.0`) `version_info.py` içindeki `__version__`
değerinden büyükse kullanıcıya güncelleme sorulur, release'e eklenmiş `.exe` indirilir
ve sessizce kurulur, ardından uygulama yeniden açılır.

## Adımlar

1. **Sürümü artır** (iki yer de AYNI olmalı):
   - `version_info.py` → `__version__ = "1.1.0"`
   - `setup.iss` → `#define MyAppVersion "1.1.0"`
   - `setup.iss` → `turkish.WhatsNew` / `english.WhatsNew`: kurulumun güncelleme ekranındaki "Bu sürümde" maddeleri (en fazla 3)
2. **Derle:** PyInstaller ile `build_out\main\` klasörünü üret (build_vega_launcher skill'i),
   sonra Inno Setup ile `setup.iss`'i derle → `build_out\VegaLauncher_Setup_v1.1.0.exe`.
3. **Commit + etiket + push:**
   ```
   git add -A
   git commit -m "v1.1.0"
   git tag v1.1.0
   git push origin main
   git push origin v1.1.0
   ```
   (Dal adınız `master` ise `main` yerine onu yazın: `git branch --show-current`.)
4. **GitHub Release oluştur:** github.com/Arcturus003/Vega-Launcher → *Releases* →
   *Draft a new release* → etiket `v1.1.0` seç → `VegaLauncher_Setup_v1.1.0.exe` dosyasını
   ekle → **Publish release**. ("Pre-release" veya taslak release'ler kullanıcılara gösterilmez.)

## Notlar
- Etiket mutlaka `vX.Y.Z` biçiminde olmalı ve `__version__`'dan büyük olmalı.
- Release'e eklenen dosya `.exe` olmalı; adında `Setup` geçen dosya tercih edilir.
- İnternet yoksa veya GitHub API limiti (saatte 60 istek/IP) aşılırsa kontrol sessizce atlanır.
- `token.json`, `credentials.json`, `launcher_config.json` `.gitignore`'dadır; asla commit etmeyin.
