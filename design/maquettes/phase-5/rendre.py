"""Maquette phase 5 : arrondis, bordures, profondeur. Génère formes-{A,B,C}.png.
Tempérament B, accent cyan, Space Grotesk 16 px, espacements de 4 px. Usage : LD_LIBRARY_PATH=... python rendre.py"""
from pathlib import Path
from playwright.sync_api import sync_playwright

ICI = Path(__file__).resolve().parent
LIEN = "https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap"
# rayons : champ/badge, bouton, carte ; ombre des surfaces au repos ; ombre des surfaces flottantes (menu, fenêtre)
OPTIONS = {
    "A": ("Bordures seules, rayons 6 / 8 / 12, aucune ombre", 6, 8, 12, "none", "none"),
    "B": ("Bordures + ombre uniquement sur menus et fenêtres, rayons 6 / 8 / 12", 6, 8, 12, "none", "0 12px 32px rgba(0,0,0,.55)"),
    "C": ("Plus arrondi 8 / 12 / 16, bordures + ombres douces partout", 8, 12, 16, "0 8px 24px rgba(0,0,0,.4)", "0 16px 40px rgba(0,0,0,.6)"),
}


def page(code: str) -> str:
    label, rf, rb, rc, ombre, flot = OPTIONS[code]
    return f"""<!doctype html><html lang="fr"><meta charset="utf-8"><link rel="stylesheet" href="{LIEN}"><style>
*{{box-sizing:border-box}} body{{margin:0;width:1100px;padding:24px;background:#070B16;color:#E7F0FF;font:16px/1.5 'Space Grotesk',system-ui,sans-serif}}
.tag{{display:inline-block;padding:4px 12px;border-radius:{rb}px;background:#4FD8FF;color:#03121a;font:700 13px system-ui;margin-bottom:24px}}
.g{{display:grid;grid-template-columns:1fr 1fr;gap:24px}}
.card{{background:#0E1526;border:1px solid rgba(255,255,255,.08);border-radius:{rc}px;padding:24px;box-shadow:{ombre}}}
h3{{margin:0 0 16px;font-size:20px;color:#4FD8FF}} p{{margin:0 0 12px;color:#9AA9C7}}
.item{{background:#172038;border:1px solid rgba(255,255,255,.08);border-radius:{rb}px;padding:12px 16px;margin-bottom:8px;display:flex;justify-content:space-between}}
.badge{{padding:4px 8px;border-radius:{rf}px;background:rgba(79,216,255,.15);color:#4FD8FF;font-size:12px}}
.field{{width:100%;padding:12px;border-radius:{rf}px;border:1px solid rgba(255,255,255,.14);background:#070B16;color:#E7F0FF;margin-bottom:16px}}
.btn{{display:inline-block;padding:12px 16px;border-radius:{rb}px;font-weight:700;margin-right:8px}}
.p{{background:#4FD8FF;color:#03121a}} .gh{{border:1px solid #4FD8FF;color:#4FD8FF}}
.menu{{margin-top:16px;width:260px;background:#172038;border:1px solid rgba(255,255,255,.12);border-radius:{rb}px;padding:8px;box-shadow:{flot}}}
.menu div{{padding:8px 12px;border-radius:{rf}px;font-size:14px}} .menu .on{{background:rgba(79,216,255,.15);color:#4FD8FF}}
.modal{{margin-top:16px;background:#172038;border:1px solid rgba(255,255,255,.12);border-radius:{rc}px;padding:24px;box-shadow:{flot}}}
.modal h3{{color:#E7F0FF;margin-bottom:8px}}
</style><body><div class="tag">{code} — {label}</div>
<div class="g"><div class="card"><h3>Terra</h3>
<div class="item"><span>Mine de métal</span><span class="badge">Niv. 24</span></div>
<div class="item"><span>Centrale solaire</span><span class="badge">Niv. 22</span></div>
<p style="margin-top:16px">Nom de la file</p><div class="field">File principale</div>
<span class="btn p">Enregistrer</span><span class="btn gh">Annuler</span></div>
<div class="card"><h3>Surfaces flottantes</h3><p>Menu déroulant</p>
<div class="menu"><div class="on">Kael</div><div>Asterion</div></div>
<div class="modal"><h3>Confirmer l'action</h3><p>Lancer le passage maintenant ?</p><span class="btn p">Lancer</span></div></div></div></body></html>"""


def main() -> None:
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pg = nav.new_page(viewport={"width": 1100, "height": 600})
        for code in OPTIONS:
            pg.set_content(page(code), wait_until="networkidle")
            pg.evaluate("document.fonts.ready")
            pg.screenshot(path=str(ICI / f"formes-{code}.png"), full_page=True)
        nav.close()


if __name__ == "__main__":
    main()
