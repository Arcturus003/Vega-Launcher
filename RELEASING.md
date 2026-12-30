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
2. **Derle ve denetle:**
   ```
   .venv\Scripts\python.exe release_helper.py
   ```
   Testleri çalıştırır, kurulum dosyasını üretir ve pakette gizli dosya olmadığını denetler.
3. **Yayınla** (`main` dalında, takip edilmeyen dosya yokken; notlar dosyası depo dışında dursun):
   ```
   .venv\Scripts\python.exe release_helper.py --skip-build --publish --notes-file "<notlar.md>"
   ```
   Commit, push ve GitHub release'i bu komut yapar.

## Notlar
- Etiket mutlaka `vX.Y.Z` biçiminde olmalı ve `__version__`'dan büyük olmalı.
- Release'e eklenen dosya `.exe` olmalı; adında `Setup` geçen dosya tercih edilir.
- İnternet yoksa veya GitHub API limiti (saatte 60 istek/IP) aşılırsa kontrol sessizce atlanır.
- `token.json`, `credentials.json`, `launcher_config.json` `.gitignore`'dadır; asla commit etmeyin.
