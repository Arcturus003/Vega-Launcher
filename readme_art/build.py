"""Draws the README pictures in the website's look (needs Edge or Chrome): python readme_art/build.py

GitHub strips styles and fonts from a README, so the headings with our pixel font and scenery are pictures.
Scenery, window captures and fonts come from docs/; a picture's text is repeated in its alt text in the README.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage  # noqa: E402

HERE = Path(__file__).resolve().parent
DOCS = HERE.parent / "docs"
WIDTH, SCALE = 880, 2  # GitHub shows a README about 880 px wide

CSS = """
@font-face{font-family:Rubik;font-weight:400 600;src:url(fonts/rubik-latin-ext.woff2);unicode-range:U+0100-0130,U+0132-02BA,U+1E00-1EFF}
@font-face{font-family:Rubik;font-weight:400 600;src:url(fonts/rubik-latin.woff2);unicode-range:U+0000-00FF,U+0131,U+2000-206F}
@font-face{font-family:Pixel;src:url(fonts/vega-pixel.woff2)}
*{box-sizing:border-box;margin:0}body{width:880px;background:#0000;font:400 20px/1.45 Rubik;color:#f7fbff}
.art{position:relative;width:880px;overflow:hidden;background:#0e1420}
.stone{background:#e2e5b3;color:#182030}.stone p{color:#434c5a}.dusk{background:#2b4f7d}
h1,h2{font:400 46px/1.28 Pixel;text-transform:uppercase}h2{font-size:33px}
img{display:block}.bg{position:absolute;object-fit:cover}.win{position:absolute;box-shadow:0 16px 36px -6px #050b14b3}
.foot{clip-path:polygon(0 0,100% 0,100% calc(100% - 36px),92% calc(100% - 36px),92% calc(100% - 18px),83% calc(100% - 18px),83% 100%,66% 100%,66% calc(100% - 18px),58% calc(100% - 18px),58% 100%,34% 100%,34% calc(100% - 18px),21% calc(100% - 18px),21% calc(100% - 36px),9% calc(100% - 36px),9% calc(100% - 18px),0 calc(100% - 18px))}
.head{clip-path:polygon(0 18px,9% 18px,9% 0,21% 0,21% 18px,34% 18px,34% 36px,58% 36px,58% 18px,66% 18px,66% 36px,83% 36px,83% 18px,92% 18px,92% 0,100% 0,100% 100%,0 100%)}
table{border-collapse:collapse;width:100%}td{padding:5px 0;border-bottom:4px solid #cdd195}td+td{text-align:right;font-size:31px;line-height:1.15;font-weight:600;color:#2b4f7d}tr:last-child td{border:0}
.btn{display:inline-block;padding:15px 28px 19px;background:#8cc4f5;color:#182030;font-weight:600;font-size:22px;line-height:1.2;white-space:nowrap;box-shadow:inset 0 3px #ffffff80,inset 0 -5px #0000003d}
"""


def pictures(lang):
    def t(en, tr):
        return tr if lang == "tr" else en

    rows = "".join(f"<tr><td>{mc}<td>Java {java}" for mc, java in (
        (t("1.16.5 and older", "1.16.5 ve öncesi"), 8), ("1.17 – 1.20.4", 17), ("1.20.5 – 1.21.x", 21),
        (t("26.1 and newer", "26.1 ve sonrası"), 25)))
    return {
        "hero": (560, f"""<div class="art foot" style="height:560px">
            <img class="bg" src="img/hero.webp" style="left:0;bottom:0;width:880px;height:495px;-webkit-mask:linear-gradient(#0000,#000 32%)">
            <div style="position:absolute;left:44px;top:34px;display:flex;align-items:center;gap:13px;font-weight:600;font-size:23px">
            <img src="vega_icon.png" width="48" style="image-rendering:pixelated">Vega Launcher</div>
            <h1 style="position:absolute;left:44px;top:108px">{t("Pick the mods.<br>Vega sets up the rest.", "Modu seç.<br>Gerisini Vega kursun.")}</h1></div>"""),
        "download": (62, f"""<span class="btn">{t("Download for Windows", "Windows için indir")}</span>"""),
        "java": (306, f"""<div class="art stone head" style="height:306px;padding:62px 44px 0;display:grid;grid-template-columns:1fr 410px;gap:44px">
            <h2>{t("Stop hunting for Java", "Java aramakla uğraşma")}</h2><table>{rows}</table></div>"""),
        "packs": (650, f"""<div class="art stone foot" style="height:650px"><h2 style="padding:34px 44px 0">{t("Modrinth and CurseForge<br>in one place", '<span lang="en">Modrinth</span> ve CurseForge<br>aynı yerde')}</h2>
            <img class="bg" src="img/base.webp" style="left:0;top:148px;width:880px;height:502px;object-position:50% 75%">
            <img class="win" src="img/packs-{lang}.webp" style="left:70px;top:176px;width:740px"></div>"""),
        "server": (520, f"""<div class="art dusk foot" style="height:520px"><img class="bg" src="img/friends.webp" style="left:0;top:0;width:880px;height:340px;object-position:50% 60%">
            <h2 style="position:absolute;left:44px;top:366px;width:500px">{t("Your friends, on your server, tonight", "Arkadaşların bu akşam sunucunda")}</h2>
            <img class="win" src="img/server-{lang}.webp" style="right:44px;top:40px;width:270px"></div>"""),
        "crash": (530, f"""<div class="art stone foot" style="height:530px"><img class="bg" src="img/crash.webp" style="left:0;top:0;width:470px;height:530px;object-position:38% 50%">
            <h2 style="position:absolute;left:506px;top:34px;width:350px">{t("Game crashed? See why.", "Oyun çöktü mü? Sebebini gör.")}</h2>
            <img class="win" src="img/crash-{lang}.webp" style="right:30px;top:146px;width:440px"></div>"""),
    }


def draw(browser, tmp, lang, name, height, body):
    page, shot = Path(tmp, f"{name}-{lang}.html"), Path(tmp, f"{name}-{lang}.png")
    page.write_text(f'<!DOCTYPE html><html lang="{lang}"><meta charset="utf-8"><base href="{DOCS.as_uri()}/">'
                    f"<style>{CSS}</style><body>{body}", encoding="utf-8")
    # The window is taller than the picture: headless browsers cut a strip off the bottom.
    subprocess.run([browser, "--headless", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={tmp}/{name}-{lang}",
                    f"--force-device-scale-factor={SCALE}", "--default-background-color=00000000", "--virtual-time-budget=4000",
                    f"--window-size={WIDTH},{height + 200}", f"--screenshot={shot}", page.as_uri()],
                   check=True, capture_output=True, timeout=60)
    image = QImage(str(shot)).copy(0, 0, WIDTH * SCALE, height * SCALE)
    if name == "download":  # as wide as its text
        width = next(x for x in range(image.width() - 1, 0, -1) if image.pixelColor(x, 20).alpha()) + 1
        image = image.copy(0, 0, width, image.height())
    out = HERE / f"{name}-{lang}.webp"
    if image.isNull() or not image.save(str(out), "WEBP", 88):
        raise RuntimeError(f"could not draw {out.name}")
    return f"{out.name} {image.width()}x{image.height()} {out.stat().st_size // 1024} KB"


if __name__ == "__main__":
    folders = [os.environ.get(v, "") for v in ("ProgramFiles", "ProgramFiles(x86)")]
    browser = shutil.which("msedge") or shutil.which("chrome") or next(
        (p for f in folders for p in (rf"{f}\Microsoft\Edge\Application\msedge.exe", rf"{f}\Google\Chrome\Application\chrome.exe")
         if os.path.isfile(p)), None)
    if not browser:
        sys.exit("Edge or Chrome is needed")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(draw, browser, tmp, lang, name, *picture)
                for lang in ("en", "tr") for name, picture in pictures(lang).items()]
        for job in jobs:
            print(job.result())
