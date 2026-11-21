# Sunucu Katılım Paketi — Tasarım + Plan (hafif süreç)

Tarih: 2026-11-22 · Durum: onay bekliyor

## Amaç
Sunucu sahibi, arkadaşlarının sunucuya katılması için gereken istemci profilini tek dosya (`.mrpack`) olarak üretir ve Discord vb. ile gönderir. Arkadaş, Vega'daki mevcut "Zip'ten Kur" ile (veya Prism / Modrinth App ile) kurar; sunucu çok oyunculu listesinde hazır gelir.

## Hedef dışı
Vega'dan Vega'ya otomatik senkron; Google Drive paylaşımı; istemciye özel modlar (minimap, shader — sunucuda yok, arkadaş kendisi ekler); config/resourcepack aktarımı; paket güncelleme bildirimi.

## Davranış
- Sunucu ekranı **Modlar** sekmesine "Arkadaşlar için paket oluştur" düğmesi (`tx`). Tıklayınca kayıt penceresi (`<sunucu adı>-join.mrpack`), ardından arka planda üretim + ilerleme; bitince başarı/hata mesajı.
- Paket içeriği (Modrinth `.mrpack` formatı, `formatVersion: 1`):
  - `dependencies`: `minecraft` = sunucunun MC sürümü; loader `fabric-loader` / `quilt-loader` / `forge` / `neoforge` + sürümü. Paper/Purpur/Spigot/vanilla sunucu → yalnızca `minecraft` (istemci vanilla).
  - `files`: sunucu `mods/` içindeki her `.jar` için sha1+sha512; Modrinth `POST /v2/version_files` (sha512, toplu) ile eşleşenler indirme bağlantısıyla girer.
  - `overrides/mods/`: Modrinth'te bulunamayan jar'lar dosya olarak.
  - `overrides/servers.dat`: tek kayıtlı sunucu (ad = sunucu adı, ip = Playit adresi varsa o, yoksa `copy_server_address`'in kullandığı adres).
- Loader sürümü `RuntimeSpec.loader_version` boşsa sunucu `libraries/` klasöründen okunur; bulunamazsa hata mesajı (paket üretilmez — sürümsüz `.mrpack` kurulamaz).
- Ağ yoksa / Modrinth hata verirse: tüm jar'lar `overrides/mods/`'a girer, kullanıcıya "paket büyük olabilir" uyarısı.

## Tasarım kararları (benim kararlarım)
- Saf mantık yeni `join_pack.py`'de, Qt'siz: `build_join_pack(server_dir: str, server_name: str, address: str, out_path: str, transport=ModrinthAPI, lang: str = "tr") -> JoinPackResult` (`JoinPackResult`: `path`, `linked: int`, `bundled: int`, `warning: str | None`). `write_servers_dat(entries: list[tuple[str, str]]) -> bytes` (sıkıştırılmamış NBT, ~30 satır; `nbtlib` bağımlılığı eklenmez).
- Modrinth toplu sorgu `ModrinthAPI`'ye tek metot: `get_versions_by_hashes(hashes: list[str], algorithm="sha512") -> dict` (mevcut `_get` deseniyle `_post` eklenir).
- UI: `server_content.py`'de `create_join_pack(self, checked=False)` + `JoinPackThread(QThread)` (sinyal: `pack_finished = Signal(object)`; `finished` yeniden tanımlanmaz); thread referansı `self._api_threads`'te tutulur. Düğme `server_pages.py` `_build_mods_page`'de.
- İstemciye özel modlar dahil edilmez: sunucu klasöründe zaten yoklar; amaç "bağlanmaya yetecek" profil.

## Plan (tek seferde, ben yaparım)
1. `join_pack.py` + `tests/test_join_pack.py` (önce testler): sahte transport ile — eşleşen jar `files`'a, eşleşmeyen `overrides/mods/`'a; Fabric/Forge/NeoForge/Paper için doğru `dependencies`; transport hata → hepsi override + `warning`; `servers.dat` baytlarının NBT yapısı (kök compound → `servers` list → `name`/`ip` string) ayrıştırılarak doğrulanır; zip içinde `modrinth.index.json` geçerli JSON.
2. `ModrinthAPI.get_versions_by_hashes` + testi.
3. UI: düğme, thread, mesajlar (`tx`); `CONVERTED_FILES` koruma testi geçmeye devam eder.
4. `python tests/run_tests.py` → OK (288 + yeni testler).
5. Tek inceleme (orta model), ardından senin el ile kontrolün: Fabric/Forge sunucudan paket üret → Vega'da "Zip'ten Kur" ile kur → çok oyunculu listesinde sunucu görünüyor mu, bağlanıyor mu. Onaydan sonra commit ve birleştirme.
