"""Maquette phase 3 : typographie (tempérament B, accent cyan). Génère police-{A,B,C}.png et taille-14-16.png.
Les polices viennent de Google Fonts le temps du rendu. Usage : LD_LIBRARY_PATH=... python rendre.py"""
from pathlib import Path
from playwright.sync_api import sync_playwright

ICI = Path(__file__).resolve().parent
LIEN = ("https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Rajdhani:wght@500;600;700"
        "&family=Space+Grotesk:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap")
OPTIONS = {
    "A": ("Inter seul + JetBrains Mono (le plus proche du guide)", "Inter", "Inter", "2 familles"),
    "B": ("Rajdhani (titres) + Inter + JetBrains Mono (actuel, futuriste)", "Rajdhani", "Inter", "3 familles"),
    "C": ("Space Grotesk + JetBrains Mono (spatial, sobre)", "Space Grotesk", "Space Grotesk", "2 familles"),
}
# Échelle ratio 1,25 : (nom, taille, interligne). Base 14 = console dense ; base 16 = valeurs du guide.
ECHELLE = {
    14: [("H1", 27, 1.2), ("H2", 22, 1.25), ("H3", 17, 1.3), ("Corps", 14, 1.5), ("Petit", 12, 1.4)],
    16: [("H1", 31, 1.2), ("H2", 25, 1.25), ("H3", 20, 1.3), ("Corps", 16, 1.5), ("Petit", 12, 1.4)],
}
LIGNES = [("Mine de métal", "24", "21", "18"), ("Centrale solaire", "22", "22", "19"), ("Chantier spatial", "12", "10", "8")]


def bloc(titres: str, texte: str, base: int, tag: str) -> str:
    e = {n: (s, lh) for n, s, lh in ECHELLE[base]}
    rows = "".join(f"<tr><td>{a}</td><td class='n'>{b}</td><td class='n'>{c}</td><td class='n'>{d}</td></tr>" for a, b, c, d in LIGNES)
    spec = "".join(f"<tr><td>{n}</td><td class='n'>{s} px</td><td class='n'>{lh}</td></tr>" for n, s, lh in ECHELLE[base])
    f = lambda n: f"font-size:{e[n][0]}px;line-height:{e[n][1]}"
    return f"""<div class="col" style="--t:'{titres}',system-ui,sans-serif;--b:'{texte}',system-ui,sans-serif">
<div class="tag">{tag}</div>
<h1 style="{f('H1')}">Constructions</h1><h2 style="{f('H2')}">Niveaux actuels</h2><h3 style="{f('H3')}">Planète Terra</h3>
<p style="{f('Corps')}">Le bot lance les constructions dans l'ordre de la file d'attente, puis revient vérifier les ressources toutes les quinze minutes.</p>
<table style="{f('Corps')}"><tr><th style="{f('Petit')}">Bâtiment</th><th class="n" style="{f('Petit')}">Terra</th><th class="n" style="{f('Petit')}">Aurora</th><th class="n" style="{f('Petit')}">Nova</th></tr>{rows}</table>
<p class="meta" style="{f('Petit')}">Dernier passage : 14:32:08 — prochain dans 00:12:45 — 7 tâches</p>
<table class="spec" style="{f('Petit')}"><tr><th>Rôle</th><th class="n">Taille</th><th class="n">Interligne</th></tr>{spec}</table></div>"""


def page(corps: str, largeur: int) -> str:
    return f"""<!doctype html><html lang="fr"><meta charset="utf-8"><link rel="stylesheet" href="{LIEN}"><style>
*{{box-sizing:border-box}} body{{margin:0;width:{largeur}px;background:#070B16;color:#E7F0FF;display:flex;gap:24px;padding:24px;font-family:var(--b)}}
.col{{flex:1;background:#0E1526;border:1px solid rgba(255,255,255,.08);border-radius:16px;padding:24px;font-family:var(--b)}}
.tag{{display:inline-block;padding:5px 14px;border-radius:8px;background:#4FD8FF;color:#03121a;font:700 12px system-ui;margin-bottom:14px}}
h1,h2,h3{{font-family:var(--t);margin:0 0 8px;font-weight:700}} h3{{color:#4FD8FF;font-weight:600}} p{{margin:0 0 14px;max-width:65ch;color:#9AA9C7}}
table{{width:100%;border-collapse:collapse;margin:0 0 14px}} td,th{{padding:7px 8px;border-bottom:1px solid rgba(255,255,255,.08);text-align:left}}
th{{color:#9AA9C7;font-weight:600}} .n{{text-align:right;font-family:'JetBrains Mono',monospace;font-variant-numeric:tabular-nums}}
.meta{{color:#7383A3;font-family:'JetBrains Mono',monospace}} .spec{{margin-top:10px;color:#9AA9C7}}
</style><body>{corps}</body></html>"""


def main() -> None:
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pg = nav.new_page(viewport={"width": 760, "height": 600})
        for code, (label, titres, texte, _) in OPTIONS.items():
            pg.set_content(page(bloc(titres, texte, 14, f"{code} — {label}"), 760), wait_until="networkidle")
            pg.evaluate("document.fonts.ready")
            pg.screenshot(path=str(ICI / f"police-{code}.png"), full_page=True)
        pg.set_viewport_size({"width": 1400, "height": 600})
        corps = bloc("Inter", "Inter", 14, "Texte de base 14 px (dense)") + bloc("Inter", "Inter", 16, "Texte de base 16 px (guide)")
        pg.set_content(page(corps, 1400), wait_until="networkidle")
        pg.evaluate("document.fonts.ready")
        pg.screenshot(path=str(ICI / "taille-14-16.png"), full_page=True)
        nav.close()


if __name__ == "__main__":
    main()
