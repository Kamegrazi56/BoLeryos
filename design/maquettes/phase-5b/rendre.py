"""Maquette phase 5 (2e passe) : on part des coins coupés du bot actuel (bouton « BOT : ON »).
3 façons de les appliquer. Génère coins-{A,B,C}.png. Usage : LD_LIBRARY_PATH=... python rendre.py"""
from pathlib import Path
from playwright.sync_api import sync_playwright

ICI = Path(__file__).resolve().parent
LIEN = "https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap"
CUT = "polygon(8px 0,100% 0,100% calc(100% - 8px),calc(100% - 8px) 100%,0 100%,0 8px)"
CUT_L = "polygon(12px 0,100% 0,100% calc(100% - 12px),calc(100% - 12px) 100%,0 100%,0 12px)"
# code : (libellé, coupé sur les petits éléments, coupé sur menus/fenêtres, coupé sur les cartes)
OPTIONS = {
    "A": ("Coins coupés sur boutons, badges et pastilles ; cartes, champs, menus arrondis", True, False, False),
    "B": ("A + menus et fenêtres aussi à coins coupés ; cartes et champs arrondis", True, True, False),
    "C": ("Tout à coins coupés (cartes comprises), seuls les champs restent arrondis", True, True, True),
}


def page(code: str) -> str:
    label, petit, flot, carte = OPTIONS[code]
    cp = f"clip-path:{CUT};border-radius:0" if petit else "border-radius:8px"
    cf = f"clip-path:{CUT_L};border-radius:0" if flot else "border-radius:8px"
    cc = f"clip-path:{CUT_L};border-radius:0" if carte else "border-radius:12px"
    return f"""<!doctype html><html lang="fr"><meta charset="utf-8"><link rel="stylesheet" href="{LIEN}"><style>
*{{box-sizing:border-box}} body{{margin:0;width:1100px;padding:24px;background:#070B16;color:#E7F0FF;font:16px/1.5 'Space Grotesk',system-ui,sans-serif}}
.tag{{display:inline-block;padding:4px 12px;border-radius:8px;background:#4FD8FF;color:#03121a;font:700 13px system-ui;margin-bottom:24px}}
.top{{display:flex;align-items:center;gap:12px;margin-bottom:24px}}
.on{{padding:8px 20px;{cp};background:linear-gradient(180deg,#5ef0b0,#34d399);color:#03130c;font-weight:700;letter-spacing:.14em;text-transform:uppercase;font-size:14px}}
.chip{{padding:8px 16px;{cp};background:rgba(255,255,255,.05);color:#9AA9C7;font-size:13px;box-shadow:inset 0 0 0 1px rgba(110,200,255,.3)}}
.g{{display:grid;grid-template-columns:1fr 1fr;gap:24px}}
.cardw{{filter:drop-shadow(0 0 0 transparent)}}
.card{{background:#0E1526;{cc};padding:24px;box-shadow:inset 0 0 0 1px rgba(255,255,255,.1)}}
h3{{margin:0 0 16px;font-size:20px;color:#4FD8FF}} p{{margin:0 0 12px;color:#9AA9C7}}
.item{{background:#172038;border-radius:6px;padding:12px 16px;margin-bottom:8px;display:flex;justify-content:space-between}}
.badge{{padding:4px 12px;{cp};background:rgba(79,216,255,.15);color:#4FD8FF;font-size:12px}}
.field{{width:100%;padding:12px;border-radius:6px;border:1px solid rgba(255,255,255,.14);background:#070B16;margin-bottom:16px}}
.btn{{display:inline-block;padding:12px 20px;{cp};font-weight:700;margin-right:8px}}
.p{{background:#4FD8FF;color:#03121a}} .gh{{background:rgba(79,216,255,.12);color:#4FD8FF;box-shadow:inset 0 0 0 1px #4FD8FF}}
.fl{{filter:drop-shadow(0 12px 20px rgba(0,0,0,.6));margin-top:16px}}
.menu{{background:#172038;{cf};padding:8px;width:260px}} .menu div{{padding:8px 12px;border-radius:6px;font-size:14px}} .menu .s{{background:rgba(79,216,255,.15);color:#4FD8FF}}
.modal{{background:#172038;{cf};padding:24px}} .modal h3{{color:#E7F0FF;margin-bottom:8px}}
</style><body><div class="tag">{code} — {label}</div>
<div class="top"><span class="on">Bot : ON</span><span class="chip">● Connecté</span><span class="chip">Kael</span></div>
<div class="g"><div class="card"><h3>Terra</h3>
<div class="item"><span>Mine de métal</span><span class="badge">Niv. 24</span></div>
<div class="item"><span>Centrale solaire</span><span class="badge">Niv. 22</span></div>
<p style="margin-top:16px">Nom de la file</p><div class="field">File principale</div>
<span class="btn p">Enregistrer</span><span class="btn gh">Annuler</span></div>
<div class="card"><h3>Surfaces flottantes</h3><p>Menu déroulant</p>
<div class="fl" style="width:260px"><div class="menu"><div class="s">Kael</div><div>Asterion</div></div></div>
<div class="fl"><div class="modal"><h3>Confirmer l'action</h3><p>Lancer le passage maintenant ?</p><span class="btn p">Lancer</span></div></div></div></div></body></html>"""


def main() -> None:
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pg = nav.new_page(viewport={"width": 1100, "height": 600})
        for code in OPTIONS:
            pg.set_content(page(code), wait_until="networkidle")
            pg.evaluate("document.fonts.ready")
            pg.screenshot(path=str(ICI / f"coins-{code}.png"), full_page=True)
        nav.close()


if __name__ == "__main__":
    main()
