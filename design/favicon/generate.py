"""Exporte le logo vectoriel en icônes de navigateur et en aperçu."""
import io
import os
from pathlib import Path
from shutil import copyfile

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parent


def render_logo() -> Image.Image:
    """Utilise le même rendu SVG que dans la barre du navigateur."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 512, "height": 512})
        page.goto((root / "favicon.svg").as_uri())
        page.evaluate("document.documentElement.setAttribute('width', '512')")
        page.evaluate("document.documentElement.setAttribute('height', '512')")
        png = page.screenshot(omit_background=True)
        browser.close()
    return Image.open(io.BytesIO(png)).convert("RGBA")


master = render_logo()
for n in (16,32,48,180,192,512):
    master.resize((n,n), Image.Resampling.LANCZOS).save(root / f'favicon-{n}.png', optimize=True)
master.save(root / 'favicon.ico', sizes=[(16,16),(32,32),(48,48)])
preview = Image.new('RGB', (1000,520), '#07112a')
d = ImageDraw.Draw(preview)
fontpath='/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
font = ImageFont.truetype(fontpath, 24)
small = ImageFont.truetype(fontpath, 16)
d.text((40,30), 'BoLeryos / Favicon', font=font, fill='#e7f0ff')
d.text((40,72), 'Monogramme B · bleu glacier et or', font=small, fill='#8ea3c7')
preview.paste(master.resize((220,220),Image.Resampling.LANCZOS),(65,160),master.resize((220,220),Image.Resampling.LANCZOS))
for row,(bg,fg) in enumerate([('#e7e9ed','#202938'),('#202638','#e7f0ff')]):
    y=150+row*100
    d.rounded_rectangle((370,y,945,y+70),radius=12,fill=bg)
    icon=master.resize((16,16),Image.Resampling.LANCZOS)
    preview.paste(icon,(392,y+27),icon)
    d.text((422,y+23),'BoLeryos | Accueil',font=small,fill=fg)
    d.text((913,y+23),'×',font=small,fill=fg)
for idx,n in enumerate((16,32,48)):
    x=395+idx*135
    icon=master.resize((n,n),Image.Resampling.LANCZOS)
    preview.paste(icon,(x,390),icon)
    d.text((x,452),f'{n} px',font=small,fill='#8ea3c7')
preview.save(root / 'apercu.png', optimize=True)
# Vérification des dimensions et des trois entrées ICO.
for n in (16,32,48,180,192,512):
    with Image.open(root / f'favicon-{n}.png') as im:
        assert im.size == (n,n) and im.mode == 'RGBA'
with Image.open(root / 'favicon.ico') as im:
    assert im.ico.sizes() == {(16,16),(32,32),(48,48)}
for filename in ("favicon.svg", "favicon-32.png", "favicon.ico"):
    copyfile(root / filename, root.parents[1] / "app" / "static" / filename)
