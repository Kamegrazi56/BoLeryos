"""Maquette phase 7 : états interactifs (repos, survol, focus, désactivé, chargement, erreur) et durées.
3 signatures de survol/focus. Génère etats-{A,B,C}.png. Usage : LD_LIBRARY_PATH=... python rendre.py"""
import re
from pathlib import Path
from playwright.sync_api import sync_playwright

ICI = Path(__file__).resolve().parent
LIEN = "https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&display=swap"
CUT = "polygon(8px 0,100% 0,100% calc(100% - 8px),calc(100% - 8px) 100%,0 100%,0 8px)"
RING = "drop-shadow(2px 0 0 #fff) drop-shadow(-2px 0 0 #fff) drop-shadow(0 2px 0 #fff) drop-shadow(0 -2px 0 #fff)"  # contour qui suit le coin coupé
ETATS = ["Repos", "Survol", "Focus clavier", "Désactivé", "Chargement", "Erreur"]
OPTIONS = {
    "A": "Survol : halo lumineux cyan · Focus : contour blanc décalé",
    "B": "Survol : remplissage plus clair + léger relief · Focus : contour cyan avec liseré sombre",
    "C": "Survol : balayage de lumière · Focus : contour blanc + halo",
}


def svg(nom: str, t: int = 16) -> str:
    s = re.sub(r"<!--.*?-->", "", (ICI / f"{nom}.svg").read_text(encoding="utf-8"), flags=re.S).strip()
    racine = re.match(r"<svg[^>]*>", s, flags=re.S).group(0)
    s = s.replace(racine, re.sub(r'\s(width|height|class)="[^"]*"', "", racine), 1)
    return s.replace("<svg", f'<svg class="ic" style="width:{t}px;height:{t}px"', 1)


def css(code: str) -> str:
    hover = {"A": ".s-hover{filter:drop-shadow(0 0 8px rgba(79,216,255,.7))}",
             "B": ".s-hover .b.p{background:#7DE6FF!important;transform:translateY(-1px)} .s-hover .b.gh{background:#1B4560!important;transform:translateY(-1px)} .s-hover.fond{filter:drop-shadow(0 4px 6px rgba(0,0,0,.5))}",
             "C": ".s-hover .b::after{content:'';position:absolute;inset:0;background:linear-gradient(100deg,transparent 30%,rgba(255,255,255,.5) 50%,transparent 70%)}"}[code]
    focus = {"A": ".s-focus{filter:%s}" % RING, "B": ".s-focus{filter:%s %s}" % (RING.replace("#fff", "#070B16"), RING.replace("#fff", "#4FD8FF")),
             "C": ".s-focus{filter:%s drop-shadow(0 0 8px rgba(79,216,255,.8))}" % RING}[code]
    return hover + focus


def bouton(etat: str, genre: str) -> str:
    cls = {"Repos": "", "Survol": "s-hover", "Focus clavier": "s-focus", "Désactivé": "s-off", "Chargement": "s-load", "Erreur": "s-err"}[etat]
    contenu = {"Chargement": svg("chargement") + "En cours", "Erreur": svg("alerte") + "Échec"}.get(etat, "Lancer")
    return f'<span class="w {cls}"><span class="b {genre}">{contenu}</span></span>'


def champ(etat: str) -> str:
    cls = {"Survol": "c-hover", "Focus clavier": "c-focus", "Désactivé": "c-off", "Erreur": "c-err"}.get(etat, "")
    if etat == "Chargement":
        return f'<span class="champ c-load">{svg("chargement")}Vérification…</span>'
    txt = "Valeur invalide" if etat == "Erreur" else "File principale"
    return f'<span class="champ {cls}">{txt}</span>'


def page(code: str) -> str:
    entete = "".join(f"<th>{e}</th>" for e in ETATS)
    lignes = [("Bouton principal", lambda e: bouton(e, "p")), ("Bouton secondaire", lambda e: bouton(e, "gh")), ("Champ de saisie", champ)]
    corps = "".join(f"<tr><th class='r'>{n}</th>" + "".join(f"<td>{f(e)}</td>" for e in ETATS) + "</tr>" for n, f in lignes)
    return f"""<!doctype html><html lang="fr"><meta charset="utf-8"><link rel="stylesheet" href="{LIEN}"><style>
*{{box-sizing:border-box}} body{{margin:0;width:1300px;padding:24px;background:#070B16;color:#E7F0FF;font:16px/1.5 'Space Grotesk',system-ui,sans-serif}}
.ic{{display:inline-block;vertical-align:middle;flex:none;stroke-width:1.5}}
.tag{{display:inline-block;padding:4px 12px;border-radius:8px;background:#4FD8FF;color:#03121a;font:700 13px system-ui;margin-bottom:24px}}
table{{border-collapse:separate;border-spacing:0 8px}} th{{color:#9AA9C7;font-weight:500;font-size:13px;text-align:left;padding:0 12px}} th.r{{width:160px;color:#E7F0FF;font-size:14px}} td{{padding:12px}}
.w{{display:inline-block}} .b{{position:relative;overflow:hidden;display:inline-flex;align-items:center;gap:8px;padding:12px 20px;clip-path:{CUT};font-weight:700}}
.b.p{{background:#4FD8FF;color:#03121a}} .b.gh{{background:#10283B;color:#4FD8FF;box-shadow:inset 0 0 0 1px #4FD8FF}}
.s-off{{opacity:.4;cursor:not-allowed}} .s-load .b{{opacity:.85}} .s-load .ic{{animation:t 1s linear infinite}}
.s-err .b{{background:rgba(251,113,133,.15);color:#FB7185;box-shadow:inset 0 0 0 1px #FB7185}}
.champ{{display:inline-flex;align-items:center;gap:8px;width:190px;padding:12px;border-radius:6px;border:1px solid rgba(255,255,255,.14);background:#070B16;color:#E7F0FF}}
.c-hover{{border-color:rgba(79,216,255,.55)}} .c-focus{{border-color:#4FD8FF;box-shadow:0 0 0 3px rgba(79,216,255,.25)}}
.c-off{{opacity:.4;cursor:not-allowed}} .c-err{{border-color:#FB7185;box-shadow:0 0 0 3px rgba(251,113,133,.18);color:#FB7185}} .c-load{{color:#9AA9C7}}
{css(code)}
.regles{{margin-top:24px;color:#9AA9C7;font-size:14px;display:grid;grid-template-columns:1fr 1fr;gap:8px 32px;max-width:900px}} .regles b{{color:#E7F0FF}}
@keyframes t{{to{{transform:rotate(360deg)}}}}
</style><body><div class="tag">{code} — {OPTIONS[code]}</div>
<table><tr><th></th>{entete}</tr>{corps}</table>
<div class="regles"><span><b>120 à 150 ms</b> : survol, case à cocher, bouton</span><span><b>200 à 250 ms</b> : menu, fenêtre, tiroir latéral</span>
<span><b>Désactivé</b> : opacité 40 % + curseur « interdit »</span><span><b>Focus clavier</b> : contour visible, toujours</span></div></body></html>"""


def main() -> None:
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pg = nav.new_page(viewport={"width": 1300, "height": 500})
        for code in OPTIONS:
            pg.set_content(page(code), wait_until="networkidle")
            pg.evaluate("document.fonts.ready")
            pg.screenshot(path=str(ICI / f"etats-{code}.png"), full_page=True, animations="disabled")
        nav.close()


if __name__ == "__main__":
    main()
