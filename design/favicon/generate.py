from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

root = Path(__file__).resolve().parent
# Reprise exacte de la silhouette et du dégradé de .brand-mark.
svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><defs><linearGradient id="brand" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#4fd8ff"/><stop offset="1" stop-color="#a78bfa"/></linearGradient></defs><path fill="url(#brand)" d="M16 2 30 9 30 23 16 30 2 23 2 9Z"/></svg>\n'''
(root / 'favicon.svg').write_text(svg, encoding='utf-8')
size = 512
mask = Image.new('L', (size, size))
ImageDraw.Draw(mask).polygon([(x*16,y*16) for x,y in [(16,2),(30,9),(30,23),(16,30),(2,23),(2,9)]], fill=255)
master = Image.new('RGBA', (size,size))
pixels = master.load()
for y in range(size):
    for x in range(size):
        t = (x+y)/(2*(size-1))
        pixels[x,y] = tuple(round(a+(b-a)*t) for a,b in zip((79,216,255),(167,139,250))) + (255,)
master.putalpha(mask)
for n in (16,32,48,180,192,512):
    master.resize((n,n), Image.Resampling.LANCZOS).save(root / f'favicon-{n}.png', optimize=True)
master.save(root / 'favicon.ico', sizes=[(16,16),(32,32),(48,48)])
preview = Image.new('RGB', (1000,520), '#07112a')
d = ImageDraw.Draw(preview)
fontpath='/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
font = ImageFont.truetype(fontpath, 24)
small = ImageFont.truetype(fontpath, 16)
d.text((40,30), 'BoLeryos / Favicon', font=font, fill='#e7f0ff')
d.text((40,72), 'Emblème existant · cyan #4fd8ff / violet #a78bfa', font=small, fill='#8ea3c7')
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
print('SVG, 6 PNG, ICO et aperçu générés ; dimensions et ICO vérifiés.')
