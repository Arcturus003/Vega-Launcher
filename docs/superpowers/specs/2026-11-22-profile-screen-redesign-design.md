# Profil ekranı yeniden tasarımı

Tarih: 2026-11-22 · Durum: taslak, onay bekliyor

## Amaç ve neden

Ana "Profiller" ekranı şu an dağınık görünüyor ve en önemli eylem (OYNA) kalabalığın içinde kayboluyor. Somut sorunlar:

- Ekranın en güçlü rengi (mor dolgu) dokuz adet "AÇIK" butonunda. OYNA ise onlardan daha az dikkat çekiyor.
- Seçili profil dört yerde birden tekrar ediyor: üstteki kart, profil listesi, alttaki dock (`ActionBar`) ve durum çubuğu. Başlık butonlara çarpıp kesiliyor.
- Mod adları ham dosya adı olarak görünüyor (`%5 B1.21.1%5 D%20 Security Craft…`, `1277995 9103929`).
- Sol sütun, yalnızca iki profil için yarım ekran kaplıyor. Mod listesi ise sıkışmış.
- Sekmeler ve eylem butonları aynı stilde, Minecraft fontu da `DESIGN.md`'nin izin verdiğinden fazla yerde kullanılıyor.

Hedef: tek odak noktası olan bir ekran. Üstte profil ve OYNA, altında o profilin içeriği tam genişlikte. Buna ek olarak, kodda zaten var olup ekranda görünmeyen bilgiler (oyun süresi, son çökme, sunucu durumu, mod güncellemeleri) ekrana çıkarılacak.

Referans taslaklar bu sohbette çizildi. Bileşenler aşağıda tarif ediliyor.

## Hedefler

1. Profil kartı: kapak görseli, başlık, alt başlık, çipler (MC sürümü, loader, RAM, oyun süresi) ve sağda OYNA.
2. Profil seçici: başlığa tıklayınca açılan, aramalı bir açılır menü. Liste son oynanana göre sıralanıyor; altında "Yeni profil" ve "Zip'ten kur" var. Çok sayıda profil olacağı varsayılıyor.
3. OYNA butonu ilerlemeyi kendisi gösteriyor: soldan dolan bir arka plan, ana metin ("Java hazırlanıyor") ve küçük bir alt satır ("%40 · 38 MB/s"). Oyun çalışırken `Oyunda · Durdur`.
4. Profiller ekranında alttaki dock (`ActionBar`) ve durum çubuğu görünmüyor. Diğer ekranlarda (Modpaketleri, Modlar, Shaderlar, Sunucum, Ayarlar) altta ince bir çubuk kalıyor: seçili profil adı, küçük çipler ve küçük bir OYNA. Bu küçük OYNA da ilerlemeyi gösteriyor. (Kullanıcı kararı.)
5. Sekmeler (Modlar, Dünyalar, Ekran görüntüleri, Log ve çökmeler) alt çizgili ve tam genişlikte.
6. Mod satırı: ikon, temiz ad, sürüm, küçük açma/kapama anahtarı ve soluk bir çöp kutusu ikonu.
7. Mod filtreleri (`Tümü N · Kapalı N · Güncelleme var N`) ve güncellenebilir modlarda siyan `↑ yeni sürüm` rozeti.
8. Son açılış çöktüyse profil kartının altında kırmızı bir şerit ("Son açılış çöktü: <başlık> · Nedenini gör →").
9. Sunucu çalışırken kenar çubuğunda "Sunucum" yanında yeşil nokta ve oyuncu sayısı (`2/8`).
10. Profilin banner'ı yoksa modpack görseli otomatik olarak kapak yapılıyor.
11. Kenar çubuğuna ikonlar ekleniyor.
12. **Yazılar mevcut hâlinde kalıyor (kullanıcı kararı).** Font aileleri, büyük harf kullanımı ve etiket metinleri değişmiyor: Minecraft fontlu `OYNA`, `KURULU MODLAR`, `AÇIK`/`KAPALI`; büyük harfli `SEÇİLİ PROFİL`, `MODLAR`, `DÜNYALAR`, `EKRAN GÖRÜNTÜLERİ`, `LOG / ÇÖKME`; "Profillerde ara…", "+ Yeni Profil", "Zip'ten Kur" gibi metinler aynen kalıyor. Taslaklardaki küçük harfli etiketler yalnızca yer tutucu. Yeni eklenen öğeler (filtre çipleri, çökme şeridi, oyun süresi) de aynı stili kullanıyor: sekme/başlık niteliğindekiler büyük harf, açıklama metinleri normal.
    - Bu kural yalnızca arayüz yazılarını kapsıyor. Bozuk mod adlarının temizlenmesi (Parça 2) devam ediyor, çünkü o adlar tasarlanmış metin değil, dosya adı hatası.

## Hedef dışı

- Başlatma mantığı (`launch_flow.py`'deki token → Java → indirme → başlatma sırası) değişmiyor. Yalnızca görüntülendiği yer değişiyor. Tek istisna, çökme modalının otomatik açılmasının kaldırılması (Parça 3).
- Java ve vanilla indirmesindeki modal `QProgressDialog`'lar bu turda kalıyor.
- Güncelleme rozeti yalnızca bilgi veriyor. Tek tıkla mod güncelleme bu turda yok.
- Modpaketleri, Modlar, Shaderlar, Sunucum ve Ayarlar ekranlarının iç düzeni değişmiyor. Yalnızca kenar çubuğu ikonları eklenecek.
- Parçacıklar, sesler ve tema sistemi kaldırılmıyor.

## Anti-hedefler

Teknik olarak çalışsa bile aşağıdakilerden biri olursa iş başarısız sayılır:

- Bir başlatma yolunun (vanilla indirme, Java indirme, hata, iptal, oyun kapanışı) OYNA butonunu yanlış durumda bırakması. Örneğin buton kilitli kalıyor ya da metni "İndiriliyor..." olarak donuyor.
- 389 modluk bir profilde mod sekmesinin açılırken arayüzü dondurması. Jar okuma ve hash hesaplama ana thread'de yapılmamalı.
- `Return` ile oynama, `Delete` ile silme ve sağ tık menüsü gibi mevcut profil kısayollarının kaybolması.
- Seçilen temadan bağımsız, sabit kodlanmış mor kullanılması. Renkler `theme_manager` temasından gelmeli.

## Kısıtlar

- PySide6 thread kuralları (`.claude/rules/pyside6.md`): arka plan işleri yalnızca sinyal ile arayüze dokunur, thread referansları `self._api_threads` benzeri bir listede tutulur ve özel bitiş sinyali `finished` olarak adlandırılmaz.
- Bütün yeni metinler `tx("English", "Türkçe")` ile yazılıyor.
- Her parçanın sonunda `python tests/run_tests.py` yeşil olmalı. Bir parça bitmeden diğerine geçilmiyor.
- İş bittiğinde `DESIGN.md`'nin "Layout Hierarchy" bölümü yeni düzene göre güncelleniyor (dock ve sağ çekmece maddeleri).

## Yaklaşımlar

Üç yol değerlendirildi:

- **A) Parça parça (seçildi).** İş, dört bağımsız ve test edilebilir parçaya bölünüyor. Bir şey bozulursa hangi parçada olduğu belli oluyor. Bedeli şu: yeni görünümün tamamı ancak dördüncü parçanın sonunda görülüyor.
- **B) Önce ayrı bir prototip.** Sahte verilerle bağımsız bir pencere yapılıp onaylandıktan sonra taşınıyor. Fazladan bir tur iş gerektiriyor. Çizimler zaten onaylandığı için gereksiz bulundu.
- **C) Yalnızca en kötü kısımları düzeltmek.** AÇIK → anahtar, temiz adlar ve başlığın kesilmesi. Ucuz, ama istenen tasarımın büyük kısmı yapılmamış oluyor.

Kullanıcı A'yı seçti.

## Mevcut kod (keşif bulguları)

- `ActionBar` (`ui_components.py:346`) `main.py:671`'de oluşturuluyor ve `content_layout`'un en altına ekleniyor. Yani tüm sekmelerde görünüyor. `launch_flow.py` yalnızca `self.action_bar.play_btn` (setText/setEnabled) ve `self.action_bar.progress` (setVisible/setRange/setValue) ile konuşuyor. Durum metinleri `self.statusBar().showMessage(...)` ile gidiyor.
- Profil listesi `self.profile_list` (`QListWidget`, `main.py:551`). Bu nesne 40'tan fazla yerde ve testlerde kullanılıyor: seçim, sağ tık menüsü, `Return`/`Delete` kısayolları, `refresh_profile_list`.
- Kapak: profillerde zaten bir `banner` alanı var. Bu alan bir preset adı ya da bir dosya yolu olabiliyor. `_update_hero_card_banner` (`main.py:1237`) ile çiziliyor ve profil düzenleme diyaloğundan seçilebiliyor.
- Oyun süresi `profiles[pid]["playtime"]` (saniye) olarak saklanıyor (`launch_flow.py:469`, `profile_store.py:566`). Son oynama zamanı saklanmıyor.
- Çökme analizi `CrashAnalyzer.analyze_profile` (`crash_analyzer.py:106`) bir `CrashReport` döndürüyor ama kalıcı olarak saklanmıyor.
- Mod adları `_format_mod_display_name` (`installed_mods.py:22`) içinde yalnızca dosya adından tahmin ediliyor. URL kodlaması çözülmüyor ve jar içi metadata okunmuyor.
- Mod başına güncelleme kontrolü `vega_mcp_server.py:950` (`vega_check_mod_updates`; hash kodu yaklaşık 1007–1033. satırlarda) içinde var: SHA-1 ile Modrinth `version_files` toplu sorgusu. Uygulamanın kendisi bunu kullanmıyor. `ModrinthAPI.get_versions_by_hashes` (`mod_manager.py:234`) ortak çağrı noktası.
- Sunucu durumu `server_widget.is_running()` ve `lbl_server_status` metniyle tutuluyor. Kenar çubuğunun (`NavBar`, `ui_components.py:171`) bundan haberi yok.

## Parçalar

### Parça 1: Düzen, profil seçici, OYNA

- Profil kartı mevcut hero kartın yerini alıyor. Kapak çizimi için `_update_hero_card_banner` yeniden kullanılıyor.
- Profil seçici bir açılır pencere (`Qt.Popup` bir `QFrame`). İçinde **mevcut** `self.profile_list` nesnesi taşınıyor. Nesne yeniden yaratılmıyor; böylece sinyalleri, kısayolları ve testleri korunuyor. Arama kutusu satırları gizliyor. "Yeni profil" ve "Zip'ten kur" mevcut slotlara bağlanıyor.
- Sıralama için `last_played` (unix zaman damgası) alanı, `playtime`'ın yazıldığı yerlere eklenecek. Bu alan olmayan profiller listenin sonuna gidiyor.
- OYNA: `ActionBar` artık görünmüyor. Ancak `self.action_bar.play_btn` ve `self.action_bar.progress` arayüzü korunuyor, böylece `launch_flow.py` değişmeden kalıyor. Bunun için profil karttaki yeni buton bu iki özelliğin yerini tutan bir nesne üzerinden erişilebilir olacak. `progress.valueChanged` / `setVisible`, butonun kendi dolgu çizimini sürüyor. Butonun alt satırı, meşgulken `statusBar().messageChanged` sinyalinden besleniyor. Durum çubuğu gizleniyor ama nesne ve mesajları yaşamaya devam ediyor.
- İnce çubuk: diğer ekranlarda görünüyor, Profiller ekranında gizleniyor. İki OYNA (kart ve ince çubuk) aynı durumu gösteriyor. Bu yüzden cephe, `setText` / `setEnabled` / `progress` çağrılarını iki butona birden yansıtıyor. Böylece `launch_flow.py` tek bir buton görmeye devam ediyor.
- `.MİNECRAFT` klasör butonu kartın `⋯` menüsüne taşınıyor.
- Kenar çubuğuna Tabler tarzı ikonlar ekleniyor. Menü yazıları ve fontları aynen kalıyor.

### Parça 2: Mod listesi

- `ModItemWidget`: `AÇIK`/`KAPALI` metni ve Minecraft fontu kalıyor. Ancak buton küçülüyor ve dolgulu mor yerine çerçeveli/soluk bir stile geçiyor; böylece ekrandaki tek dolgulu mor OYNA oluyor. Taslaktaki metinsiz anahtar uygulanmıyor. `toggle_mod` mantığı aynı kalıyor. Çöp kutusu soluk görünüyor ve üzerine gelince kırmızıya dönüyor.
- Temiz ad: yeni bir saf fonksiyon jar içinden okuma yapıyor. Sırasıyla `META-INF/neoforge.mods.toml` → `META-INF/mods.toml` (`displayName`, `version`) → `fabric.mod.json` → `quilt.mod.json` (`name`, `version`) deneniyor. Hiçbiri yoksa URL kodlaması çözülmüş `_format_mod_display_name` kullanılıyor. O da yalnızca sayısal bir ID üretiyorsa ad "Bilinmeyen mod" oluyor ve dosya adı alt satırda eş aralıklı yazılıyor. Okuma bir arka plan thread'inde yapılıyor ve sonuç `(yol, mtime, boyut)` anahtarıyla önbelleğe alınıyor.
- Filtre çipleri: `Tümü`, `Kapalı` ve `Güncelleme var`. Mevcut aramayla birlikte çalışıyorlar.
- Güncelleme rozeti: mod sekmesi açılınca arka plan thread'i SHA-1'leri hesaplıyor ve `get_versions_by_hashes` ile sorguluyor. Mantık `mod_manager.py`'deki yeni bir yardımcıya yazılıyor. MCP sunucusuna dokunulmuyor. Sonuç oturum boyunca önbellekte tutuluyor. Ağ yoksa çip ve rozetler sessizce gizleniyor.

### Parça 3: Bilgi eklemeleri

- Oyun süresi çipi: `last_played` ve `playtime`'dan "dün · 42 sa" gibi bir metin üretiliyor. `playtime` 0 ise çip görünmüyor.
- Çökme şeridi: oyun sıfır olmayan kodla kapanınca, mevcut çökme analizinin sonucundan `profiles[pid]["last_crash"] = {"title", "ts"}` yazılıyor. Oyun 0 koduyla kapanınca bu alan siliniyor. Şeritte bir de kapatma (×) düğmesi var. **Şerit, kendiliğinden açılan çökme penceresinin yerini alıyor (kullanıcı kararı).** `launch_flow.py:485-504`'teki oyun kapanış yolu artık `VegaCrashDetectiveModal`'ı otomatik açmıyor. Analiz yine çalışıyor ve sonucu `last_crash`'e yazılıyor. "Nedenini gör", aynı modalı o profilin son çökme analiziyle açıyor. Başlatma akışında değişen tek yer bu çağrı; başlatma sırası aynı kalıyor.
- Sunucu noktası: sunucu ekranı bir durum sinyali yayıyor (çalışıyor, oyuncu sayısı, maksimum). `NavBar` bu sinyalle "Sunucum" satırını güncelliyor.

### Parça 4: Otomatik kapak

- `banner` boş ve profilin bir modpack `project_id`'si varsa, arka plan thread'i modpack logosunu ya da ilk ekran görüntüsünü indiriyor. Görsel bir kez bulanıklaştırılıp karartılarak (QSS blur yapamadığı için) profil klasörüne `cover.jpg` olarak kaydediliyor ve `banner` bu dosyayı gösteriyor.
- Kullanıcının kendi seçtiği banner'ın üzerine asla yazılmıyor.

## Yazarın kararları (inceleme sonrası)

Bunlar, inceleme sonrası verdiğim kararlar. Kullanıcı ayrıca onaylamadı:

- **Cephe (facade) kalıcı.** `self.action_bar.play_btn` / `.progress` arayüzü bu turun son hâli. `launch_flow.py` ve buna dokunan testler (`test_customization_system`, `test_localization_en`, `test_repeated_click_guards`) değiştirilmeden geçmeli. `ActionBar`'ın silinip `launch_flow`'un taşınması ayrı bir iş.
- **OYNA alt satırı.** İçerik şu: kısa durum metni (`statusBar().messageChanged`'den) ve yüzde (`progress` değerinden). Taslaktaki hız bilgisi (MB/s) için yapılandırılmış bir kaynak yok, o yüzden alt satıra konmuyor. Zaman aşımlı mesajlar bittiğinde alt satır yalnızca yüzdeyi gösteriyor.
- **`last_played`.** Oyun süresiyle birlikte, oturum sonunda (`add_playtime` içinde) yazılıyor. Bu yolla `launch_flow.py`'ye dokunmak gerekmiyor. Çöken oturumlar da kapanışta bu yoldan geçiyor; yalnızca launcher'ın kendisi zorla öldürülürse kayıt kaçıyor. Yeni profil oluşturulduğunda da yazılıyor, böylece yeni profiller listenin dibine düşmüyor. Bu alan olmayan eski profiller sona sıralanıyor.
- **Güncelleme kontrolü.** Yeni yardımcı `mod_manager.py`'de yazılıyor ve `get_versions_by_hashes(..., algorithm="sha1")` ile çağrılıyor. `vega_mcp_server.py` (hash kodu yaklaşık 1007–1033. satırlarda) **değiştirilmiyor**. Kapalı (`.disabled`) modlar da kontrol ediliyor.
- **Kısayollar.** Profil ekranındayken `Return`, seçici kapalı olsa da seçili profili oynatıyor (kısayol pencere bağlamına taşınıyor). `Delete` ve sağ tık yalnızca seçici açıkken çalışıyor. Silme onayı açılmadan önce popup kapanıyor.
- **"Güncelleme var" çipi.** Kontrol bitene kadar gizli kalıyor.

## Yapıcıya kalan kararlar

- OYNA butonunun tam boyutu, dolgu animasyonu ve hover durumu (`DESIGN.md` hareket kuralları içinde kalmalı).
- Profil adından alt başlık çıkarma kuralı. Örneğin çift boşluk veya köşeli parantezden bölmek. Bölünemiyorsa tek satır, kısaltılmış ve tooltip'li gösteriliyor.
- Popup'ın klavye ile gezinmesi ve odak davranışı.
- Kapak görselinin CurseForge mı Modrinth mı kaynaklı olduğu (profilin geldiği kaynağa göre).
- Parça başına testlerin ayrıntısı. Asgari olarak: OYNA'nın bütün başlatma sonuçlarında doğru duruma dönmesi, jar metadata okuyucusu, ad yedek kuralları, `last_crash` yazma/silme ve oyun süresi biçimi.

## Kabul listesi

- [ ] OYNA, profil kartında ilerlemeyi gösteriyor ve her başlatma sonucunda normal hâline dönüyor.
- [ ] Profiller aramalı açılır menüden değişiyor, liste son oynanana göre sıralı, `Return`/`Delete`/sağ tık çalışıyor.
- [ ] Dock ve durum çubuğu görünmüyor, seçili profil bilgisi tek yerde.
- [ ] Ekran görüntüsündeki mod adları temiz görünüyor, okunamayanlar "Bilinmeyen mod" + dosya adı.
- [ ] 389 modlu profilde mod sekmesi arayüzü dondurmadan açılıyor.
- [ ] Filtre çipleri ve güncelleme rozetleri çalışıyor, ağ yokken hata göstermiyor.
- [ ] Oyun süresi, çökme şeridi ve sunucu noktası doğru durumda görünüp kayboluyor.
- [ ] Banner'ı olmayan modpack profilleri otomatik kapak alıyor, kullanıcı banner'ı korunuyor.
- [ ] Bütün temalarda renkler temadan geliyor.
- [ ] `python tests/run_tests.py` yeşil ve `DESIGN.md` güncel.
