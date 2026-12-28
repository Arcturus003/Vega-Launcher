<div align="center">

<img src="assets/ender_eye.png" width="96" alt="Vega Launcher logosu">

# Vega Launcher

**Windows için modlu Minecraft başlatıcısı ve yerel sunucu yöneticisi.**<br>
Modpaketlerini tek tıkla kur, her profili ayrı tut, arkadaşların için tek bir ayar dosyası açmadan sunucu aç.

[![Sürüm](https://img.shields.io/github/v/release/Arcturus003/Vega-Launcher?style=for-the-badge&color=8B5CF6&label=S%C3%BCr%C3%BCm)](https://github.com/Arcturus003/Vega-Launcher/releases/latest)
[![İndirmeler](https://img.shields.io/github/downloads/Arcturus003/Vega-Launcher/total?style=for-the-badge&color=22D3EE&label=%C4%B0ndirme)](https://github.com/Arcturus003/Vega-Launcher/releases)
[![Testler](https://img.shields.io/github/actions/workflow/status/Arcturus003/Vega-Launcher/test.yml?style=for-the-badge&label=Testler)](https://github.com/Arcturus003/Vega-Launcher/actions)
![Platform](https://img.shields.io/badge/Windows-10%20%7C%2011-0EA5E9?style=for-the-badge&logo=windows&logoColor=white)

### [⬇ Son sürümü indir](https://github.com/Arcturus003/Vega-Launcher/releases/latest)

[English](README.md) • Türkçe • [Web sitesi](https://arcturus003.github.io/Vega-Launcher/)

<img src="assets/screenshots/discover.jpg" alt="Vega Launcher — Haftanın Paketleri vitrini" width="100%">

</div>

---

## Neden Vega?

Çoğu başlatıcı ya her şeyi gizler (ve özel bir şey isteyen pakette bozulur) ya da her şeyi önüne koyar (ve seni JVM ayarlarıyla uğraştırır). Vega ikisinin arasında durur:

- **Doğru Java'yı senin yerine seçer.** Java 8, 17, 21 ve 25 otomatik indirilir ve her Minecraft sürümüyle eşleştirilir.
- **Her profil kendi dünyasıdır.** Modlar, kayıtlar, ayarlar, kaynak paketleri ve shaderlar profiller arasında karışmaz.
- **Sunucu kurmak bir sekme, bir rehber değil.** Purpur, Fabric, Forge veya NeoForge sunucusu oluştur, başlat ve arkadaşlarına hazır bir katılım paketi gönder.
- **Oyun çökünce nedenini söyler.** Dahili analiz çökme raporunu okur, olası nedeni (mixin çakışması, çift ya da eksik mod, yanlış Java, yetersiz bellek) gösterir ve ne yapman gerektiğini önerir.

---

## Özellikler

### ▶ Oyna — Profiller
<img src="assets/screenshots/profiles.jpg" alt="Profiller sekmesi" width="100%">

- Vanilla, Fabric, Quilt, Forge, NeoForge ve OptiFine profilleri; her biri kendi yükleyici sürümüyle.
- Yüklü içerik paneli: **Modlar, Kaynak Paketleri, Shaderlar, Dünyalar, Ekran Görüntüleri ve Log·Çökme** sekmeleri.
- Modları aç/kapat, **çakışan modları** bir bakışta gör, istediğin klasörü tek tıkla aç.
- **Shaderlar sekmesi:** hangi shader paketinin aktif olduğunu gör ve değiştir (Iris/Oculus veya OptiFine ayarını senin yerine yazar).
- Diskten `.mrpack` ve `.zip` modpaketi içe aktar, masaüstü kısayolu oluştur, oynama süreni takip et.
- Klavye dostu: ok tuşlarıyla profil seç, <kbd>Enter</kbd> ile oyna.

### 🔭 Keşfet — Modpaketleri, Modlar, Shaderlar
<img src="assets/screenshots/mods.jpg" alt="Detay panelli mod tarayıcısı" width="100%">

- **Modrinth** ve **CurseForge**'da tek yerden ara; sürüme, yükleyiciye ve kategoriye göre filtrele.
- **Haftanın Paketleri:** her hafta değişen, popüler ve yakın zamanda güncellenmiş beş modpaketlik vitrin.
- Görseller, indirme sayıları, sürüm seçici ve **Tarayıcıda Aç** bağlantısı içeren detay paneli.
- Doğrudan seçtiğin profile kur; zaten yüklü olanlar rozetle işaretlenir.
- "Daha Fazla Göster" ile bir Modrinth aramasında 96 sonuca kadar listele.

### 🖥 Yönet — Sunucum
- **Purpur (eklenti), Fabric, Forge ve NeoForge** için tek tık sunucu kurulumu; doğru Java otomatik seçilir.
- Filtreli ve aramalı canlı konsol, oyuncu listesi (op, at, yasakla, özel mesaj), TPS göstergesi (Purpur'da sayısal).
- **Başlat / Yeniden Başlat / Durdur**, LAN adresini kopyalama ve internetten oynamak için **UPnP ile port açma**.
- `server.properties`'i formdan düzenle, Modrinth'ten mod/eklenti kur, yüklü olanları gör ve kaldır.
- Yedekler: al, geri yükle, sil; Google Drive ayarlıysa sunucu yedekleri **Google Drive**'a da yüklenir.
- **Arkadaş katılım paketi:** arkadaşlarının içe aktarabileceği bir `.mrpack` ve yanında kurulum rehberi hazırlar; yalnızca sunucuda çalışan modlar dışarıda kalır.

### ⚙ Ayarlar
<table>
<tr>
<td width="50%"><img src="assets/screenshots/java_memory.jpg" alt="Java ve bellek ayarları"></td>
<td width="50%"><img src="assets/screenshots/themes.jpg" alt="Tema ayarları"></td>
</tr>
</table>

- Kurulum durumu gösterilen Java sürümleri, özel Java yolu, ek JVM argümanları.
- Bilgisayarının belleğine göre hesaplanan **güvenli RAM aralığı**; Windows'a yetecek bellek bırakılır.
- Minecraft boyutlarından adını alan beş tema (End Ametisti, Ender Gözü, Nether Közü, Yemyeşil Mağara, Sculk Yankısı), özel arka plan resmi, ortam parçacıkları.
- Türkçe ve İngilizce arayüz, yeniden başlatmadan değiştirilebilir.
- Microsoft hesabıyla giriş; oturum bilgileri bilgisayarında Windows DPAPI ile şifrelenir.
- Dahili güncelleyici: yeni sürümler başlatıcının içinden duyurulur ve kurulur.

---

## Kurulum

1. [Son sürümden](https://github.com/Arcturus003/Vega-Launcher/releases/latest) `VegaLauncher_Setup_vX.Y.Z.exe` dosyasını indir.
2. Çalıştır. Windows SmartScreen *"Windows bilgisayarınızı korudu"* derse **Ek bilgi → Yine de çalıştır**'a tıkla (kurulum dosyası henüz kod imzalı değil).
3. Vega Launcher'ı aç, Microsoft hesabınla giriş yap ve **OYNA**'ya bas.

**Gereksinimler:** Windows 10 veya 11 (64 bit), Minecraft: Java Edition hesabı, ilk kurulum için internet bağlantısı. Java senin için indirilir.

Güncelleme: başlatıcı açılışta yeni sürüm olup olmadığına bakar ve kurmayı önerir. Yeni sürümü eskisinin üzerine de kurabilirsin; profillerin ve ayarların korunur.

---

## Sık Sorulanlar

<details>
<summary><b>Profillerim ve dünyalarım nerede duruyor?</b></summary>

Her profilin kendi klasörü var; profil başlığındaki <b>Klasörü Aç</b> düğmesini kullan. Sunucular <code>%APPDATA%\.vega_launcher\servers</code> içinde.
</details>

<details>
<summary><b>Mevcut .minecraft klasörümü kullanabilir miyim?</b></summary>

Evet. Alt çubuktaki <b>.MİNECRAFT</b> düğmesi onu açar; başka başlatıcılardaki modpaketlerini <code>.zip</code> veya <code>.mrpack</code> olarak içe aktarabilirsin.
</details>

<details>
<summary><b>Oyun çöktü, ne yapmalıyım?</b></summary>

Olası nedeni ve çözüm önerisini gösteren bir çökme penceresi otomatik açılır. Profilin <b>Log·Çökme</b> sekmesinde son log ve çökme raporu okumak ya da paylaşmak için durur.
</details>

<details>
<summary><b>Veri topluyor mu?</b></summary>

Analitik ya da izleme yok. Başlatıcı yalnızca çalışması için gereken servislere bağlanır: Microsoft girişi, Mojang, Modrinth, CurseForge, Java ve yükleyici indirme sunucuları, güncellemeler için GitHub ve yalnızca sunucu yedeği kullanıyorsan Google Drive. Ayrıntılar <a href="PRIVACY_POLICY.md">gizlilik politikasında</a>.
</details>

---

## Kaynaktan derleme

Gereksinimler: Windows ve Python 3.12+.

```powershell
git clone https://github.com/Arcturus003/Vega-Launcher.git
cd Vega-Launcher
python -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Testleri çalıştır (ekransız, ~20 sn):

```powershell
python tests/run_tests.py
```

Sürüm derlemeleri PyInstaller ve Inno Setup kullanır; bkz. [RELEASING.md](RELEASING.md).

---

## Geri bildirim

Bir hata mı buldun ya da bir fikrin mi var? [Issue aç](https://github.com/Arcturus003/Vega-Launcher/issues). **Log·Çökme** sekmesindeki log'u eklersen çökmeleri düzeltmek çok daha kolay olur.

## Lisans

Telif hakkı © 2026 Arcturus. Tüm hakları saklıdır — bkz. [LICENSE](LICENSE).
Vega Launcher, Mojang Studios veya Microsoft ile bağlantılı değildir. Minecraft, Mojang Synergies AB'nin ticari markasıdır.
