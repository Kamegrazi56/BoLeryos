"""Maquette phase 4 : espacements (grille de 4 px) et largeur du conteneur. Génère echelle.png, grille-1280.png,
grille-1440.png, mobile-4-colonnes.png. Tempérament B, accent cyan, Space Grotesk 16 px.
Usage : LD_LIBRARY_PATH=... python rendre.py"""
from pathlib import Path
from playwright.sync_api import sync_playwright

ICI = Path(__file__).resolve().parent
LIEN = ("https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700"
        "&family=JetBrains+Mono:wght@400;500&display=swap")
PALIERS = [(4, "icône ↔ libellé"), (8, "éléments très liés"), (12, "padding bouton / champ"), (16, "padding petite carte"),
           (24, "entre deux cartes · padding panneau"), (32, "entre deux sections"), (48, "grande séparation"), (64, "rare : haut de page")]
CSS = """
*{box-sizing:border-box} body{margin:0;background:#070B16;color:#E7F0FF;font:16px/1.5 'Space Grotesk',system-ui,sans-serif}
.wrap{margin:0 auto;padding:24px 0}
.grid12{display:grid;grid-template-columns:repeat(12,1fr);column-gap:24px;row-gap:24px;position:relative}
.cols{position:absolute;inset:0;display:grid;grid-template-columns:repeat(12,1fr);column-gap:24px;pointer-events:none;z-index:2}
.cols i{background:rgba(79,216,255,.09);border-left:1px dashed rgba(79,216,255,.25);border-right:1px dashed rgba(79,216,255,.25)}
.card{background:#0E1526;border:1px solid rgba(255,255,255,.08);border-radius:12px;padding:24px;position:relative;z-index:1}
.s4{grid-column:span 4}.s8{grid-column:span 8}.s12{grid-column:span 12}
h1{font-size:31px;line-height:1.2;margin:0 0 8px}h2{font-size:25px;line-height:1.25;margin:0 0 16px}h3{font-size:20px;margin:0 0 8px;color:#4FD8FF}
p{margin:0;color:#9AA9C7}.btn{display:inline-flex;align-items:center;gap:8px;padding:12px 16px;border-radius:8px;background:#4FD8FF;color:#03121a;font-weight:700;margin-top:16px}
.mono{font-family:'JetBrains Mono',monospace;font-variant-numeric:tabular-nums}
table{width:100%;border-collapse:collapse}td,th{padding:8px 12px;text-align:left;border-bottom:1px solid rgba(255,255,255,.08)}th{color:#9AA9C7;font-weight:500;font-size:14px}
.tag{display:inline-block;padding:4px 12px;border-radius:8px;background:#4FD8FF;color:#03121a;font:700 13px system-ui;margin-bottom:16px}
.sec{margin-top:48px}
.bar{height:16px;background:#4FD8FF;border-radius:2px}.row{display:grid;grid-template-columns:72px 240px 1fr;gap:16px;align-items:center;padding:8px 0;border-bottom:1px solid rgba(255,255,255,.06)}
"""
ECRAN = """<div class="tag">{tag}</div><h1>Constructions</h1><p>Niveaux et files d'attente par planète.</p>
<section class="sec"><h2>Aperçu</h2><div class="grid12">{cols}
<div class="card s4"><h3>Terra</h3><p>7 tâches en file</p><span class="btn">+ Ajouter</span></div>
<div class="card s4"><h3>Aurora</h3><p>3 tâches en file</p><span class="btn">+ Ajouter</span></div>
<div class="card s4"><h3>Nova</h3><p>Aucune tâche</p><span class="btn">+ Ajouter</span></div></div></section>
<section class="sec"><h2>Niveaux actuels</h2><div class="grid12">
<div class="card s12"><table><tr><th>Bâtiment</th><th>Terra</th><th>Aurora</th><th>Nova</th></tr>
<tr><td>Mine de métal</td><td class="mono">24</td><td class="mono">21</td><td class="mono">18</td></tr>
<tr><td>Centrale solaire</td><td class="mono">22</td><td class="mono">22</td><td class="mono">19</td></tr></table></div></div></section>"""
ECHELLE = "".join(f'<div class="row"><b class="mono">{v} px</b><div class="bar" style="width:{v*3}px"></div><span style="color:#9AA9C7">{r}</span></div>' for v, r in PALIERS)


def page(corps: str, largeur: int) -> str:
    return f'<!doctype html><html lang="fr"><meta charset="utf-8"><link rel="stylesheet" href="{LIEN}"><style>{CSS}</style><body style="width:{largeur}px">{corps}</body></html>'


def ecran(tag: str, max_w: int) -> str:
    cols = '<div class="cols">' + "<i></i>" * 12 + "</div>"
    return f'<div class="wrap" style="max-width:{max_w}px;padding:24px">{ECRAN.format(tag=tag, cols=cols)}</div>'


def mobile() -> str:
    carte = lambda t: f'<div class="card" style="margin-bottom:16px"><h3>{t}</h3><p>7 tâches en file</p><span class="btn">+ Ajouter</span></div>'
    return ('<div style="padding:16px"><div class="tag">Mobile : 4 colonnes, marges de 16 px</div><h1 style="font-size:25px">Constructions</h1>'
            '<p style="margin-bottom:24px">Niveaux et files d\'attente.</p>' + carte("Terra") + carte("Aurora") + "</div>")


def main() -> None:
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pg = nav.new_page(viewport={"width": 1920, "height": 600})
        cas = [("echelle", 1000, f'<div class="wrap" style="max-width:900px;padding:24px"><div class="tag">Échelle d\'espacement : multiples de 4 px</div>{ECHELLE}</div>'),
               ("grille-1280", 1920, ecran("Conteneur 1280 px · 12 colonnes · gouttière 24 px", 1280)),
               ("grille-1440", 1920, ecran("Conteneur 1440 px · 12 colonnes · gouttière 24 px", 1440)),
               ("mobile-4-colonnes", 390, mobile())]
        for nom, larg, corps in cas:
            pg.set_viewport_size({"width": larg, "height": 600})
            pg.set_content(page(corps, larg), wait_until="networkidle")
            pg.evaluate("document.fonts.ready")
            pg.screenshot(path=str(ICI / f"{nom}.png"), full_page=True)
        nav.close()


if __name__ == "__main__":
    main()
