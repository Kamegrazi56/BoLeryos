"""Maquette phase 2 : même écran (tempérament B) avec 3 accents. Génère palette-{A,B,C}.png.
Usage : LD_LIBRARY_PATH=... python rendre.py"""
from pathlib import Path
from playwright.sync_api import sync_playwright

ICI = Path(__file__).resolve().parent
NEUTRES = {"base": "#070B16", "surface": "#0E1526", "elevated": "#172038"}
TEXTES = {"primary": "#E7F0FF", "secondary": "#9AA9C7", "muted": "#7383A3"}
ETATS = {"ok": "#34D399", "warn": "#FBBF24", "err": "#FB7185", "info": "#60A5FA"}
ACCENTS = {
    "A": ("Cyan (actuel)", "#4FD8FF", "#7DE6FF"),
    "B": ("Violet", "#9D8CFF", "#B8ACFF"),
    "C": ("Rose magenta", "#F472B6", "#F79BCB"),
}


def luminance(h: str) -> float:
    vals = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    vals = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in vals]
    return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]


def contraste(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return round((hi + 0.05) / (lo + 0.05), 1)


def swatch(nom: str, couleur: str, fond: str) -> str:
    return (f'<div class="sw"><i style="background:{couleur}"></i><span>{nom}</span>'
            f'<code>{couleur} · {contraste(couleur, fond)}:1</code></div>')


def page(code: str) -> str:
    label, acc, hover = ACCENTS[code]
    s = NEUTRES["surface"]
    subtle = f"{acc}26"  # fond subtil : 15 % d'opacité
    neutres = "".join(swatch(f"bg-{k}", v, s) for k, v in NEUTRES.items())
    textes = "".join(swatch(f"text-{k}", v, s) for k, v in TEXTES.items())
    etats = "".join(swatch(k, v, s) for k, v in ETATS.items())
    accents = swatch("accent repos", acc, s) + swatch("accent survol", hover, s) + (
        f'<div class="sw"><i style="background:{subtle};border:1px solid {acc}"></i><span>accent subtil</span><code>{acc} à 15 %</code></div>')
    return f"""<!doctype html><html lang="fr"><meta charset="utf-8"><style>
*{{box-sizing:border-box}} body{{margin:0;width:1100px;font-family:Inter,"Segoe UI",system-ui,sans-serif;color:{TEXTES['primary']};
background:{NEUTRES['base']};padding:20px 24px}}
.tag{{display:inline-block;padding:6px 16px;font:700 13px system-ui;letter-spacing:.08em;text-transform:uppercase;color:#03121a;background:{acc};margin-bottom:16px;border-radius:8px}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:20px}}
.card{{background:{s};border:1px solid rgba(255,255,255,.08);border-radius:16px;padding:20px;box-shadow:0 10px 30px rgba(0,0,0,.45)}}
h2{{margin:0 0 12px;font-size:16px}} .sw{{display:grid;grid-template-columns:28px 110px 1fr;align-items:center;gap:10px;padding:4px 0;font-size:13px}}
.sw i{{width:24px;height:24px;border-radius:6px;border:1px solid rgba(255,255,255,.15)}} code{{color:{TEXTES['secondary']};font-size:12px}}
.btn{{display:inline-block;padding:9px 18px;border-radius:10px;font-weight:700;font-size:14px;margin-right:8px}}
.p{{background:{acc};color:#03121a}} .g{{border:1px solid {acc};color:{acc}}}
.badge{{display:inline-block;padding:3px 10px;border-radius:6px;font-size:12px;background:{subtle};color:{acc};margin-right:6px}}
table{{width:100%;border-collapse:collapse;font-size:14px;margin:12px 0}} td,th{{padding:8px 10px;border-bottom:1px solid rgba(255,255,255,.08);text-align:left}}
th{{color:{TEXTES['secondary']};font-size:12px}} tr.sel td{{background:{subtle}}} a{{color:{acc}}}
.menu{{background:{NEUTRES['elevated']};border-radius:12px;padding:10px 14px;margin-top:10px;font-size:13px}}
</style><body><div class="tag">{code} — Accent : {label}</div>
<div class="grid"><div class="card"><h2>Exemple d'écran</h2>
<span class="badge">Kael</span><span class="badge" style="background:{ETATS['ok']}26;color:{ETATS['ok']}">Connecté</span><span class="badge" style="background:{ETATS['info']}26;color:{ETATS['info']}">Info</span>
<table><tr><th>Bâtiment</th><th>Niveau</th><th>État</th></tr>
<tr><td>Mine de métal</td><td>24</td><td style="color:{ETATS['warn']}">En retard</td></tr>
<tr class="sel"><td><a href="#">Centrale solaire</a> (sélection)</td><td>22</td><td style="color:{ETATS['ok']}">Atteint</td></tr>
<tr><td>Bouclier</td><td style="color:{TEXTES['muted']}">—</td><td style="color:{ETATS['err']}">Bloqué</td></tr></table>
<span class="btn p">Lancer</span><span class="btn g">Actualiser</span>
<div class="menu">Menu déroulant (bg-elevated)</div></div>
<div class="card"><h2>Neutres (60 %)</h2>{neutres}<h2 style="margin-top:12px">Textes</h2>{textes}
<h2 style="margin-top:12px">Accent (10 %)</h2>{accents}<h2 style="margin-top:12px">États</h2>{etats}</div></div>
<p style="font-size:12px;color:{TEXTES['muted']}">Chiffre = contraste sur bg-surface (minimum demandé : 4,5:1).</p></body></html>"""


def main() -> None:
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pg = nav.new_page(viewport={"width": 1100, "height": 500})
        for code in ACCENTS:
            pg.set_content(page(code))
            pg.screenshot(path=str(ICI / f"palette-{code}.png"), full_page=True)
        nav.close()


if __name__ == "__main__":
    main()
