"""Maquette phase 6 : bibliothèque d'icônes (Lucide, Phosphor, Heroicons), trait 1,5 px, tailles 16/20/24.
Génère icones-{A,B,C}.png. Usage : LD_LIBRARY_PATH=... python rendre.py (après recuperer.py)"""
import re
from pathlib import Path
from playwright.sync_api import sync_playwright

ICI = Path(__file__).resolve().parent
LIEN = "https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap"
CUT = "polygon(8px 0,100% 0,100% calc(100% - 8px),calc(100% - 8px) 100%,0 100%,0 8px)"
OPTIONS = {"A": ("lucide", "Lucide — filaire, trait 1,5 px, extrémités arrondies"),
           "B": ("phosphor", "Phosphor — filaire plus épais (trait fixe), très lisible en petit"),
           "C": ("heroicons", "Heroicons — filaire sobre, trait 1,5 px, plus géométrique")}


def ico(biblio: str, nom: str, taille: int) -> str:
    svg = (ICI / "icones" / f"{biblio}-{nom}.svg").read_text(encoding="utf-8")
    svg = re.sub(r"<!--.*?-->", "", svg, flags=re.S)
    # seule la balise <svg> racine perd ses dimensions (les rectangles internes en ont besoin)
    racine = re.match(r"<svg[^>]*>", svg.strip(), flags=re.S).group(0)
    propre = re.sub(r'\s(width|height|class)="[^"]*"', "", racine)
    svg = svg.strip().replace(racine, propre, 1)
    return svg.replace("<svg", f'<svg class="ic" style="width:{taille}px;height:{taille}px"', 1)


def page(code: str) -> str:
    biblio, label = OPTIONS[code]
    i = lambda n, t: ico(biblio, n, t)
    nav = "".join(f'<span class="nav{" on" if a else ""}">{i(n, 20)}{t}</span>' for n, t, a in
                  [("planete", "Accueil", 0), ("usine", "Constructions", 1), ("recherches", "Recherches", 0), ("fusee", "Flottes", 0), ("reglages", "Réglages", 0)])
    return f"""<!doctype html><html lang="fr"><meta charset="utf-8"><link rel="stylesheet" href="{LIEN}"><style>
*{{box-sizing:border-box}} body{{margin:0;width:1100px;padding:24px;background:#070B16;color:#E7F0FF;font:16px/1.5 'Space Grotesk',system-ui,sans-serif}}
.ic{{display:inline-block;vertical-align:middle;flex:none;stroke-width:1.5}}
.tag{{display:inline-block;padding:4px 12px;border-radius:8px;background:#4FD8FF;color:#03121a;font:700 13px system-ui;margin-bottom:24px}}
.navbar{{display:flex;gap:24px;padding:12px 16px;border-radius:12px;background:#0E1526;border:1px solid rgba(255,255,255,.08);margin-bottom:24px}}
.nav{{display:inline-flex;align-items:center;gap:8px;color:#9AA9C7;font-weight:500}} .nav.on{{color:#4FD8FF}}
.g{{display:grid;grid-template-columns:1fr 1fr;gap:24px}} .card{{background:#0E1526;border:1px solid rgba(255,255,255,.08);border-radius:12px;padding:24px}}
h3{{margin:0 0 16px;font-size:16px;color:#9AA9C7;font-weight:500}}
.btn{{display:inline-flex;align-items:center;gap:8px;padding:12px 20px;clip-path:{CUT};font-weight:700;margin:0 8px 8px 0}}
.p{{background:#4FD8FF;color:#03121a}} .gh{{background:rgba(79,216,255,.12);color:#4FD8FF;box-shadow:inset 0 0 0 1px #4FD8FF}}
.on-btn{{background:linear-gradient(180deg,#5ef0b0,#34d399);color:#03130c;letter-spacing:.14em;text-transform:uppercase}}
table{{width:100%;border-collapse:collapse}} td{{padding:8px 0;border-bottom:1px solid rgba(255,255,255,.08)}} td.s{{display:flex;align-items:center;gap:8px}}
.ok{{color:#34D399}} .wa{{color:#FBBF24}} .in{{color:#60A5FA}}
.vide{{text-align:center;padding:24px;color:#9AA9C7;border:1px dashed rgba(255,255,255,.16);border-radius:12px;margin-top:16px}} .vide .ic{{color:#4FD8FF;margin-bottom:8px}}
.t{{display:flex;gap:24px;align-items:center;color:#9AA9C7;font-size:13px;margin-top:16px}}
</style><body><div class="tag">{code} — {label}</div>
<div class="navbar">{nav}</div>
<div class="g"><div class="card"><h3>Boutons (icônes de 16 px)</h3>
<span class="btn on-btn">{i('lecture', 16)}Bot : ON</span><span class="btn p">{i('lecture', 16)}Lancer</span><span class="btn gh">{i('actualiser', 16)}Actualiser</span>
<span class="btn gh">{i('plus', 16)}Ajouter</span><span class="btn gh">{i('pause', 16)}Pause</span><span class="btn gh">{i('recherche', 16)}Chercher</span>
<div class="t"><span>16 px {i('plus', 16)}</span><span>20 px {i('plus', 20)}</span><span>24 px {i('plus', 24)}</span></div></div>
<div class="card"><h3>États (icônes de 16 px)</h3><table>
<tr><td class="s ok">{i('valider', 16)}Atteint</td><td>Centrale solaire</td></tr>
<tr><td class="s wa">{i('alerte', 16)}En retard</td><td>Mine de métal</td></tr>
<tr><td class="s in">{i('info', 16)}En file</td><td>Laboratoire</td></tr></table>
<div class="vide">{i('planete', 24)}<br>Aucune planète sélectionnée {i('deplier', 16)}</div></div></div></body></html>"""


def main() -> None:
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pg = nav.new_page(viewport={"width": 1100, "height": 600})
        for code in OPTIONS:
            pg.set_content(page(code), wait_until="networkidle")
            pg.evaluate("document.fonts.ready")
            pg.screenshot(path=str(ICI / f"icones-{code}.png"), full_page=True)
        nav.close()


if __name__ == "__main__":
    main()
