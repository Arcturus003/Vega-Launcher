; MyAppVersion version_info.py icindeki __version__ ile AYNI olmalidir (bkz. RELEASING.md)
#define MyAppVersion "4.0.0"
; Onizleme derlemeleri bunlari /D ile degistirir; gercek kurulumda dokunma.
#ifndef MyAppId
  #define MyAppId "Vega Launcher"
#endif
#ifndef DataRoot
  #define DataRoot "{userappdata}\.vega_launcher"
#endif
#ifndef IconName
  #define IconName "Vega Launcher"
#endif
#ifndef PayloadDir
  #define PayloadDir "build_out\main"
#endif
; Uygulama penceresinin basligi (main.py: "Vega Launcher — by " + __author__)
#define AppWindowTitle "Vega Launcher — by Arcturus"

[Setup]
AppId={#MyAppId}
AppName=Vega Launcher
AppVersion={#MyAppVersion}
AppVerName=Vega Launcher {#MyAppVersion}
AppPublisher=Arcturus
AppPublisherURL=https://github.com/Arcturus003/Vega-Launcher
AppSupportURL=https://github.com/Arcturus003/Vega-Launcher/issues
AppUpdatesURL=https://github.com/Arcturus003/Vega-Launcher/releases
VersionInfoVersion={#MyAppVersion}
VersionInfoProductName=Vega Launcher
DefaultDirName={autopf}\Arcturus\Vega Launcher
DefaultGroupName={#IconName}
UninstallDisplayIcon={app}\main.exe
SetupIconFile=vega_icon.ico
; Explorer eski simgeyi onbellekte tutmasin
ChangesAssociations=yes
WizardStyle=modern dark
WizardBackColor=#08090f
WizardSizePercent=150,130
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
ShowLanguageDialog=no
#ifdef Preview
Compression=none
#else
Compression=lzma2
SolidCompression=yes
#endif
OutputDir=build_out
OutputBaseFilename=VegaLauncher_Setup_v{#MyAppVersion}
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll,*.pyd,*.chm
RestartApplications=no
#ifdef Preview
; Yalnizca onizleme: UAC istemeden kullanici klasorune kurar
PrivilegesRequired=lowest
#endif

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
; Her surumde guncelle: guncelleme ekranindaki "Bu surumde" notlari (%n = yeni satir)
turkish.WhatsNew=· Yeni görünüm: gece mavisi tema, taş kapı logosu, yeni manzaralar%n· Büyük Forge ve NeoForge paketleri daha hızlı açılıyor%n· Yedekler, silme ve mod güncellemeleri yarıda kalmaya karşı daha güvenli
english.WhatsNew=· New look: night blue theme, stone gate logo, new scenery%n· Large Forge and NeoForge packs start faster%n· Backups, deleting and mod updates are safer when interrupted

turkish.WindowTitle=Vega Launcher Kurulumu
english.WindowTitle=Vega Launcher Setup
turkish.RailTagline=Profillerin ve dünyaların asla silinmez.
english.RailTagline=Your profiles and worlds are never deleted.
turkish.StepWelcome=Hoş geldin
english.StepWelcome=Welcome
turkish.StepInstall=Kurulum
english.StepInstall=Install
turkish.StepDone=Hazır
english.StepDone=Ready

turkish.FirstBadge=İlk kurulum
english.FirstBadge=First install
turkish.FirstTitle=Modlu Minecraft, tek tıkla
english.FirstTitle=Modded Minecraft in one click
turkish.FirstBody=Profiller, modpack'ler, shader'lar ve arkadaşlarınla oynayacağın sunucular tek yerde. Java'yı ve motorları Vega kurar.
english.FirstBody=Profiles, modpacks, shaders and the servers you play on with friends, in one place. Vega installs Java and the loaders for you.
turkish.Location=Konum
english.Location=Location
turkish.Change=Değiştir
english.Change=Change
turkish.BrowsePrompt=Vega Launcher'ın kurulacağı klasörü seç
english.BrowsePrompt=Choose where to install Vega Launcher
turkish.DesktopShortcut=Masaüstü kısayolu
english.DesktopShortcut=Desktop shortcut
turkish.StartMenu=Başlat menüsü
english.StartMenu=Start menu
turkish.SpaceInfo=%1 gerekli · %2 boş
english.SpaceInfo=%1 needed · %2 free
turkish.InstallBtn=Kur
english.InstallBtn=Install

turkish.UpgradeBadge=Güncelleme
english.UpgradeBadge=Update
turkish.UpgradeKeep=%1 profil, %2 sunucu ve %3 dünya olduğu gibi kalır.
english.UpgradeKeep=%1 profiles, %2 servers and %3 worlds stay as they are.
turkish.UpgradeKeepAll=Profillerin, sunucuların ve dünyaların olduğu gibi kalır.
english.UpgradeKeepAll=Your profiles, servers and worlds stay as they are.
turkish.WhatsNewTitle=Bu sürümde
english.WhatsNewTitle=In this version
turkish.UpdateBtn=Güncelle
english.UpdateBtn=Update
turkish.AllNotes=Tüm notlar
english.AllNotes=All notes

turkish.RunningTitle=Vega Launcher açık
english.RunningTitle=Vega Launcher is open
turkish.RunningBody=Kuruluma devam etmek için uygulamanın kapanması gerekiyor.
english.RunningBody=Vega Launcher needs to close before setup can continue.
turkish.RunningCardTitle=Sunucun ve oyunun güvende
english.RunningCardTitle=Your server and game are safe
turkish.RunningCard=Çalışan bir sunucu ya da oyun varsa Vega Launcher kapanmadan önce sorar. Sunucu güvenle durdurulur ve dünya kaydedilir.
english.RunningCard=If a server or the game is running, Vega Launcher asks first. The server is stopped safely and the world is saved.
turkish.CloseBtn=Kaydet, kapat ve devam et
english.CloseBtn=Save, close and continue
turkish.CancelBtn=Vazgeç
english.CancelBtn=Cancel
turkish.Closing=Vega Launcher kapatılıyor…
english.Closing=Closing Vega Launcher…
turkish.CloseFailed=Vega Launcher hâlâ açık. Penceresindeki soruyu yanıtla ya da uygulamayı kapatıp tekrar dene.
english.CloseFailed=Vega Launcher is still open. Answer the question in its window, or close it and try again.

turkish.Installing=Kuruluyor
english.Installing=Installing
turkish.StepPrep=Hazırlanıyor
english.StepPrep=Preparing
turkish.StepPrepDone=Hazırlandı
english.StepPrepDone=Ready to copy
turkish.StepClean=Eski sürüm dosyaları temizleniyor
english.StepClean=Cleaning up the old version
turkish.StepCleanDone=Eski sürüm dosyaları temizlendi
english.StepCleanDone=Old version cleaned up
turkish.StepCopy=Dosyalar kopyalanıyor
english.StepCopy=Copying files
turkish.StepCopyDone=Dosyalar kopyalandı
english.StepCopyDone=Files copied
turkish.StepLinks=Kısayollar
english.StepLinks=Shortcuts
turkish.StepLinksDone=Kısayollar oluşturuldu
english.StepLinksDone=Shortcuts created
turkish.Tip1=İpucu: Sunucum sekmesinden bir profili tek tıkla sunucuya çevirip arkadaşlarınla oynayabilirsin.
english.Tip1=Tip: turn any profile into a server from the My Server tab and play with friends.
turkish.Tip2=İpucu: Modrinth'ten modpack kurarken doğru Java sürümünü Vega kendisi indirir.
english.Tip2=Tip: when you install a modpack from Modrinth, Vega downloads the right Java for it.
turkish.Tip3=İpucu: Sunucu yedeklerini Yedekler sekmesinden tek tıkla geri yükleyebilirsin.
english.Tip3=Tip: restore a server backup in one click from the Backups tab.

turkish.DoneTitle=Hazırsın
english.DoneTitle=You're all set
turkish.DoneBody=Vega Launcher %1 kuruldu. İlk açılışta Microsoft hesabınla giriş yapabilir ya da çevrimdışı oynayabilirsin.
english.DoneBody=Vega Launcher %1 is installed. On first launch, sign in with your Microsoft account or play offline.
turkish.DoneBodyUpdate=Vega Launcher %1 sürümüne güncellendi. Profillerin, sunucuların ve dünyaların yerinde.
english.DoneBodyUpdate=Vega Launcher is updated to %1. Your profiles, servers and worlds are where you left them.
turkish.DoneBodyRepair=Vega Launcher %1 onarıldı. Profillerin, sunucuların ve dünyaların yerinde.
english.DoneBodyRepair=Vega Launcher %1 is repaired. Your profiles, servers and worlds are where you left them.
turkish.LaunchOnClose=Kapatınca Vega Launcher'ı aç
english.LaunchOnClose=Open Vega Launcher when I close this
turkish.PlayBtn=Oyna
english.PlayBtn=Play
turkish.CloseWizardBtn=Kapat
english.CloseWizardBtn=Close

turkish.RepairTitle=%1 zaten kurulu
english.RepairTitle=%1 is already installed
turkish.RepairAsk=Ne yapmak istersin?
english.RepairAsk=What do you want to do?
turkish.RepairOpt=Onar
english.RepairOpt=Repair
turkish.RepairDesc=Uygulama dosyalarını yeniden yazar. Verilerine dokunmaz.
english.RepairDesc=Rewrites the app files. Your data isn't touched.
turkish.RemoveOpt=Kaldır
english.RemoveOpt=Uninstall
turkish.RemoveDesc=Neyin silineceğini bir sonraki adımda seçersin.
english.RemoveDesc=You choose what gets deleted in the next step.

turkish.UnTitle=Vega Launcher'ı kaldır
english.UnTitle=Uninstall Vega Launcher
turkish.UnBody=Uygulama dosyaları her zaman silinir. Gerisini sen seç:
english.UnBody=App files are always removed. Choose the rest:
turkish.UnSettings=Ayarlar ve önbellek
english.UnSettings=Settings and cache
turkish.UnProfiles=Profiller, modlar ve dünyalar
english.UnProfiles=Profiles, mods and worlds
turkish.UnServers=Sunucular ve yedekleri
english.UnServers=Servers and their backups
turkish.UnWarn=İşaretlediklerin geri alınamaz.
english.UnWarn=What you tick can't be undone.
turkish.UnFolder=Silinecek klasör: %1
english.UnFolder=Folder that is deleted from: %1
turkish.UnRemove=Kaldır
english.UnRemove=Uninstall
turkish.UnRunning=Vega Launcher açık. Kapatıp Yeniden Dene'ye bas.
english.UnRunning=Vega Launcher is open. Close it, then choose Retry.

[Files]
Source: "vega_icon.ico"; Flags: dontcopy
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; Eski surumun kitapliklari yeni surumunkilerle karismasin
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\assets"
Type: files; Name: "{app}\enderman_icon.ico"

[Icons]
Name: "{autodesktop}\{#IconName}"; Filename: "{app}\main.exe"; WorkingDir: "{app}"; Check: WantDesktopIcon
Name: "{group}\{#IconName}"; Filename: "{app}\main.exe"; WorkingDir: "{app}"; Check: WantStartMenuIcon

[Run]
; Normal kurulumda: son ekrandaki "Kapatinca Vega Launcher'i ac" secenegi
Filename: "{app}\main.exe"; WorkingDir: "{app}"; Description: "{cm:LaunchOnClose}"; Flags: nowait postinstall skipifsilent runasoriginaluser
; Otomatik (sessiz) guncellemeden sonra uygulamayi yeniden ac
Filename: "{app}\main.exe"; WorkingDir: "{app}"; Flags: nowait skipifnotsilent runasoriginaluser

[Code]
const
  // TColor = $BBGGRR (DESIGN.md tokenlari)
  C_BG = $0F0908;      C_RAIL = $150C0B;    C_CARD = $221311;    C_LINE = $30201E;
  C_ACCENT = $C46F2F;  C_PILL = $381F11;    C_PILL_T = $F8D6B5;  C_ACCENT_L = $EB9D5C;
  C_TEXT = $F9F5F1;    C_SUB = $B8A394;     C_MUTED = $8B7464;   C_SOFT = $E1D5CB;
  C_CYAN = $D4B606;    C_CYAN_BG = $302A06; C_CYAN_T = $F9E867;
  C_GREEN = $81B910;   C_GREEN_BG = $222A06;
  C_AMBER = $0B9EF5;   C_AMBER_LINE = $0A2A3B;
  C_RED = $1C1CB9;     C_RED_T = $7171F8;   C_GHOST_LINE = $422D2A;
  // Global: 3.0.3 ve oncesi
  APP_MUTEX = 'Local\VegaLauncher_SingleInstance_Mutex,Global\VegaLauncher_SingleInstance_Mutex';
  UNINSTALL_KEY = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#MyAppId}_is1';
  RELEASES_URL = 'https://github.com/Arcturus003/Vega-Launcher/releases';
  WM_CLOSE = $0010;
  GB = 1073741824;
  MB = 1048576;

var
  PrevVersion: String;
  Installed, SameVersion, QuitQuietly: Boolean;
  RailSteps: array[0..2] of TNewStaticText;
  LangTR, LangEN: TBitmapImage;
  LangHost: TPanel;
  RepairPage, WelcomePage, UpgradePage, RunningPage: TWizardPage;
  DirLabel, SpaceLabel, RunStatus: TNewStaticText;
  DirMaxWidth: Integer;
  DesktopCheck, StartCheck: TNewCheckBox;
  CloseBtnImg: TBitmapImage;
  CloseTimer, TipTimer: LongWord;
  CloseTicks, TipIndex: Integer;
  ProgTrack, ProgFill: TPanel;
  PctLabel, FileLabel, TipLabel: TNewStaticText;
  StepMarks, StepTexts: array[0..2] of TNewStaticText;
  FinishBuilt: Boolean;
  CancelLeft: Integer;
  UnSettings, UnProfiles, UnServers: Boolean;
  UnForm: TSetupForm;
  UnConfirmed: Boolean;

function SetTimer(hWnd, nIDEvent, uElapse, lpTimerFunc: LongWord): LongWord;
  external 'SetTimer@user32.dll stdcall';
function KillTimer(hWnd, uIDEvent: LongWord): Boolean;
  external 'KillTimer@user32.dll stdcall';

{ ---------- ortak yardimcilar (kurulum ve kaldirma) ---------- }

function DataRoot: String;
begin
  Result := ExpandConstant('{#DataRoot}');
end;

function IsDir(const R: TFindRec): Boolean;
begin
  Result := (R.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0) and (R.Name <> '.') and (R.Name <> '..');
end;

function DirSize(const Path: String): Int64;
var
  R: TFindRec;
begin
  Result := 0;
  if FindFirst(AddBackslash(Path) + '*', R) then
  try
    repeat
      if IsDir(R) then
      begin
        // baglantilari (junction) izleme: hedefleri baska yerde olabilir
        if R.Attributes and $400 = 0 then
          Result := Result + DirSize(AddBackslash(Path) + R.Name);
      end
      else if R.Attributes and FILE_ATTRIBUTE_DIRECTORY = 0 then
        Result := Result + Int64(R.SizeHigh) * 4294967296 + R.SizeLow;
    until not FindNext(R);
  finally
    FindClose(R);
  end;
end;

function FmtSize(B: Int64): String;
var
  T: Int64;
  Sep: String;
begin
  if ActiveLanguage = 'turkish' then Sep := ',' else Sep := '.';
  if B >= GB then
  begin
    T := (B * 10) div GB;
    Result := IntToStr(T div 10) + Sep + IntToStr(T mod 10) + ' GB';
  end
  else if B >= MB then
    Result := IntToStr(B div MB) + ' MB'
  else
    Result := IntToStr((B + 1023) div 1024) + ' KB';
end;

function Txt(Parent: TWinControl; L, T, W: Integer; const S: String; Size: Integer; Color: TColor; Bold: Boolean): TNewStaticText;
begin
  Result := TNewStaticText.Create(Parent);
  Result.Parent := Parent;
  Result.Left := L;
  Result.Top := T;
  Result.Font.Name := 'Segoe UI';
  Result.Font.Size := Size;
  Result.Font.Color := Color;
  if Bold then Result.Font.Name := 'Segoe UI Semibold';
  Result.WordWrap := W > 0;
  if W > 0 then Result.Width := W;
  Result.Caption := S;
end;

function Box(Parent: TWinControl; L, T, W, H: Integer; Color: TColor): TPanel;
begin
  Result := TPanel.Create(Parent);
  Result.Parent := Parent;
  Result.BevelOuter := bvNone;
  Result.ParentBackground := False;
  // koyu tema panel rengini ezmesin
  Result.StyleElements := [seFont, seBorder];
  Result.Color := Color;
  Result.Caption := '';
  Result.Left := L;
  Result.Top := T;
  Result.Width := W;
  Result.Height := H;
end;

{ Kenarlikli kart: dis panel cizgi rengi, ic panel dolgu. Ic paneli dondurur. }
function Card(Parent: TWinControl; L, T, W, H: Integer; Line, Fill: TColor): TPanel;
var
  Outer: TPanel;
begin
  Outer := Box(Parent, L, T, W, H, Line);
  Result := Box(Outer, 1, 1, W - 2, H - 2, Fill);
end;

{ Yuvarlak koseli dugme ya da etiket: tek bir resim olarak cizilir. }
function Chip(Parent: TWinControl; L, T: Integer; const Cap: String; Fill, Line, Fore, Back: TColor;
  Px, PadX, H, Radius: Integer; Bold: Boolean; Click: TNotifyEvent): TBitmapImage;
var
  W: Integer;
  Cv: TCanvas;
begin
  Result := TBitmapImage.Create(Parent);
  Result.Parent := Parent;
  Result.Bitmap.Width := 8;
  Result.Bitmap.Height := 8;
  Cv := Result.Bitmap.Canvas;
  if Bold then Cv.Font.Name := 'Segoe UI Semibold' else Cv.Font.Name := 'Segoe UI';
  Cv.Font.Height := -Px;
  if PadX < 0 then W := -PadX else W := Cv.TextWidth(Cap) + 2 * PadX;
  Result.Bitmap.Width := W;
  Result.Bitmap.Height := H;
  Cv := Result.Bitmap.Canvas;
  if Bold then Cv.Font.Name := 'Segoe UI Semibold' else Cv.Font.Name := 'Segoe UI';
  Cv.Font.Height := -Px;
  Cv.Brush.Style := bsSolid;
  Cv.Brush.Color := Back;
  Cv.Pen.Color := Back;
  Cv.Rectangle(0, 0, W, H);
  Cv.Brush.Color := Fill;
  Cv.Pen.Color := Line;
  Cv.RoundRect(0, 0, W, H, Radius, Radius);
  Cv.Brush.Style := bsClear;
  Cv.Font.Color := Fore;
  Cv.TextOut((W - Cv.TextWidth(Cap)) div 2, (H - Cv.TextHeight(Cap)) div 2, Cap);
  Result.Left := L;
  Result.Top := T;
  Result.Width := W;
  Result.Height := H;
  Result.OnClick := Click;
  if Click <> nil then Result.Cursor := crHand;
end;

function PrimaryBtn(Parent: TWinControl; L, T: Integer; const Cap: String; Fill: TColor; Click: TNotifyEvent): TBitmapImage;
begin
  Result := Chip(Parent, L, T, Cap, Fill, Fill, $FFFFFF, C_BG, ScaleY(15), ScaleX(28), ScaleY(42), ScaleX(16), True, Click);
end;

function GhostBtn(Parent: TWinControl; L, T: Integer; const Cap: String; Back: TColor; Click: TNotifyEvent): TBitmapImage;
begin
  Result := Chip(Parent, L, T, Cap, Back, C_GHOST_LINE, C_SUB, Back, ScaleY(14), ScaleX(20), ScaleY(38), ScaleX(16), False, Click);
end;

function Badge(Parent: TWinControl; L, T: Integer; const Cap: String; Fill, Fore: TColor): TBitmapImage;
begin
  Result := Chip(Parent, L, T, Cap, Fill, Fill, Fore, C_BG, ScaleY(12), ScaleX(11), ScaleY(22), ScaleY(22), False, nil);
end;

function Below(C: TControl; Gap: Integer): Integer;
begin
  Result := C.Top + C.Height + Gap;
end;

{ ---------- kurulum durumu ---------- }

function AppIsRunning: Boolean;
begin
  Result := CheckForMutexes(APP_MUTEX);
end;

function WantDesktopIcon: Boolean;
begin
  if not WizardSilent and (DesktopCheck <> nil) and not Installed then
    Result := DesktopCheck.Checked
  else if Installed then
    Result := FileExists(ExpandConstant('{autodesktop}\{#IconName}.lnk'))
  else
    Result := True;
end;

function WantStartMenuIcon: Boolean;
begin
  if not WizardSilent and (StartCheck <> nil) and not Installed then
    Result := StartCheck.Checked
  else if Installed then
    Result := FileExists(ExpandConstant('{group}\{#IconName}.lnk'))
  else
    Result := True;
end;

function InitializeSetup: Boolean;
var
  I: Integer;
begin
  Installed := RegQueryStringValue(HKA, UNINSTALL_KEY, 'DisplayVersion', PrevVersion);
  SameVersion := Installed and (PrevVersion = '{#MyAppVersion}');
  // Otomatik guncelleme uygulamayi kapatip bizi hemen baslatir; cikmasini bekle.
  // Hala aciksa Restart Manager (CloseApplications) dosyalari kullanan sureci kapatir.
  if WizardSilent then
  begin
    I := 0;
    while AppIsRunning and (I < 50) do
    begin
      Sleep(200);
      I := I + 1;
    end;
  end;
  Result := True;
end;

procedure ClickNext;
begin
  WizardForm.NextButton.OnClick(WizardForm.NextButton);
end;

procedure QuitWizard;
begin
  QuitQuietly := True;
  WizardForm.Close;
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  if QuitQuietly then
  begin
    Cancel := True;
    Confirm := False;
  end;
end;

{ ---------- dil secici ---------- }

procedure Relaunch(const Lang: String);
var
  Rc: Integer;
begin
  Log('Dil degisiyor: ' + Lang);
  // Kurulum kendi dosyasini dogrudan calistiramiyor (Erisim engellendi); kabuk uzerinden baslat
  if Exec(ExpandConstant('{cmd}'), '/c start "" "' + ExpandConstant('{srcexe}') + '" /LANG=' + Lang, '', SW_HIDE, ewNoWait, Rc) then
    QuitWizard
  else
    Log('Yeniden baslatilamadi: ' + SysErrorMessage(Rc));
end;

procedure LangTRClick(Sender: TObject);
begin
  if ActiveLanguage <> 'turkish' then Relaunch('turkish');
end;

procedure LangENClick(Sender: TObject);
begin
  if ActiveLanguage <> 'english' then Relaunch('english');
end;

{ ---------- sol serit ---------- }

procedure SetRailStep(N: Integer);
var
  I: Integer;
  Mark: String;
begin
  for I := 0 to 2 do
  begin
    if I < N then
    begin
      Mark := '✓  ';
      RailSteps[I].Font.Color := C_GREEN;
    end
    else if I = N then
    begin
      Mark := '●  ';
      RailSteps[I].Font.Color := C_TEXT;
    end
    else
    begin
      Mark := '○  ';
      RailSteps[I].Font.Color := C_MUTED;
    end;
    case I of
      0: RailSteps[I].Caption := Mark + CustomMessage('StepWelcome');
      1: RailSteps[I].Caption := Mark + CustomMessage('StepInstall');
      2: RailSteps[I].Caption := Mark + CustomMessage('StepDone');
    end;
  end;
end;

procedure BuildRail;
var
  Rail, Tile: TPanel;
  Logo: TBitmapImage;
  Sizes: TArrayOfInteger;
  Name, Ver, Foot: TNewStaticText;
  I, Y, Pad: Integer;
begin
  Pad := ScaleX(18);
  Rail := Box(WizardForm, 0, 0, ScaleX(200), WizardForm.ClientHeight, C_RAIL);
  Box(WizardForm, ScaleX(200), 0, 1, WizardForm.ClientHeight, C_LINE);
  Tile := Box(Rail, Pad, ScaleY(22), ScaleX(56), ScaleY(56), C_PILL);
  Logo := TBitmapImage.Create(Tile);
  Logo.Parent := Tile;
  Logo.Left := ScaleX(8);
  Logo.Top := ScaleY(8);
  Logo.Width := ScaleX(40);
  Logo.Height := ScaleY(40);
  Logo.Stretch := True;
  ExtractTemporaryFile('vega_icon.ico');
  SetArrayLength(Sizes, 4);
  Sizes[0] := 32; Sizes[1] := 48; Sizes[2] := 64; Sizes[3] := 128;
  InitializeBitmapImageFromIcon(Logo, ExpandConstant('{tmp}\vega_icon.ico'), C_PILL, Sizes);
  Name := Txt(Rail, Pad, ScaleY(90), 0, 'Vega Launcher', 13, C_TEXT, True);
  Ver := Txt(Rail, Pad, Below(Name, 0), 0, 'v{#MyAppVersion} · Arcturus', 9, C_MUTED, False);
  Y := Below(Ver, ScaleY(22));
  for I := 0 to 2 do
  begin
    RailSteps[I] := Txt(Rail, Pad, Y, 0, '', 10, C_MUTED, False);
    Y := Y + ScaleY(28);
  end;
  Foot := Txt(Rail, Pad, 0, ScaleX(200) - 2 * Pad, CustomMessage('RailTagline'), 8, C_MUTED, False);
  Foot.Top := Rail.Height - Foot.Height - ScaleY(18);
  SetRailStep(0);
end;

procedure BuildLangPills;
var
  Host: TPanel;
begin
  // Ayri bir pencere: sayfalarin ustunde kalsin ve tiklamayi alsin
  Host := Box(WizardForm.InnerPage, 0, ScaleY(14), ScaleX(100), ScaleY(22), C_BG);
  if ActiveLanguage = 'turkish' then
  begin
    LangTR := Chip(WizardForm, 0, ScaleY(14), 'TR', C_PILL, C_PILL, C_PILL_T, C_BG, ScaleY(12), ScaleX(11), ScaleY(22), ScaleY(22), True, @LangTRClick);
    LangEN := Chip(WizardForm, 0, ScaleY(14), 'EN', C_BG, C_BG, C_MUTED, C_BG, ScaleY(12), ScaleX(9), ScaleY(22), ScaleY(22), False, @LangENClick);
  end
  else
  begin
    LangTR := Chip(WizardForm, 0, ScaleY(14), 'TR', C_BG, C_BG, C_MUTED, C_BG, ScaleY(12), ScaleX(9), ScaleY(22), ScaleY(22), False, @LangTRClick);
    LangEN := Chip(WizardForm, 0, ScaleY(14), 'EN', C_PILL, C_PILL, C_PILL_T, C_BG, ScaleY(12), ScaleX(11), ScaleY(22), ScaleY(22), True, @LangENClick);
  end;
  LangTR.Parent := Host;
  LangEN.Parent := Host;
  LangTR.Top := 0;
  LangEN.Top := 0;
  LangTR.Left := 0;
  LangEN.Left := LangTR.Width + ScaleX(4);
  Host.Width := LangEN.Left + LangEN.Width;
  Host.Left := WizardForm.InnerPage.Width - ScaleX(22) - Host.Width;
  Host.BringToFront;
  LangHost := Host;
end;

{ ---------- ilk kurulum ---------- }

procedure UpdateSpace;
var
  Free, Total: Int64;
  Need, S: String;
  I: Integer;
begin
  // Gereken alan Inno'nun kendi hesabindan: "... 312,5 MB ..." metninden sayiyi al
  S := WizardForm.DiskSpaceLabel.Caption;
  Need := '';
  for I := 1 to Length(S) do
    if (S[I] >= '0') and (S[I] <= '9') then
      Need := Need + S[I]
    else if ((S[I] = ',') or (S[I] = '.')) and (Need <> '') then
    begin
      // Windows'un degil, kurulum dilinin ondalik isareti
      if ActiveLanguage = 'turkish' then Need := Need + ',' else Need := Need + '.';
    end
    else if (Need <> '') then
      Break;
  if Pos(' GB', S) > 0 then Need := Need + ' GB' else Need := Need + ' MB';
  if GetSpaceOnDisk64(ExtractFileDrive(WizardForm.DirEdit.Text) + '\', Free, Total) then
    SpaceLabel.Caption := FmtMessage(CustomMessage('SpaceInfo'), [Need, FmtSize(Free)])
  else
    SpaceLabel.Caption := '';
end;

{ uzun yol, sagdaki Degistir dugmesinin altina girmesin }
procedure ShowDir;
begin
  DirLabel.Caption := MinimizePathName(WizardForm.DirEdit.Text, DirLabel.Font, DirMaxWidth);
end;

procedure ChangeDirClick(Sender: TObject);
var
  Dir: String;
begin
  Dir := WizardForm.DirEdit.Text;
  if BrowseForFolder(CustomMessage('BrowsePrompt'), Dir, True) then
  begin
    if CompareText(ExtractFileName(RemoveBackslash(Dir)), 'Vega Launcher') <> 0 then
      Dir := AddBackslash(Dir) + 'Vega Launcher';
    WizardForm.DirEdit.Text := Dir;
    ShowDir;
    UpdateSpace;
  end;
end;

procedure NextClick(Sender: TObject);
begin
  ClickNext;
end;

procedure BuildWelcome;
var
  S: TNewNotebookPage;
  W, Y: Integer;
  T: TNewStaticText;
  Loc: TPanel;
  Btn: TBitmapImage;
begin
  S := WelcomePage.Surface;
  W := S.Width;
  Badge(S, 0, 0, CustomMessage('FirstBadge'), C_PILL, C_PILL_T);
  T := Txt(S, 0, ScaleY(34), W, CustomMessage('FirstTitle'), 19, C_TEXT, True);
  T := Txt(S, 0, Below(T, ScaleY(6)), W, CustomMessage('FirstBody'), 10, C_SUB, False);
  Y := Below(T, ScaleY(20));
  Loc := Card(S, 0, Y, W, ScaleY(58), C_LINE, C_CARD);
  Txt(Loc, ScaleX(14), ScaleY(9), 0, CustomMessage('Location'), 8, C_MUTED, False);
  DirLabel := Txt(Loc, ScaleX(14), ScaleY(28), Loc.Width - ScaleX(130), WizardForm.DirEdit.Text, 9, C_TEXT, False);
  DirLabel.WordWrap := False;
  DirLabel.Font.Name := 'Consolas';
  Btn := GhostBtn(Loc, 0, 0, CustomMessage('Change'), C_CARD, @ChangeDirClick);
  Btn.Left := Loc.Width - Btn.Width - ScaleX(12);
  Btn.Top := (Loc.Height - Btn.Height) div 2;
  DirMaxWidth := Btn.Left - DirLabel.Left - ScaleX(10);
  ShowDir;
  Y := Below(Loc.Parent, ScaleY(14));
  DesktopCheck := TNewCheckBox.Create(S);
  DesktopCheck.Parent := S;
  DesktopCheck.Left := 0;
  DesktopCheck.Top := Y;
  DesktopCheck.Width := ScaleX(150);
  DesktopCheck.Caption := CustomMessage('DesktopShortcut');
  DesktopCheck.Checked := True;
  StartCheck := TNewCheckBox.Create(S);
  StartCheck.Parent := S;
  StartCheck.Left := ScaleX(160);
  StartCheck.Top := Y;
  StartCheck.Width := ScaleX(140);
  StartCheck.Caption := CustomMessage('StartMenu');
  StartCheck.Checked := True;
  SpaceLabel := Txt(S, ScaleX(310), Y + ScaleY(1), 0, '', 9, C_MUTED, False);
  Btn := PrimaryBtn(S, 0, 0, CustomMessage('InstallBtn'), C_ACCENT, @NextClick);
  Btn.Top := S.Height - Btn.Height - ScaleY(4);
  T := Txt(S, Btn.Width + ScaleX(14), 0, 0, '© 2026 Arcturus', 9, C_MUTED, False);
  T.Top := Btn.Top + (Btn.Height - T.Height) div 2;
end;

{ ---------- guncelleme ---------- }

function CountDirs(const Path, NeedFile: String): Integer;
var
  R: TFindRec;
begin
  Result := 0;
  if FindFirst(AddBackslash(Path) + '*', R) then
  try
    repeat
      if IsDir(R) then
        if (NeedFile = '') or FileExists(AddBackslash(Path) + R.Name + '\' + NeedFile) then
          Result := Result + 1;
    until not FindNext(R);
  finally
    FindClose(R);
  end;
end;

function CountWorlds: Integer;
var
  R: TFindRec;
  Dir: String;
begin
  Result := 0;
  Dir := DataRoot + '\profiles';
  if FindFirst(Dir + '\*', R) then
  try
    repeat
      if IsDir(R) then Result := Result + CountDirs(Dir + '\' + R.Name + '\saves', 'level.dat');
    until not FindNext(R);
  finally
    FindClose(R);
  end;
  Dir := DataRoot + '\servers';
  if FindFirst(Dir + '\*', R) then
  try
    repeat
      if IsDir(R) then Result := Result + CountDirs(Dir + '\' + R.Name, 'level.dat');
    until not FindNext(R);
  finally
    FindClose(R);
  end;
end;

procedure NotesClick(Sender: TObject);
var
  Rc: Integer;
begin
  ShellExecAsOriginalUser('open', RELEASES_URL, '', '', SW_SHOWNORMAL, ewNoWait, Rc);
end;

procedure BuildUpgrade;
var
  S: TNewNotebookPage;
  W, Y, P, Sv, Wd: Integer;
  T, A, B: TNewStaticText;
  Notes: TPanel;
  Btn: TBitmapImage;
  Keep: String;
begin
  S := UpgradePage.Surface;
  W := S.Width;
  Badge(S, 0, 0, CustomMessage('UpgradeBadge'), C_CYAN_BG, C_CYAN_T);
  T := Txt(S, 0, ScaleY(32), 0, PrevVersion, 20, C_TEXT, True);
  A := Txt(S, T.Left + T.Width + ScaleX(10), T.Top, 0, '→', 20, C_MUTED, False);
  B := Txt(S, A.Left + A.Width + ScaleX(10), T.Top, 0, '{#MyAppVersion}', 20, C_PILL_T, True);
  P := CountDirs(DataRoot + '\profiles', '');
  Sv := CountDirs(DataRoot + '\servers', '');
  Wd := CountWorlds;
  if P + Sv + Wd > 0 then
    Keep := FmtMessage(CustomMessage('UpgradeKeep'), [IntToStr(P), IntToStr(Sv), IntToStr(Wd)])
  else
    Keep := CustomMessage('UpgradeKeepAll');
  A := Txt(S, 0, Below(B, ScaleY(6)), 0, '✓', 10, C_CYAN, True);
  T := Txt(S, ScaleX(20), A.Top, W - ScaleX(20), Keep, 10, C_SUB, False);
  Y := Below(T, ScaleY(16));
  Notes := Card(S, 0, Y, W, ScaleY(40), C_LINE, C_CARD);
  T := Txt(Notes, ScaleX(14), ScaleY(10), 0, CustomMessage('WhatsNewTitle'), 10, C_TEXT, True);
  T := Txt(Notes, ScaleX(14), Below(T, ScaleY(4)), Notes.Width - ScaleX(28), CustomMessage('WhatsNew'), 9, C_SUB, False);
  Notes.Parent.Height := Below(T, ScaleY(12)) + 2;
  Notes.Height := Notes.Parent.Height - 2;
  Btn := PrimaryBtn(S, 0, 0, CustomMessage('UpdateBtn'), C_ACCENT, @NextClick);
  Btn.Top := S.Height - Btn.Height - ScaleY(4);
  GhostBtn(S, Btn.Width + ScaleX(10), Btn.Top + (Btn.Height - ScaleY(38)) div 2, CustomMessage('AllNotes'), C_BG, @NotesClick);
end;

{ ---------- uygulama acik ---------- }

procedure StopCloseTimer;
begin
  if CloseTimer <> 0 then KillTimer(0, CloseTimer);
  CloseTimer := 0;
end;

procedure CloseTick(Wnd, Msg, Id, Time: LongWord);
begin
  CloseTicks := CloseTicks + 1;
  if not AppIsRunning then
  begin
    StopCloseTimer;
    RunStatus.Caption := '';
    ClickNext;
  end
  else if CloseTicks >= 320 then  // 160 sn: calisan sunucunun dunyasi kaydediliyor olabilir
  begin
    StopCloseTimer;
    RunStatus.Font.Color := C_RED_T;
    RunStatus.Caption := CustomMessage('CloseFailed');
    CloseBtnImg.Visible := True;
  end;
end;

procedure CloseAppClick(Sender: TObject);
var
  Wnd: HWND;
begin
  if not AppIsRunning then
  begin
    ClickNext;
    Exit;
  end;
  Wnd := FindWindowByWindowName('{#AppWindowTitle}');
  if Wnd = 0 then
  begin
    // Pencere bulunamadi: Restart Manager bir sonraki adimda kapatir
    ClickNext;
    Exit;
  end;
  PostMessage(Wnd, WM_CLOSE, 0, 0);
  CloseBtnImg.Visible := False;
  RunStatus.Font.Color := C_SUB;
  RunStatus.Caption := CustomMessage('Closing');
  CloseTicks := 0;
  StopCloseTimer;
  CloseTimer := SetTimer(0, 0, 500, CreateCallback(@CloseTick));
end;

procedure CancelClick(Sender: TObject);
begin
  WizardForm.Close;
end;

procedure BuildRunning;
var
  S: TNewNotebookPage;
  W: Integer;
  T, I: TNewStaticText;
  C: TPanel;
begin
  S := RunningPage.Surface;
  W := S.Width;
  I := Txt(S, 0, ScaleY(2), 0, '⚠', 17, C_AMBER, False);
  T := Txt(S, I.Width + ScaleX(10), 0, 0, CustomMessage('RunningTitle'), 17, C_TEXT, True);
  T := Txt(S, 0, Below(T, ScaleY(6)), W, CustomMessage('RunningBody'), 10, C_SUB, False);
  C := Card(S, 0, Below(T, ScaleY(18)), W, ScaleY(40), C_AMBER_LINE, C_CARD);
  T := Txt(C, ScaleX(14), ScaleY(10), 0, CustomMessage('RunningCardTitle'), 10, C_TEXT, True);
  T := Txt(C, ScaleX(14), Below(T, ScaleY(4)), C.Width - ScaleX(28), CustomMessage('RunningCard'), 9, C_SUB, False);
  C.Parent.Height := Below(T, ScaleY(12)) + 2;
  C.Height := C.Parent.Height - 2;
  CloseBtnImg := PrimaryBtn(S, 0, 0, CustomMessage('CloseBtn'), C_ACCENT, @CloseAppClick);
  CloseBtnImg.Top := S.Height - CloseBtnImg.Height - ScaleY(4);
  GhostBtn(S, CloseBtnImg.Width + ScaleX(10), CloseBtnImg.Top + (CloseBtnImg.Height - ScaleY(38)) div 2, CustomMessage('CancelBtn'), C_BG, @CancelClick);
  RunStatus := Txt(S, 0, CloseBtnImg.Top - ScaleY(34), W, '', 9, C_SUB, False);
end;

{ ---------- onar / kaldir ---------- }

procedure RepairClick(Sender: TObject);
begin
  ClickNext;
end;

procedure RemoveClick(Sender: TObject);
var
  Cmd: String;
  Rc: Integer;
begin
  if RegQueryStringValue(HKA, UNINSTALL_KEY, 'UninstallString', Cmd) then
    if Exec(RemoveQuotes(Cmd), '', '', SW_SHOW, ewNoWait, Rc) then
      QuitWizard;
end;

procedure OptionCard(Parent: TWinControl; L, W, H: Integer; const Icon, Title, Desc: String; Line, IconColor: TColor; Click: TNotifyEvent);
var
  C: TPanel;
  A, B, D: TNewStaticText;
begin
  C := Card(Parent, L, ScaleY(78), W, H, Line, C_CARD);
  C.Parent.Cursor := crHand;
  C.Cursor := crHand;
  C.OnClick := Click;
  TPanel(C.Parent).OnClick := Click;
  A := Txt(C, ScaleX(16), ScaleY(14), 0, Icon, 16, IconColor, False);
  B := Txt(C, ScaleX(16), Below(A, ScaleY(6)), 0, Title, 11, C_TEXT, True);
  D := Txt(C, ScaleX(16), Below(B, ScaleY(2)), W - ScaleX(32), Desc, 9, C_SUB, False);
  A.OnClick := Click; B.OnClick := Click; D.OnClick := Click;
  A.Cursor := crHand; B.Cursor := crHand; D.Cursor := crHand;
end;

procedure BuildRepair;
var
  S: TNewNotebookPage;
  W, Half: Integer;
  T: TNewStaticText;
begin
  S := RepairPage.Surface;
  W := S.Width;
  T := Txt(S, 0, 0, W, FmtMessage(CustomMessage('RepairTitle'), ['{#MyAppVersion}']), 17, C_TEXT, True);
  Txt(S, 0, Below(T, ScaleY(4)), W, CustomMessage('RepairAsk'), 10, C_SUB, False);
  Half := (W - ScaleX(12)) div 2;
  OptionCard(S, 0, Half, ScaleY(130), '⚒', CustomMessage('RepairOpt'), CustomMessage('RepairDesc'), $95184C, C_ACCENT_L, @RepairClick);
  OptionCard(S, Half + ScaleX(12), Half, ScaleY(130), '✕', CustomMessage('RemoveOpt'), CustomMessage('RemoveDesc'), C_LINE, C_SUB, @RemoveClick);
end;

{ ---------- kuruluyor ---------- }

procedure SetInstallStep(N: Integer);
var
  I: Integer;
  Cur, Done: String;
begin
  for I := 0 to 2 do
  begin
    case I of
      0: if Installed then begin Cur := CustomMessage('StepClean'); Done := CustomMessage('StepCleanDone'); end
         else begin Cur := CustomMessage('StepPrep'); Done := CustomMessage('StepPrepDone'); end;
      1: begin Cur := CustomMessage('StepCopy'); Done := CustomMessage('StepCopyDone'); end;
      2: begin Cur := CustomMessage('StepLinks'); Done := CustomMessage('StepLinksDone'); end;
    end;
    if I < N then
    begin
      StepMarks[I].Caption := '✓';
      StepMarks[I].Font.Color := C_GREEN;
      StepTexts[I].Caption := Done;
      StepTexts[I].Font.Color := C_SOFT;
    end
    else if I = N then
    begin
      StepMarks[I].Caption := '●';
      StepMarks[I].Font.Color := C_ACCENT_L;
      StepTexts[I].Caption := Cur;
      StepTexts[I].Font.Color := C_TEXT;
    end
    else
    begin
      StepMarks[I].Caption := '○';
      StepMarks[I].Font.Color := C_MUTED;
      StepTexts[I].Caption := Cur;
      StepTexts[I].Font.Color := C_MUTED;
    end;
  end;
end;

procedure TipTick(Wnd, Msg, Id, Time: LongWord);
begin
  TipIndex := (TipIndex + 1) mod 3;
  case TipIndex of
    0: TipLabel.Caption := CustomMessage('Tip1');
    1: TipLabel.Caption := CustomMessage('Tip2');
    2: TipLabel.Caption := CustomMessage('Tip3');
  end;
end;

procedure BuildInstalling;
var
  S: TNewNotebookPage;
  W, Y, I: Integer;
  T: TNewStaticText;
  C: TPanel;
begin
  S := WizardForm.InstallingPage;
  W := S.Width;
  WizardForm.StatusLabel.Visible := False;
  WizardForm.FilenameLabel.Visible := False;
  WizardForm.ProgressGauge.Visible := False;
  T := Txt(S, 0, 0, 0, CustomMessage('Installing'), 17, C_TEXT, True);
  Y := Below(T, ScaleY(18));
  ProgTrack := Box(S, 0, Y, W, ScaleY(8), C_LINE);
  ProgFill := Box(ProgTrack, 0, 0, 0, ScaleY(8), C_ACCENT);
  FileLabel := Txt(S, 0, Below(ProgTrack, ScaleY(8)), 0, '', 9, C_SUB, False);
  FileLabel.Font.Name := 'Consolas';
  PctLabel := Txt(S, W - ScaleX(40), FileLabel.Top, 0, '0%', 9, C_SUB, False);
  PctLabel.Font.Name := 'Consolas';
  Y := Below(FileLabel, ScaleY(20));
  for I := 0 to 2 do
  begin
    StepMarks[I] := Txt(S, 0, Y, 0, '○', 10, C_MUTED, False);
    StepTexts[I] := Txt(S, ScaleX(24), Y, 0, '', 10, C_MUTED, False);
    Y := Y + ScaleY(28);
  end;
  C := Card(S, 0, Y + ScaleY(10), W, ScaleY(60), C_LINE, C_CARD);
  Txt(C, ScaleX(14), ScaleY(12), 0, '✦', 11, C_CYAN, False);
  TipLabel := Txt(C, ScaleX(38), ScaleY(12), C.Width - ScaleX(52), CustomMessage('Tip1'), 9, C_SUB, False);
  SetInstallStep(0);
end;

procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
var
  P: Integer;
begin
  if (MaxProgress <= 0) or (ProgFill = nil) then Exit;
  P := Integer((Int64(CurProgress) * 100) div MaxProgress);
  ProgFill.Width := ProgTrack.Width * P div 100;
  PctLabel.Caption := IntToStr(P) + '%';
  PctLabel.Left := ProgTrack.Width - PctLabel.Width;
  FileLabel.Caption := ExtractFileName(WizardForm.FilenameLabel.Caption);
  if P < 100 then SetInstallStep(1) else SetInstallStep(2);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and (StepMarks[0] <> nil) then
  begin
    SetInstallStep(3);
    FileLabel.Caption := '';
  end;
end;

{ ---------- bitti ---------- }

procedure PlayClick(Sender: TObject);
begin
  if WizardForm.RunList.Items.Count > 0 then WizardForm.RunList.Checked[0] := True;
  ClickNext;
end;

procedure BuildFinished;
var
  S: TNewNotebookPage;
  L, W, Y: Integer;
  Ring: TBitmapImage;
  T: TNewStaticText;
  Btn: TBitmapImage;
  Body: String;
begin
  S := WizardForm.FinishedPage;
  L := ScaleX(226);
  W := S.Width - L - ScaleX(26);
  WizardForm.WizardBitmapImage2.Visible := False;
  WizardForm.FinishedHeadingLabel.Visible := False;
  WizardForm.FinishedLabel.Visible := False;
  Ring := Chip(S, L, ScaleY(26), '✓', C_GREEN_BG, C_GREEN_BG, C_GREEN, C_BG, ScaleY(26), -ScaleY(54), ScaleY(54), ScaleY(54), True, nil);
  T := Txt(S, L, Below(Ring, ScaleY(16)), W, CustomMessage('DoneTitle'), 19, C_TEXT, True);
  if SameVersion then Body := CustomMessage('DoneBodyRepair')
  else if Installed then Body := CustomMessage('DoneBodyUpdate')
  else Body := CustomMessage('DoneBody');
  T := Txt(S, L, Below(T, ScaleY(6)), W, FmtMessage(Body, ['{#MyAppVersion}']), 10, C_SUB, False);
  Y := Below(T, ScaleY(18));
  WizardForm.RunList.Left := L - ScaleX(4);
  WizardForm.RunList.Top := Y;
  WizardForm.RunList.Width := W;
  WizardForm.RunList.Height := ScaleY(28);
  WizardForm.RunList.Color := C_BG;
  Btn := PrimaryBtn(S, L, 0, CustomMessage('PlayBtn'), C_ACCENT, @PlayClick);
  Btn.Top := WizardForm.Bevel.Top - Btn.Height - ScaleY(4);
  GhostBtn(S, L + Btn.Width + ScaleX(10), Btn.Top + (Btn.Height - ScaleY(38)) div 2, CustomMessage('CloseWizardBtn'), C_BG, @NextClick);
end;

{ ---------- sihirbaz iskeleti ---------- }

procedure InitializeWizard;
var
  R: Integer;
begin
  WizardForm.Caption := CustomMessage('WindowTitle');
  R := ScaleX(226);
  // Ust baslik ve alt cizgi yok; sayfalar sol seridin sagini doldurur
  WizardForm.MainPanel.Visible := False;
  WizardForm.Bevel1.Visible := False;
  WizardForm.Bevel.Visible := False;
  WizardForm.OuterNotebook.Height := WizardForm.ClientHeight;
  WizardForm.InnerNotebook.Left := R;
  WizardForm.InnerNotebook.Top := ScaleY(26);
  WizardForm.InnerNotebook.Width := WizardForm.ClientWidth - R - ScaleX(26);
  WizardForm.InnerNotebook.Height := WizardForm.ClientHeight - ScaleY(48);

  RepairPage := CreateCustomPage(wpWelcome, '', '');
  WelcomePage := CreateCustomPage(RepairPage.ID, '', '');
  UpgradePage := CreateCustomPage(WelcomePage.ID, '', '');
  RunningPage := CreateCustomPage(UpgradePage.ID, '', '');

  BuildRail;
  BuildLangPills;
  BuildRepair;
  BuildWelcome;
  BuildUpgrade;
  BuildRunning;
  BuildInstalling;
  WizardForm.NextButton.BringToFront;
  WizardForm.BackButton.BringToFront;
  WizardForm.CancelButton.BringToFront;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  // Sessiz (otomatik) guncellemede hicbir ozel sayfa gosterilmez
  if WizardSilent and ((PageID = RepairPage.ID) or (PageID = WelcomePage.ID) or (PageID = UpgradePage.ID)
    or (PageID = RunningPage.ID)) then
    Result := True
  else if PageID = RepairPage.ID then Result := not SameVersion
  else if PageID = WelcomePage.ID then Result := Installed
  else if PageID = UpgradePage.ID then Result := not Installed or SameVersion
  else if PageID = RunningPage.ID then Result := not AppIsRunning;
end;

procedure CurPageChanged(CurPageID: Integer);
var
  Mine, PreInstall: Boolean;
begin
  // Sessiz kurulumda Inno "Ileri"ye kendisi basar: dugmeler gizlenirse kurulum iptal olur
  if WizardSilent then Exit;
  Mine := (CurPageID = RepairPage.ID) or (CurPageID = WelcomePage.ID) or (CurPageID = UpgradePage.ID)
    or (CurPageID = RunningPage.ID) or (CurPageID = wpFinished);
  PreInstall := (CurPageID < wpPreparing) or (CurPageID >= 100);
  WizardForm.NextButton.Visible := not Mine and (CurPageID <> wpInstalling);
  WizardForm.BackButton.Visible := False;
  // Inno, Iptal dugmesi gorunmezse kapatma istegini (X, Vazgec, dil degisimi) yok sayar: gizleme, disari tasi
  if CancelLeft = 0 then CancelLeft := WizardForm.CancelButton.Left;
  if Mine then WizardForm.CancelButton.Left := -ScaleX(1000) else WizardForm.CancelButton.Left := CancelLeft;
  LangHost.Visible := PreInstall;
  if PreInstall then LangHost.BringToFront;
  if CurPageID = WelcomePage.ID then UpdateSpace;
  if CurPageID = RunningPage.ID then
  begin
    RunStatus.Caption := '';
    CloseBtnImg.Visible := True;
  end;
  if CurPageID = wpInstalling then
  begin
    SetRailStep(1);
    TipIndex := 0;
    TipTimer := SetTimer(0, 0, 6000, CreateCallback(@TipTick));
  end
  else if CurPageID = wpPreparing then
    SetRailStep(1)
  else if CurPageID = wpFinished then
  begin
    if TipTimer <> 0 then KillTimer(0, TipTimer);
    TipTimer := 0;
    SetRailStep(2);
    if not FinishBuilt then BuildFinished;
    FinishBuilt := True;
  end
  else
    SetRailStep(0);
end;

procedure DeinitializeSetup;
begin
  StopCloseTimer;
  if TipTimer <> 0 then KillTimer(0, TipTimer);
end;

{ ---------- kaldirma ---------- }

function OtherDataSize(const Root: String): Int64;
begin
  // profiles/ ve servers/ disindaki her sey: ayarlar, onbellek, gecici dosyalar
  Result := DirSize(Root) - DirSize(Root + '\profiles') - DirSize(Root + '\servers');
end;

procedure DeleteOtherData(const Root: String);
var
  R: TFindRec;
  P: String;
begin
  if FindFirst(Root + '\*', R) then
  try
    repeat
      P := Root + '\' + R.Name;
      if IsDir(R) then
      begin
        if (CompareText(R.Name, 'profiles') <> 0) and (CompareText(R.Name, 'servers') <> 0) then
          DelTree(P, True, True, True);
      end
      else if R.Attributes and FILE_ATTRIBUTE_DIRECTORY = 0 then
        DeleteFile(P);
    until not FindNext(R);
  finally
    FindClose(R);
  end;
end;

function UnRow(Parent: TWinControl; Y, W: Integer; const Cap, Size: String): TNewCheckBox;
var
  C: TPanel;
  T: TNewStaticText;
begin
  C := Card(Parent, ScaleX(24), Y, W, ScaleY(44), C_LINE, C_CARD);
  Result := TNewCheckBox.Create(C);
  Result.Parent := C;
  Result.Left := ScaleX(14);
  Result.Top := (C.Height - ScaleY(20)) div 2;
  Result.Width := W - ScaleX(130);
  Result.Height := ScaleY(20);
  Result.Caption := Cap;
  Result.Checked := False;
  T := Txt(C, 0, 0, 0, Size, 9, C_SUB, False);
  T.Left := C.Width - T.Width - ScaleX(14);
  T.Top := (C.Height - T.Height) div 2;
end;

procedure UnRemoveClick(Sender: TObject);
begin
  UnConfirmed := True;
  UnForm.Close;
end;

procedure UnCancelClick(Sender: TObject);
begin
  UnForm.Close;
end;

function AskWhatToRemove: Boolean;
var
  W, Y: Integer;
  T: TNewStaticText;
  ChkS, ChkP, ChkV: TNewCheckBox;
  Esc: TNewButton;
  Btn: TBitmapImage;
  Root: String;
begin
  Root := DataRoot;
  UnForm := CreateCustomForm(ScaleX(520), ScaleY(400), True, True);
  try
    UnForm.ClientWidth := ScaleX(520);
    UnForm.ClientHeight := ScaleY(400);
    UnForm.Caption := CustomMessage('UnTitle');
    UnForm.Color := C_BG;
    W := UnForm.ClientWidth - ScaleX(48);
    T := Txt(UnForm, ScaleX(24), ScaleY(22), W, CustomMessage('UnTitle'), 16, C_TEXT, True);
    T := Txt(UnForm, ScaleX(24), Below(T, ScaleY(6)), W, CustomMessage('UnBody'), 10, C_SUB, False);
    Y := Below(T, ScaleY(16));
    ChkS := UnRow(UnForm, Y, W, CustomMessage('UnSettings'), FmtSize(OtherDataSize(Root)));
    Y := Y + ScaleY(52);
    ChkP := UnRow(UnForm, Y, W, CustomMessage('UnProfiles'), FmtSize(DirSize(Root + '\profiles')));
    Y := Y + ScaleY(52);
    ChkV := UnRow(UnForm, Y, W, CustomMessage('UnServers'), FmtSize(DirSize(Root + '\servers')));
    Y := Y + ScaleY(56);
    // Yonetici parolasiyla acilinca bu, o yoneticinin klasorudur: kimin verisi oldugu gorunsun
    Txt(UnForm, ScaleX(24), Y, W, CustomMessage('UnWarn') + #13#10 + FmtMessage(CustomMessage('UnFolder'), [Root]), 9, C_RED_T, False);
    Btn := PrimaryBtn(UnForm, ScaleX(24), 0, CustomMessage('UnRemove'), C_RED, @UnRemoveClick);
    Btn.Top := UnForm.ClientHeight - Btn.Height - ScaleY(22);
    GhostBtn(UnForm, Btn.Left + Btn.Width + ScaleX(10), Btn.Top + (Btn.Height - ScaleY(38)) div 2, CustomMessage('CancelBtn'), C_BG, @UnCancelClick);
    // Esc ile vazgecmek icin gorunmeyen bir dugme
    Esc := TNewButton.Create(UnForm);
    Esc.Parent := UnForm;
    Esc.Left := -ScaleX(1000);
    Esc.Cancel := True;
    Esc.ModalResult := mrCancel;
    UnForm.ActiveControl := ChkS;
    UnConfirmed := False;
    UnForm.ShowModal;
    Result := UnConfirmed;
    UnSettings := ChkS.Checked;
    UnProfiles := ChkP.Checked;
    UnServers := ChkV.Checked;
  finally
    UnForm.Free;
  end;
end;

function DataFlagsParam: String;
var
  I: Integer;
begin
  Result := '';
  for I := 1 to ParamCount do
    if Pos('/VEGADATA=', Uppercase(ParamStr(I))) = 1 then
      Result := Uppercase(Copy(ParamStr(I), 11, 10));
end;

function InitializeUninstall: Boolean;
var
  Flags: String;
  Rc: Integer;
begin
  Result := True;
  while CheckForMutexes(APP_MUTEX) do
    if UninstallSilent or (MsgBox(CustomMessage('UnRunning'), mbError, MB_RETRYCANCEL) <> IDRETRY) then
    begin
      Result := False;
      Exit;
    end;
  if UninstallSilent then
  begin
    // Secimler, asagidaki yeniden baslatmadan gelir; duz sessiz kaldirma veriye dokunmaz
    Flags := DataFlagsParam;
    UnSettings := Pos('S', Flags) > 0;
    UnProfiles := Pos('P', Flags) > 0;
    UnServers := Pos('V', Flags) > 0;
    Exit;
  end;
  Result := False;
  if not AskWhatToRemove then Exit;
  Flags := '-';
  if UnSettings then Flags := Flags + 'S';
  if UnProfiles then Flags := Flags + 'P';
  if UnServers then Flags := Flags + 'V';
  // Inno'nun ikinci "Emin misiniz?" sorusu olmasin: /SILENT ilerlemeyi gosterir, onay sormaz.
  // Kaldirici kendini dogrudan calistiramiyor; kabuk uzerinden baslat.
  if not Exec(ExpandConstant('{cmd}'), '/c start "" "' + ExpandConstant('{uninstallexe}') + '" /SILENT /VEGADATA=' + Flags,
    '', SW_HIDE, ewNoWait, Rc) then
    MsgBox(SysErrorMessage(Rc), mbError, MB_OK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Root: String;
begin
  if CurUninstallStep <> usPostUninstall then Exit;
  Root := DataRoot;
  if not DirExists(Root) then Exit;
  if UnSettings and UnProfiles and UnServers then
    DelTree(Root, True, True, True)
  else
  begin
    if UnProfiles then DelTree(Root + '\profiles', True, True, True);
    if UnServers then DelTree(Root + '\servers', True, True, True);
    if UnSettings then DeleteOtherData(Root);
  end;
end;
