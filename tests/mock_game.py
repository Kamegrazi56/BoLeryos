"""Faux jeu qui reproduit la structure observée sur Aleryos (export du 2026-11-01).

Points repris du vrai site : bandeau du haut avec libellés masqués « Planètes/Capteurs/Chat/Favoris » puis le nom
de la planète active, ses coordonnées et les ressources « valeur » puis « LIBELLÉ » ; une carte par bâtiment
(pastille de niveau, titre h3 dans un bloc positionné, lignes ressource/montant, durée, bouton) ; page des
recherches avec « Rechercher » / « Ressources insuffisantes » ; fenêtre « Planètes » listant nom, coordonnées et
stocks ; navigation « Installations » / « Laboratoire » mais aucun bouton vers la page Industrie.
Le serveur garde l'état (planète active, stocks, niveaux) pour que les rechargements de page soient réalistes.
"""

import copy
import re
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from tests.mock_ranking import RANKING
from tests.mock_site import SERVERS_PAGE


def _b(name, level, costs, duration, section="buildings"):
    return {"name": name, "level": level, "costs": costs, "duration": duration, "section": section}


def _buildings():
    return [
        _b("Mine de Fer", 40, {"Fer": 201.765e6, "Cristal": 50.441e6}, "1j 2h"),
        _b("Extracteur de Cristal", 38, {"Fer": 71.739e6, "Cristal": 35.869e6}, "12h 22m"),
        _b("Synthétiseur d'Éther", 34, {"Fer": 66.425e6, "Cristal": 22.142e6}, "2h 14m"),
        _b("Centrale Énergétique", 27, {"Fer": 53.73e6, "Cristal": 21.492e6}, "5m 25s"),
        _b("Centrale à Impulsion", 0, {"Fer": 515, "Cristal": 206, "Éther": 102}, "5.00s"),
        _b("Hangar de Fer", 16, {"Fer": 501.763e6}, "12.75s"),
        _b("Hangar de Cristal", 20, {"Fer": 7.721e9, "Cristal": 6.177e9}, "43.01s"),
        _b("Cuve d'Éther", 18, {"Fer": 1.93e9, "Cristal": 1.544e9, "Éther": 965.086e6}, "17.90s"),
        _b("Usine Robot", 13, {"Fer": 1.206e6, "Cristal": 2.413e6, "Éther": 181.0e3}, "5.00s", "facilities"),
        _b("Chantier Spatial", 10, {"Fer": 160.564e6, "Cristal": 80.282e6, "Éther": 20.071e6}, "12.15s", "facilities"),
        _b("Centre de Recherche", 19, {"Fer": 156.8e3, "Cristal": 313.6e3, "Éther": 62.7e3}, "5.00s", "facilities"),
        _b("Caserne", 18, {"Fer": 200.705e6, "Cristal": 200.705e6}, "1m 33s", "facilities"),
        _b("Institut de Formation", 20, {"Fer": 231.621e6, "Cristal": 154.414e6, "Éther": 15.441e6}, "11.08s", "facilities"),
        _b("Matrice de Coalescence", 11, {"Fer": 753.973e6, "Cristal": 753.973e6, "Éther": 30.159e6}, "12h 6m", "facilities"),
        _b("Tour à Résonance", 12, {"Fer": 361.907e6, "Cristal": 241.271e6, "Éther": 90.477e6}, "1m 14s", "facilities"),
        _b("Terraformeur", 10, {"Fer": 37.699e6, "Cristal": 75.397e6, "Éther": 37.699e6}, "5.00s", "facilities"),
    ]


def _prod_items():
    """Éléments de production d'une planète : population (par onglet), appareils, défenses, composants, vaisseaux."""
    def it(section, name, costs, owned=0, tab=""):
        return {"section": section, "tab": tab, "name": name, "costs": costs, "owned": owned, "queue": 0}

    rempart = {"Fer": 2616, "Cristal": 5233, "Éther": 218}
    items = [
        it("population", "Rempart de Fer", rempart, 3182, "Assaut"),
        it("population", "Spectre du Rift", {"Fer": 4361, "Cristal": 2616, "Éther": 218}, 999, "Assaut"),
        it("population", "Surchargeur Plasmique", {"Fer": 8623, "Cristal": 3880, "Éther": 1034}, 0, "Assaut"),
        it("population", "Faucheur Cinétique", {"Fer": 3449, "Cristal": 2585, "Éther": 215}, 0, "Assaut"),
        it("population", "Pilote", {"Fer": 1000, "Cristal": 1000}, 10, "Logistique"),
        it("population", "Technicien", {"Fer": 500, "Cristal": 500, "Éther": 50}, 21331, "Logistique"),
        it("population", "Informaticien", {"Fer": 431, "Cristal": 862}, 0, "Logistique"),
        it("population", "Scientifique", {"Fer": 172, "Cristal": 258}, 0, "Administration"),
        it("population", "Ingénieur", {"Fer": 258, "Cristal": 86, "Éther": 86}, 0, "Administration"),
        it("population", "Mineur", {"Fer": 300, "Cristal": 200}, 5, "Administration"),
        it("specialized", "Sonde Spatiale", {"Cristal": 872, "Éther": 43}, 3987),
        it("specialized", "Drone Terrestre", {"Fer": 436, "Cristal": 436}, 10382),
        it("specialized", "Grand Transporteur", {"Fer": 5233, "Cristal": 5233, "Éther": 872}, 9000),
        it("specialized", "Navette de forage", {"Fer": 100}, 2),  # Coût et stock fictifs.
        it("defense", "Sentinelle de Rempart", {"Fer": 2093, "Cristal": 251}, 19962),
        it("defense", "Faisceau de Verrouillage", {"Fer": 4186, "Cristal": 3349}, 436),
        it("defense", "Éclateur Ionique", {"Fer": 10047, "Cristal": 8373, "Éther": 418}, 8694),
        it("component", "Chasseur", {"Fer": 431, "Cristal": 86, "Éther": 43}, 0, "Infrastructures"),
        it("component", "Destroyer", {"Fer": 475145, "Cristal": 103668, "Éther": 70839}, 50, "Infrastructures"),
        it("component", "Canon laser", {"Fer": 431, "Cristal": 86, "Éther": 0}, 100, "Armement"),
        it("component", "Coque des Monarques", {"Fer": 1727, "Cristal": 431, "Éther": 431}, 0, "Blindages"),
        it("component", "Réacteur antimatière", {"Fer": 38875, "Cristal": 17278, "Éther": 25917}, 100, "Propulsion"),
        it("ship", "Anode", {"Fer": 410152, "Cristal": 100311, "Éther": 95959}, 47, "Militaire"),
        it("ship", "Plasmatique", {"Fer": 1.5e9, "Cristal": 1e6, "Éther": 1e6}, 0, "Militaire"),
        it("ship", "Transpo civil cuir", {"Fer": 406248, "Cristal": 99357, "Éther": 95046}, 0, "Civil"),
    ]
    return items


def _movement(kind, origin, destination, arrival="06:56:16", countdown="01:20:00"):
    return {"type": kind, "arrival": arrival, "countdown": countdown,
            "origin": dict(zip(("planet", "coords", "player"), origin)), "destination": dict(zip(("planet", "coords", "player"), destination))}


def _exp_units(index: int) -> dict:
    """Unités disponibles pour l'exploration sur chaque planète (Strate, index 2, n'a presque rien)."""
    rich = index < 2
    return {
        "PILLARS": {"Soldat": 2507458 if rich else 10, "Rempart de Fer": 968163 if rich else 100, "Spectre du Rift": 0,
                    "Surchargeur Plasmique": 0, "Faucheur Cinétique": 1380303 if rich else 0, "Grand Transporteur": 43025 if rich else 0,
                    "Petit Transporteur": 0 if rich else 50},  # Strate : 50 petits transporteurs (50 × 1e6 m³ sur le faux jeu), de quoi faire partir tout son Fer
        "FLEET": {"Testo Civil Transpo Destroy Def": 43 if rich else 0, ">Lentus": 2},
        # Fouille (relevé du vrai jeu) : unités d'assaut, Scientifiques et Mineurs
        "EXCAVATION": {"Soldat": 17827181 if rich else 10, "Rempart de Fer": 968163 if rich else 0, "Spectre du Rift": 0,
                       "Surchargeur Plasmique": 0, "Faucheur Cinétique": 0, "Scientifique": 1185896 if rich else 0, "Mineur": 1686319 if rich else 0},
    }


def initial_state():
    stocks = [
        {"Fer": 58.0e6, "Cristal": 22.36e6, "Éther": 19.8e6},
        {"Fer": 4.121e9, "Cristal": 3.201e9, "Éther": 942.839e6},
        {"Fer": 7.3e6, "Cristal": 27.1e6, "Éther": 21.9e6},
    ]
    planets = [
        ("8-50-Concorde", "Z25 95 16", 11014), ("6-79-Egide", "M69 38 06", 8485), ("9-169-Strate", "R59 75 43", 4000),
    ]
    return {
        "active": 0,
        "close_on_select": True,
        "route_names": False,  # vrai : la page Opérations affiche un mouvement de flotte qui cite les planètes (nom + adresse), comme Kael le 02/12
        "no_debit": False,
        "no_caps": False,  # vrai : la liste des planètes n'affiche pas les capacités des hangars (« N cap. »)
        "slow_build": False,  # vaisseaux et composants : l'effectif n'augmente qu'à la fin de la fabrication
        "popup_after_click": False,
        "long_warning": False,  # vrai : encart « Production longue » dans la page (comme le vrai jeu) ; « native » : confirm() du navigateur
        "require_auth": False,  # vrai : connexion → choix de l'univers → partie, avec session qui peut expirer
        "logged_in": False,
        "login_attempts": 0,
        "actions": [],
        "research_busy": False,
        # Exploration (relevé du vrai jeu, 2026-11-07) : compteurs communs au compte, modèles par moyen, unités par planète
        # `cap` et `weights` ([poids, fret] d'UNE unité) : « Plafond de gains par exploration » et « Gain potentiel » (relevé Kael du 10/12 :
        # Soldat, Petit et Grand Transporteur ; les autres unités Piliers sont des valeurs d'essai) ; gain = min(2 × poids, plafond).
        # Les 2 explorations actives au départ sont des cartes du panneau sans origine connue (vers une brèche d'aucune planète)
        "exp": {"daily": 3, "daily_max": 46, "active": 2, "active_max": 10, "no_effect": False, "cap": 919262,
                "away_cards": [{"target": "A01 01 01", "units": 10, "composition": {"Soldat": 10}}] * 2,
                "weights": {"Soldat": [7, 0], "Rempart de Fer": [20, 0], "Spectre du Rift": [30, 0], "Surchargeur Plasmique": [40, 0],
                            "Faucheur Cinétique": [50, 0], "Grand Transporteur": [13000, 123000], "Petit Transporteur": [4500, 24600]},
                "models": {
            "PILLARS": [{"name": "Expe", "units": {"Rempart de Fer": 1500, "Grand Transporteur": 200}},
                        {"name": "300k-5k", "units": {"Soldat": 300000, "Grand Transporteur": 5000}}],
            "FLEET": [{"name": "Planète minière", "units": {"Testo Civil Transpo Destroy Def": 5}}]}},
        # Carte continue : positions réelles (unités de carte) des planètes et des brèches ; Strate n'a aucune brèche proche
        "map": {"api": True, "positions": {"Z25 95 16": [0, 0], "M69 38 06": [11570, 1544], "R59 75 43": [-60000, 40000]},
                "breaches": [["Z26 10 20", 520, 90], ["Z25 60 80", -300, 250], ["M79 50 37", 11629, 2112], ["M69 99 99", 12900, 1600]],
                # Emplacements libres (Fouille possible) : M58 80 21 est le plus proche d'Egide (relevé du vrai jeu)
                "free": [["M68 75 95", 11234, 1931], ["M58 80 21", 11260, 1171], ["Z25 70 30", 200, -150], ["Z25 99 01", 700, 400]],
                # Planètes d'Errants autour d'Egide (mêmes adresses que la liste de la Galaxie) : Torek est la plus proche mais
                # son Drone est grisé (hors du ratio ×2), Bryn a ses piliers fermés, Kairo est la première piratable.
                "errants": [["M97 50 19", "Torek-Veine-165 2", 11575, 1540], ["M69 37 24", "Bryn-Socle-176 3", 11560, 1552],
                            ["M69 34 68", "Kairo-Vigie-378 7", 11600, 1600], ["M69 41 02", "Lyra-Voile-12 1", 11700, 1700]]},
        # Forages : planètes minières (adresse, ressource, position) et forages du joueur (origine, site, phase, fin)
        "mining": {"mines": [["M68 18 22", "fer", 11500, 1600], ["M78 16 44", "fer", 11650, 1650], ["M70 00 01", "cristal", 11600, 1500],
                             ["Z25 50 50", "ether", 100, 100]],
                   "active": [], "no_effect": False, "drills": {"foreuse": 5, "navette": 0}},
        # Piratage : Naël Soryn (occupé ou non), piratage en cours (cible, fin), clic sans effet
        "hack": {"busy": False, "active": None, "no_effect": False},
        # Bonus d'activité : bouton présent seulement quand un gain est disponible (vrai jeu, 07/11)
        "bonus": False,
        "account": {"points": 1234567, "rank": 31, "players": 886, "leader_points": 9876543},
        # Recyclage des ruines (événement « Ruée de Ruines ») : désactivé par défaut, réglé par les tests (`/api/_ruins`)
        "ruins_on": False, "errant_rows": [], "errant_expire": False, "ruins": [], "recyclers": {}, "recycle_travel": {}, "recycle_blocked": False, "wave_popup": None,
        # Fonderie (événement « Fonderies Khar'Zul ») : attaques groupées affichées dans Opérations (`/api/_foundry`)
        "foundry": None,
        "ruins_rules": {"per_wave": 12, "cadence": "180–260 min", "ceiling": 40, "display": "30–40 min"},
        # Missions (onglet Missions) : objectif atteint = bouton « Récupérer » ; une quête récupérable que le bot ne touche pas
        "missions": [{"name": "Connexion quotidienne", "progress": 1, "goal": 1, "claimed": False, "reward": "+5 Astrium, +5 XP"},
                     {"name": "Réaliser 2 Fouilles", "progress": 2, "goal": 2, "claimed": False, "reward": "+5 Astrium, +5 XP"},
                     {"name": "Réaliser 3 attaques", "progress": 0, "goal": 3, "claimed": False, "reward": "+5 Astrium, +5 XP"},
                     {"name": "Cumuler 5 jours de connexion", "progress": 5, "goal": 5, "claimed": True, "reward": "+15 XP"}],
        "quests": [{"name": "Quête d'essai", "progress": 1, "goal": 1, "claimed": False, "reward": "+1 XP"}],
        # Quêtes quotidiennes (structure du code public du jeu, 11/12/2026) : None = ancien onglet d'essai ; sinon
        # {"accepted", "rerolls", "cards": [{"title", "status", "progress", "goal"}], "pool": [titres des cartes tirées à l'actualisation]}
        "daily": None,
        # Alliance › Techs : jetons (6 au plus) et technologies ; une seule est la priorité de dons (vrai jeu, 08/11)
        "alliance": {"tokens": 5, "max": 6, "priority": "Forge du Bastion", "no_effect": False, "leader": True,
                     "techs": [{"name": "Forge du Bastion", "progress": 47, "need": 300},
                               {"name": "Canalisation Éthérique", "progress": 0, "need": 180},
                               {"name": "Veines Profondes", "progress": 0, "need": 0}]},
        # Fouilles : plafond personnel, Fouilles en cours (origine, site, durée, fin), Mira Venn, autres missions actives
        "runtime_events": [],  # évènements du jeu (mémoire de l'onglet, voir crochet /api/_runtime_events)
        "exc": {"max": 6, "active": [], "mira_busy": False, "other_missions": 0, "no_effect": False, "rt_rate": 0.1, "mira_cut": 0.0},
        # Piliers (fenêtre « Gérer les Piliers », vrai jeu 10/11) : planète → {"closed", "pending": {"to", "end"} | None} ;
        # absente = Piliers actifs. no_effect : le clic de confirmation ne fait rien.
        "pillars": {}, "pillar_no_effect": False, "pillar_static_cap": False,
        # Missions actives (commun au compte, en-tête d'Opérations) : Fouilles + Piratage + Forages + explorations actives
        # + autres missions ; maximum du compte.
        "missions_max": 29,
        # Retour d'une flotte (fenêtre supposée, NON relevée sur le vrai jeu) : « elapsed » = durée de retour égale au vol déjà
        # fait ; « constant » = durée fixe `return_seconds` ; no_effect : la confirmation ne fait rien.
        "recall": {"mode": "elapsed", "return_seconds": 600, "no_effect": False, "no_confirm": False, "stay_open": False},
        # Capteurs interstellaires : un déploiement du joueur, comme dans l'export (aucune attaque au départ)
        "movements": [_movement("Déploiement", ("6-79-Egide", "M69 38 06", "KameGrazi"), ("8-50-Concorde", "Z25 95 16", "KameGrazi"))],
        # Liste de la Galaxie autour de la planète active (structure de l'export du 2026-11-03)
        "galaxy": [
            {"player": "KameGrazi", "tag": "REPCO", "planet": "6-79-Egide", "coords": "M69 38 06", "actions": []},
            # Errants : ressources du rapport de drone, piliers fermés, Drone grisé (hors du ratio ×2)
            {"player": "Kairo-Vigie-378", "tag": "AI", "planet": "Kairo-Vigie-378 7", "coords": "M69 34 68", "actions": ["Flotte", "Piliers", "Sonde", "Drone"],
             "spy": {"Fer": 2147794, "Cristal": 900000, "Éther": 300000}},
            {"player": "Bryn-Socle-176", "tag": "AI", "planet": "Bryn-Socle-176 3", "coords": "M69 37 24", "actions": ["Flotte", "Piliers", "Sonde", "Drone"],
             "closed": True},
            {"player": "Lyra-Voile-12", "tag": "AI", "planet": "Lyra-Voile-12 1", "coords": "M69 41 02", "actions": ["Flotte", "Piliers", "Sonde", "Drone"],
             "spy": {"Fer": 1200, "Cristal": 800, "Éther": 50}},
            {"player": "Splif", "tag": "REPCO", "planet": "F5", "coords": "M69 06 25", "actions": ["Flotte", "Piliers", "Sonde", "Drone"]},
            {"player": "Hades33", "tag": "", "planet": "Gaia - M", "coords": "M69 99 83", "actions": ["Flotte", "Piliers", "Sonde", "Drone"]},
            {"player": "Torek-Veine-165", "tag": "AI", "planet": "Torek-Veine-165 2", "coords": "M97 50 19", "actions": ["Flotte", "Piliers", "Sonde", "Drone"],
             "spy": {"Fer": 9e9, "Cristal": 9e9, "Éther": 9e9}, "drone_off": True},
            {"mining": True, "planet": "Planete miniere", "coords": "M69 40 68", "actions": ["Miner", "Sonde"]},
        ],
        "empire_reversed": False,  # Empire › Inventaire : colonnes des planètes dans l'ordre inverse (le joueur peut les réordonner)
        "ship_mode": "assemblages",  # mode de production affiché sur les cartes de vaisseaux (« Construction » à choisir)
        "planets": [
            {"name": n, "coords": c, "energy": e, "stocks": copy.deepcopy(s), "caps": {"Fer": 1e12, "Cristal": 1e12, "Éther": 1e12}, "busy": False, "buildings": _buildings(), "prod": _prod_items(),
             "units": _exp_units(i)}
            for i, ((n, c, e), s) in enumerate(zip(planets, stocks))
        ],
        # Laboratoire : onglets Civil / Militaire ; coûts réglés pour que seule la planète Egide (index 1) ou Concorde (index 0) puisse payer
        "tech": [
            {"name": "Ordinateur Quantique", "tab": "Civil", "level": 21, "costs": {"Fer": 900e6, "Cristal": 1.6e9, "Éther": 600e6}, "duration": "10 h 43 min"},
            {"name": "Technologie Énergie", "tab": "Civil", "level": 20, "costs": {"Fer": 10e6, "Cristal": 5e6, "Éther": 2e6}, "duration": "5 h 21 min"},
            {"name": "Efficience Éthérique", "tab": "Civil", "level": 20, "costs": {}, "duration": "", "locked": "Centre de Recherche Niv. 99"},
            {"name": "Technologie laser", "tab": "Militaire", "level": 24, "costs": {"Fer": 2.6e9, "Cristal": 1.3e9}, "duration": "4 j 18 h"},
            {"name": "Technologie ionique", "tab": "Militaire", "level": 22, "costs": {"Fer": 3.2e9, "Cristal": 978e6, "Éther": 326e6}, "duration": "1 j 10 h"},
            {"name": "Technologie d’espionnage", "tab": "Militaire", "level": 26, "costs": {"Fer": 10.4e9, "Cristal": 52e9, "Éther": 10.4e9}, "duration": "19 j 1 h"},
        ],
    }


LOGIN_PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>Aleryos</title></head><body>
<div id="cookies"><button type="button" id="refuse">TOUT REFUSER</button></div>
<main><form id="f"><input type="email" name="email" placeholder="Adresse e-mail"><input type="password" name="password" placeholder="Mot de passe">
<button type="submit">Se connecter</button></form><p id="err" role="alert" hidden></p></main>
<script>
document.getElementById('refuse').onclick = () => document.getElementById('cookies').remove();
document.getElementById('f').onsubmit = async (e) => {
  e.preventDefault();
  const r = await fetch('/api/login', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({password: e.target.password.value})});
  if (r.ok) { location.href = '/servers'; return; }
  const err = document.getElementById('err'); err.hidden = false; err.textContent = 'Identifiants invalides.';
};
</script></body></html>"""

# Page de choix de l'univers : le bouton « Reprendre la partie » mène à la partie.
SERVERS = SERVERS_PAGE.replace("/servers/asterion", "/game/asterion/buildings")

PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>Mock jeu</title>
<style>.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap}
button{min-width:36px;min-height:28px;margin:2px}.card{border:1px solid #888;margin:6px;padding:6px;width:300px}
.top{position:relative;height:40px}.abs{position:absolute;bottom:2px;left:4px}.badge{float:right}</style></head>
<body><div id="cookies"><button type="button" id="refuse">TOUT REFUSER</button></div><div id="root"></div>
""" + RANKING + """
<script>
let state = null, overlayOpen = false, navOpen = false;
// Onglet lent : pendant un instant après un clic d'onglet, la page affiche encore l'ancien onglet (même si elle se redessine).
let staleSec = null, staleUntil = 0;
const sec = () => (Date.now() < staleUntil ? staleSec : location.pathname.split('/').pop());
const big = (v) => v >= 1e9 ? (v/1e9).toFixed(3).replace('.', ',') + ' G' : v >= 1e6 ? (v/1e6).toFixed(3).replace('.', ',') + ' M' : String(Math.round(v));
const md = (v) => v >= 1e9 ? (v/1e9).toFixed(1).replace('.', ',') + ' Md' : (v/1e6).toFixed(1).replace('.', ',') + ' M';
const cost = (v) => v >= 1e9 ? (v/1e9).toFixed(3) + 'G' : v >= 1e6 ? (v/1e6).toFixed(3) + 'M' : v >= 1e3 ? (v/1e3).toFixed(1) + 'k' : String(v);
const int = (v) => String(v).replace(/\\B(?=(\\d{3})+(?!\\d))/g, ' ');
const afford = (p, it, busy) => !busy && Object.entries(it.costs).every(([k, v]) => p.stocks[k] >= v);
function techCard(p, it, busy) {
  if (it.locked) return `<div class="card"><div><span>Niveau</span><span>${it.level}</span></div><h3>${it.name}</h3><div><span>VERROUILLÉ</span></div><div><span>Prérequis structurels</span><a href="#">${it.locked}</a></div></div>`;
  const ok = afford(p, it, busy);
  const costs = Object.entries(it.costs).map(([k, v]) => {
    const warning = p.stocks[k] < v ? '<span class="sr-only">Ressources insuffisantes</span>' : '';
    return `<div><dt><span class="sr-only">${k}</span></dt><dd>${warning}<span>${cost(v)}</span></dd></div>`;
  }).join('');
  return `<div class="card"><div><span>Niveau</span><span>${it.level}</span></div><button type="button" aria-label="Informations"><svg width="8" height="8"></svg></button><h3>${it.name}</h3>`
    + `<dl>${costs}</dl><div><span>Temps de recherche</span><span>${it.duration}</span></div>`
    + `<button class="act" data-name="${it.name}" data-kind="tech" ${ok ? '' : 'disabled'}>${ok ? 'Rechercher' : 'Ressources insuffisantes'}</button></div>`;
}
const two2 = (n) => String(n).padStart(2, '0');
const clockText = (d) => `${two2(d.getHours())}:${two2(d.getMinutes())}:${two2(d.getSeconds())}`;
// Vrai jeu (03/12) : bloc « Construction · nom · Niv. N · durée · (heure de fin) » puis « FILE D'ATTENTE » + « (heure de fin) » ;
// l'heure est celle de l'horloge d'en-tête (même fuseau). Absent quand rien n'est en cours.
function queueBanner(kind, p) {
  const end = kind === 'tech' ? state.research_end : p.queue_end;
  const item = kind === 'tech' ? state.tech.find((t) => t.pending) : p.buildings.find((b) => b.pending);
  if (!end || !item || end * 1000 <= Date.now()) return '';
  const at = `(${clockText(new Date(end * 1000))})`;
  const left = Math.max(1, Math.round(end - Date.now() / 1000));
  const dur = left >= 3600 ? `${Math.floor(left / 3600)}h ${Math.floor(left % 3600 / 60)}m` : `${Math.floor(left / 60)}m ${left % 60}s`;
  return `<div class="queue"><span>${kind === 'tech' ? 'Recherche' : 'Construction'}</span><span>${item.name}</span><span>Niv. ${item.level + 1}</span><span>${dur}</span><span>${at}</span><div>FILE D’ATTENTE</div><span>${at}</span></div>`;
}
function card(p, it, kind, busy) {
  const ok = afford(p, it, busy);
  // hide_upgrade : planète sans aucun bouton « Améliorer » (vrai jeu, ex. construction en cours)
  const label = kind === 'tech' ? (ok ? 'Rechercher' : 'Ressources insuffisantes') : (p.hide_upgrade ? 'En construction' : 'Améliorer');
  // Vrai jeu (23/11) : la ressource qui manque porte le texte « Ressources insuffisantes » entre son nom et sa valeur.
  const lack = (k, v) => kind !== 'tech' && !ok && p.stocks[k] < v ? '<span>Ressources insuffisantes</span>' : '';
  const costs = Object.entries(it.costs).map(([k, v]) => `<div><span>${k}</span>${lack(k, v)}<span>${cost(v)}</span></div>`).join('');
  const dur = kind === 'tech' ? '<div><span>Temps de recherche</span></div>' : `<div><span>Durée</span><span>${it.duration}</span></div>`;
  return `<div class="card"><div class="top"><div class="badge"><span>${it.level}</span></div><div class="abs"><h3>${it.name}</h3></div></div>`
    + `<div class="body">${costs}${dur}<button class="act" data-name="${it.name}" data-kind="${kind}" ${ok ? '' : 'disabled'}>${label}</button></div></div>`;
}
const kfmt = (v) => v >= 1e9 ? (v / 1e9).toFixed(3).replace('.', ',') + ' G' : v >= 1e6 ? (v / 1e6).toFixed(3).replace('.', ',') + ' M' : v >= 1000 ? (v / 1000).toFixed(3).replace('.', ',') + ' K' : String(Math.round(v));
const ui = {tab: 'Assaut', ship: 'Assemblages', way: 'Piliers', mission: 'ATTAQUE', techTab: 'Civil', zoom: 1, dx: 0, dy: 0, windowRows: [], modelsOpen: false,
            zoomLevel: 4.64, listShown: 25, toasts: [], report: null, freeRows: [], allyTab: 'vue', allyMsg: null, missionTab: 'missions', missionMsg: null,
            empireTab: 'dash', form: {target: '', units: {}, cargo: {}, copies: '1', duration: '1', hours: 6, mira: false, foreuse: '1', navette: '', mineur: ''}};
(() => { const q = new URLSearchParams(location.search); if (q.get('mission')) ui.mission = q.get('mission'); if (q.get('method')) ui.way = q.get('method') === 'FLEET' ? 'Flotte' : 'Piliers'; })();
const CK = {Fer: 'F', Cristal: 'C', 'Éther': 'E'};
// cost_labels : vrai jeu du 21/11, le coût s'affiche « Fer » puis « 899 » (deux textes) au lieu de « F: 899 »
const costLeaves = (c) => Object.entries(c).map(([k, v]) => (state.cost_labels ? `<span>${k}</span><span>${kfmt(v)}</span>` : `<span>${CK[k]}: ${kfmt(v)}</span>`)).join('');
function prodCard(it, verb) {
  const short = it.name === 'Faisceau de Verrouillage' ? 'Faisceau de Verrou' : it.name;
  return `<div class="card"><div class="badge"><span>${int(it.owned)}</span></div><h3>${it.name}</h3><div><span>ATQ</span><span>14</span></div>`
    + `<div>${costLeaves(it.costs)}</div><div><span>1.00s</span></div><div class="ctl"><input type="number" placeholder="Qté" aria-label="Quantité pour ${short}">`
    + `<button type="button" data-max="1" aria-label="Quantité maximale pour ${short}">MAX</button>`
    + `<button type="button" class="prod" data-section="${it.section}" data-name="${it.name}" aria-label="${verb} ${short}"${it.section === 'specialized' ? ' disabled' : ''}>${verb}</button></div></div>`;
}
function prodMain(p, s) {
  const items = (section) => p.prod.filter((i) => i.section === section);
  if (s === 'staff') {
    const queue = p.prod.filter((i) => i.queue > 0).map((i) => `<div><span>${i.name}</span><span>x${i.queue}</span></div>`).join('');
    const tabs = ['Assaut', 'Logistique', 'Administration', 'Hôpital'].map((t) => `<button role="tab" class="tab" data-tab="${t}">${t}</button>`).join('');
    const cards = items('population').filter((i) => i.tab === ui.tab).map((i) => prodCard(i, 'Recruter')).join('');
    return '<h2>Population</h2><div>' + tabs + '</div><div><div data-testid="queue-operation-units"><span>Production d’unités</span></div>' + queue + '</div>'
      + '<div data-testid="population-grid"><div class="card"><div class="badge"><span>2 507 383</span></div><h3>Soldat</h3></div>' + cards + '</div>';
  }
  if (s === 'specialized') {
    // Vrai jeu (Kael 06/12) : une carte de transporteur porte « FRET » puis la soute d'UNE unité ; les autres cartes n'en ont pas.
    const fret = (n) => CAPACITY[n] && /Transporteur/.test(n) ? `<div><span class="sr-only">Fret</span><span>FRET</span><span>${int(CAPACITY[n])}</span></div>` : '';
    const lines = items('specialized');
    const petit = lines.some((i) => i.name === 'Petit Transporteur') ? '' : `<div class="card"><h3>Petit Transporteur</h3>${fret('Petit Transporteur')}</div>`;
    // File de production (vrai jeu, Kael 06/12 et code public 18/12) : liste « Appareils spécialisés », un lot par ligne.
    const queue = lines.filter((i) => i.queue > 0).map((i) => `<div role="listitem"><div data-testid="queue-operation-construction">Construction</div><div><span>${i.name}</span><span>x${i.queue}</span></div><span>1 min</span></div>`).join('');
    return '<h2>Appareils spécialisés</h2><div role="list" aria-label="Appareils spécialisés">' + queue + '</div><div data-testid="special-unit-grid"><div class="card"><h3>Résonateur de Trame (RT)</h3><span>Flux</span><span>3 987</span></div>'
      + lines.map((i) => prodCard(i, 'Lancer').replace('</h3>', '</h3>' + fret(i.name))).join('') + petit + '</div>';
  }
  if (s === 'defense') {
    return '<h2>DÉFENSE</h2><div data-testid="defense-grid"><div class="card"><h3>Iris des Piliers</h3><button type="button">Activer +1</button></div>'
      + items('defense').map((i) => prodCard(i, 'Lancer')).join('') + '</div>';
  }
  const tabs = ['Assemblages', 'Réparation', 'Composants', 'Modèle', 'Recyclage'].map((t) => `<button type="button" role="tab" class="stab" data-stab="${t}">${t}</button>`).join('');
  if (ui.ship === 'Composants') {
    const rows = items('component').map((i) => `<div class="crow"><div><span title="${i.name}">${i.name}</span><span>×${int(i.owned)}</span></div>`
      + `<div><span title="Capacité de fret">400</span><span title="Unités logistiques">1 UL</span></div>`
      + `<div><div>${costLeaves(i.costs)}</div><span>1,00 s<svg width="8" height="8"></svg></span></div>`
      + `<div><input type="number" placeholder="Qté"><button type="button" data-max="1">MAX</button>`
      + `<button type="button" class="prod" title="Produire" data-section="component" data-name="${i.name}"><svg width="8" height="8"></svg></button></div></div>`).join('');
    return '<h2>Chantier spatial</h2><div>' + tabs + '</div><h3>Gestion des stocks</h3><div>' + rows + '</div>';
  }
  if (ui.ship !== 'Assemblages') return '<h2>Chantier spatial</h2><div>' + tabs + '</div><p>Aucun vaisseau endommagé à réparer</p>';
  const cost = (c) => Object.entries(c).map(([k, v]) => `<span aria-label="${k.toUpperCase()} : ${kfmt(v)}">${kfmt(v)}<img alt=""></span>`).join('');
  const models = state.exp.fleet_models ? Object.entries(state.exp.fleet_models).map(([name, model]) =>
    ({name, tab: model.kind, owned: p.units.FLEET[name] || 0, costs: {}})) : items('ship');
  const ships = models.map((i) => `<article><div><button type="button"><span class="truncate">${i.name}</span><span>En service : ${i.owned}<svg width="8" height="8"></svg></span><span>${i.tab}</span></button></div>`
    + `<div><span>Actif</span></div><section><div><button type="button" class="mode" aria-pressed="${state.ship_mode === 'construction'}" data-mode="construction">Construction</button>`
    + `<button type="button" class="mode" aria-pressed="${state.ship_mode === 'assemblages'}" data-mode="assemblages">Assemblages</button></div>`
    + (state.ship_mode === 'construction' ? `<div>${cost(i.costs)}</div>` : '<div><b>Composants insuffisants</b></div>')
    + `<div><button type="button" aria-label="Qté -">-</button><input type="number" placeholder="1" aria-label="Qté"><button type="button" aria-label="Qté +">+</button>`
    + `<button type="button" data-max="1">MAX</button><span>1,00 s<svg width="8" height="8"></svg></span>`
    + `<button type="button" class="prod" data-section="ship" data-name="${i.name}">${state.ship_mode === 'construction' ? 'Lancer' : 'Composants insuffisants'}</button></div></section></article>`).join('');
  return '<h2>Chantier spatial</h2><h3>Actifs — Militaire : 6 · Civil : 3 · Total : 9/11</h3><div>' + tabs + '</div><div>' + ships + '</div>';
}
function galaxyMain() {
  const shown = state.galaxy.slice(0, ui.listShown);
  const rows = shown.map((r) => {
    const actions = r.actions.map((a) => a === 'Drone'
      ? `<button type="button" aria-label="Drone" class="drone" data-c="${r.coords}" ${r.drone_off ? 'disabled' : ''}></button>`
      : `<button type="button" aria-label="${a}"></button>`).join('');
    if (r.mining) return `<div class="continuous-inspector__list-row"><button type="button">${r.planet} ${r.coords}</button>${actions}</div>`;
    const who = r.tag ? `${r.player} [${r.tag}]` : r.player;
    // avatar comme sur le vrai jeu : la faction d'un Errant est au début du nom de l'image (Noctes par défaut, null = pas d'image)
    const faction = r.faction === undefined ? (r.tag === 'AI' ? 'noctes' : null) : r.faction;
    const avatar = faction ? `<img class="player-avatar__portrait" src="/assets/thumbs/${faction}-01-executeur-48.webp?v=1" alt="Avatar de ${r.player}">` : '';
    return `<div class="continuous-inspector__list-row"><button type="button">${avatar}</button><button type="button">${who}</button><button type="button">${r.planet} · ${r.coords}</button>${actions}</div>`;
  }).join('');
  const breaches = ui.windowRows.map((a) => `<div class="continuous-inspector__list-row"><button type="button">Brèches${a}</button><button type="button" aria-label="Flotte"></button><button type="button" aria-label="Piliers"></button></div>`).join('');
  const zoom = '<div><button type="button" class="zoom" data-z="-1" aria-label="Zoomer">+</button><button type="button" class="zoom" data-z="1" aria-label="Dézoomer">-</button>'
    + '<button type="button" class="zoom" data-z="0" aria-label="Recentrer la carte">o</button>'
    + `<input type="range" id="zoom-level" aria-label="Niveau de zoom" min="0" max="6" step="0.01" value="${ui.zoomLevel}"></div>`;
  const free = ui.freeRows.map((a) => `<div class="continuous-inspector__list-row"><button type="button">Planètes libres${a}</button><button type="button" aria-label="Coloniser"></button><button type="button" aria-label="Fouille"></button></div>`).join('');
  const more = state.galaxy.length > ui.listShown ? '<button type="button" id="more">Afficher la suite</button>' : '';
  const toast = ui.toasts.length ? `<div class="toasts">${ui.toasts.map((t) => `<div>${t.text}</div>`).join('')}</div>` : '';
  const rep = ui.report;
  const report = rep ? `<div role="dialog" aria-label="Espionnage"><div><span>Rapport de drone : ${rep.planet}</span>`
    + '<button type="button" id="rclose" aria-label="Fermer le message">x</button><button type="button" id="rdel" aria-label="Supprimer le message">d</button></div>'
    + '<dl class="message-report-resources">' + Object.values(rep.resources).map((v) => `<div><dt><img alt=""></dt><dd>${int(v)}</dd></div>`).join('') + '</dl></div>' : '';  // vrai jeu : l'étiquette est une icône
  return '<main class="continuous-map" tabindex="0"><h2>Galaxie</h2></main><input aria-label="Recherche de destination">' + zoom + `<section class="continuous-inspector__list" ${ui.paged ? 'style="overflow-y:auto;height:60px"' : ''}>` + rows + breaches + free + more + '</section>' + toast + report + ruinPanel() + mailModal();
}
// Opérations › Exploration : cible, modèles, unités, copies, durée, lancement (structure du vrai jeu).
const METHOD = () => (ui.way === 'Flotte' ? 'FLEET' : 'PILLARS');
const fmtTarget = (v) => { const c = v.replace(/\\s+/g, '').toUpperCase(); return /^[A-Z]\\d{6}$/.test(c) ? `${c.slice(0, 3)} ${c.slice(3, 5)} ${c.slice(5)}` : v; };
// « Missions en cours » de l'exploration : une carte par exploration active (structure supposée, calquée sur Piratage).
function expCards() {
  const now = Date.now() / 1000;
  return (state.exp.missions || []).filter((m) => !state.exp.hide_missions).map((m) => {
    const left = Math.max(0, Math.round(m.end - now)), d = new Date(m.end * 1000);
    return `<div class="mcard"><div><span>Exploration</span><span>${m.units} U</span></div>`
      + `<div><span>Arrivée : ${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}</span><span>${two(Math.floor(left / 3600))}:${two(Math.floor(left % 3600 / 60))}:${two(left % 60)}</span></div>`
      + `<div><span>Origine</span><span>${m.origin}</span><span>${m.origin_coords}</span><span>KameGrazi</span></div>`
      + `<div><span>Destination</span><span>Brèche</span><span>${m.target}</span></div></div>`;
  }).join('');
}
// Le radar Opérations donne la planète de départ et dévoile le manifeste au clic sur son bouton.
function expAwayCards() {
  return (state.exp.away_cards || []).map((m) => {
    const comp = Object.entries(m.composition || {}).map(([n, q]) => `<div><span title="${n}">${n}</span><span>${int(q)}</span></div>`).join('');
    return `<div class="fleet-movement-card"><div class="fleet-movement-card__header"><div class="fleet-radar-mission">
      <div class="fleet-radar-mission__name">Exploration</div>
      <button class="fleet-radar-manifest__toggle" aria-expanded="false"
        onclick="const open = this.getAttribute('aria-expanded') === 'true'; this.setAttribute('aria-expanded', String(!open));
          if (open) this.nextElementSibling.remove(); else this.after(this.nextElementSibling.content.cloneNode(true))">${m.units} U</button>
      <template><div class="fleet-radar-detail"><div>Détail du manifeste</div>
        <div><div><span>Appareils spécialisés</span><span>${m.units}</span></div>${comp}</div></div></template>
      </div></div><div data-testid="fleet-radar-left-endpoint">
        <span class="fleet-radar-endpoint__label">Origine</span><span class="fleet-radar-endpoint__planet">${m.origin || 'Planète inconnue'}</span>
      </div></div>`;
  }).join('');
}
// Plafond de gains et panneau « Gain potentiel » (vrai jeu : libellé puis valeur, nombres séparés par des espaces).
function gainPanel(units, f, ex) {
  let weight = 0, cargo = 0;
  Object.entries(f.units).forEach(([n, q]) => { const w = (ex.weights || {})[n] || [0, 0]; weight += w[0] * (+q || 0); cargo += w[1] * (+q || 0); });
  const row = (label, value) => `<div><span>${label}</span><span>${int(value)}</span></div>`;
  // Vrai jeu (Kael, 13/12) : dès le million, le plafond est abrégé « 1,110 M équiv. Fer » (trois décimales, virgule) ; le panneau reste entier.
  const capShown = ex.cap >= 1e6 ? (ex.cap / 1e6).toFixed(3).replace('.', ',') + ' M' : int(ex.cap);
  return `<div class="operations-economic-cap"><span>Plafond de gains par exploration</span><strong>${capShown} équiv. Fer</strong></div>`
    + `<div><h3>Gain potentiel</h3>${row("Poids de l'exploration", weight)}${row('Gain ressources potentiel', Math.min(2 * weight, ex.cap))}${row('Fret disponible', cargo)}</div>`;
}
function expForm(p) {
  const ex = state.exp, units = p.units[METHOD()], f = ui.form;
  const free = ex.active_max - ex.active;
  const copies = Math.max(1, +f.copies || 1);
  const total = Object.values(f.units).reduce((s, q) => s + (+q || 0), 0);
  const valid = /^[A-Z]\\d{2} \\d{2} \\d{2}$/.test(f.target);
  const ok = valid && total > 0 && copies <= free && Object.entries(f.units).every(([n, q]) => (+q || 0) * copies <= (units[n] || 0));
  const rows = Object.entries(units).map(([n, c]) => `<div><span>${n}</span><span>Disponibles : ${int(c)}</span><input type="number" placeholder="0" class="unit" data-u="${n}" aria-label="Quantité ${n}" value="${f.units[n] || ''}"><button type="button" aria-label="Sélectionner le maximum"></button></div>`).join('');
  const opts = (n, sel, suffix) => Array.from({length: n}, (_, i) => `<option value="${i + 1}" ${String(i + 1) === String(sel) ? 'selected' : ''}>${i + 1}${suffix}</option>`).join('');
  // Fenêtre imbriquée comme sur le vrai jeu : en-tête, « Nouveau modèle (unités actuelles) », nom, Enregistrer, puis les lignes
  const dialog = ui.modelsOpen ? `<div role="dialog" aria-label="Modèles de ${ui.way}"><div class="dialog-body"><div><span>Modèles de ${ui.way}</span><button type="button" id="mclose" aria-label="Fermer">x</button></div>`
    + `<div><span>Nouveau modèle (unités actuelles)</span><span>${ex.models[METHOD()].length} / 6</span><input placeholder="Nom du modèle…"><button type="button" title="Enregistrer la sélection actuelle">s</button></div>`
    + '<div><span>Modèles enregistrés</span>'
    + ex.models[METHOD()].map((m, i) => `<div><div><span>${m.name}</span><span>${Object.values(m.units).reduce((s, q) => s + q, 0)} Unités</span></div>`
      + `<button type="button" class="apply" data-i="${i}" title="Appliquer le modèle">></button><button type="button" class="del" data-i="${i}" title="Supprimer">x</button></div>`).join('') + '</div></div></div>' : '';
  return `<div data-testid="exploration-sidebar-metrics"><div><span>Explorations quotidiennes</span><span>${ex.daily}/${ex.daily_max}</span></div><div><span>Explorations actives</span><span>${ex.active}/${ex.active_max}</span></div></div>`
    + `<div class="cible"><label>Cible</label><button type="button">Favoris</button><input type="text" id="target" placeholder="G46 50 50" value="${f.target}">${valid ? `<span class="font-mono">${f.target}</span>` : ''}</div>`
    + `<div><h3>Force d’exploration (${ui.way})</h3><button type="button" id="models-btn">Modèles</button>${rows}</div>`
    + `<select aria-label="Copies" id="copies">${opts(Math.max(1, free), f.copies, '')}</select><select aria-label="Durée nominale" id="duration">${opts(6, f.duration, ' h')}</select>`
    + gainPanel(units, f, ex)
    + `<button type="button">Mobilisation générale</button><button type="button" id="launch" ${ok ? '' : 'disabled'}>${ok ? (copies > 1 ? `Lancer ${copies} explorations` : 'Lancer l’exploration') : 'Aucune unité sélectionnée.'}</button>`
    + `<button type="button" id="recall" aria-label="Préparer le retour de la flotte">r</button>` + dialog
    + `<section><h3>Missions en cours</h3>${expCards() || '<p>Aucune mission disponible</p>'}</section>`
    + `<section><h3>Missions des flottes</h3><div>${expAwayCards() || '<p>Aucune exploration en cours.</p>'}</div></section>`;
}
// Opérations › Fouille : cible, héros, équipe (1 à 5 000), durée en boutons, compteurs, « Missions en cours » (vrai jeu, 07/11).
const two = (n) => String(n).padStart(2, '0');
function excCards() {
  const now = Date.now() / 1000;
  return state.exc.active.map((a) => {
    const left = Math.max(0, Math.round(a.end - now)), end = new Date(a.end * 1000);
    return `<div class="mcard"><div><span>Fouille</span><span>${a.hours} heures · 0 résultat</span></div>`
      + `<div><span>Active : ${two(end.getHours())}:${two(end.getMinutes())}</span><span>${two(Math.floor(left / 3600))}:${two(Math.floor(left % 3600 / 60))}:${two(left % 60)}</span></div>`
      + `<div><span>Origine</span><span>${a.origin}</span></div><div><span>Destination</span><span>${a.name}</span><span>${a.site}</span></div></div>`;
  }).join('');
}
function excForm(p) {
  const exc = state.exc, units = p.units.EXCAVATION, f = ui.form;
  const missions = missionsCount();
  const total = Object.values(f.units).reduce((s, q) => s + (+q || 0), 0);
  const valid = /^[A-Z]\\d{2} \\d{2} \\d{2}$/.test(f.target);
  const ok = valid && total >= 1 && total <= 5000 && exc.active.length < exc.max && missions < state.missions_max
    && Object.entries(f.units).every(([n, q]) => (+q || 0) <= (units[n] || 0));
  const rows = Object.entries(units).map(([n, c]) => `<div><span>${n}</span><span>Stock : ${int(c)}</span><input type="number" placeholder="0" class="unit" data-u="${n}" aria-label="Quantité ${n}" value="${f.units[n] || ''}"></div>`).join('');
  const hero = '<div><span>Héros de mission</span>'
    + `<label><input type="radio" name="hero" class="hero" value="none" ${f.mira ? '' : 'checked'}> Lancer sans héros</label>`
    + `<label><input type="radio" name="hero" class="hero" value="mira" ${f.mira ? 'checked' : ''} ${exc.mira_busy ? 'disabled' : ''}><span>Mira Venn · Niveau 8</span><span>${exc.mira_busy ? 'En mission' : 'Disponible'}</span></label></div>`;
  const hours = [3, 6, 12, 24].map((h) => `<button type="button" class="edur" data-h="${h}" aria-pressed="${f.hours === h}">${h} heures</button>`).join('');
  return `<div class="cible"><label>Cible</label><button type="button">Favoris</button><input type="text" id="target" placeholder="G46 50 50" value="${f.target}">${valid ? `<span class="font-mono">${f.target}</span>` : ''}</div>`
    + hero + `<div><h3>2. Composition de mission</h3><button type="button">Modèles</button>${rows}</div><button type="button">Mobilisation générale</button>`
    + `<div><h3>Durée et lancement</h3>${hours}<div><span>Fouilles actives</span><span>${exc.active.length} / ${exc.max}</span></div>`
    + `<div><span>Missions actives</span><span>${missions} / ${state.missions_max}</span></div>`
    + `<div><span>Réserves de Trame</span></div><div><span>Énergie requise</span><span>—</span></div>`
    + `<div><span>RT requis</span><span>${total >= 1 ? (total * exc.rt_rate).toLocaleString('fr-FR', {maximumFractionDigits: 3}) + ' RT' : '—'}</span></div>`  // vrai jeu 22/11 : « — » sans équipe, sinon « 0,077 RT »
    + `<button type="button" id="elaunch" ${ok ? '' : 'disabled'}>Lancer la fouille</button></div>`
    + `<section><h3>Missions en cours</h3>${excCards() || '<p>Aucune mission disponible</p>'}</section>`;
}
// Opérations › Piratage : cible, carte de Naël Soryn, durée fixe, « Missions en cours » (vrai jeu, 07/11).
function hackCards() {
  const h = state.hack.active;
  if (!h || state.hack.late_state) return '';
  const now = Date.now() / 1000, left = Math.max(0, Math.round(h.end - now)), end = new Date(h.end * 1000);
  return `<div class="mcard"><div><span>Piratage</span><span># 102-02971</span><span>0 U</span></div>`
    + `<div><span>Arrivée : ${two(end.getHours())}:${two(end.getMinutes())}:${two(end.getSeconds())}</span><span>${two(Math.floor(left / 3600))}:${two(Math.floor(left % 3600 / 60))}:${two(left % 60)}</span></div>`
    + `<div><span>Origine</span><span>${h.origin}</span><span>${h.origin_coords}</span><span>KameGrazi</span></div>`
    + `<div><span>Destination</span><span>${h.name}</span><span>${h.target}</span></div></div>`;
}
function hackForm() {
  // late_state : le jeu met un moment à afficher Naël « Indisponible » et la carte (seul le message confirme le lancement)
  const f = ui.form, busy = state.hack.busy || (!!state.hack.active && !state.hack.late_state);
  const valid = /^[A-Z]\\d{2} \\d{2} \\d{2}$/.test(f.target);
  // Un formulaire d'une autre mission reste caché dans la page, comme sur le vrai jeu.
  return '<div hidden><label>Cible</label><input type="text" placeholder="G46 50 50"><span>Naël Soryn</span><span>Disponible</span></div>'
    + `<div class="cible"><label>Cible</label><input type="text" id="target" placeholder="G46 50 50" value="${f.target}">${valid ? `<span class="font-mono">${f.target}</span>` : ''}</div>`
    + `<div><h3>Piratage par les Piliers</h3><div><span>Naël Soryn</span><span>Niveau 11</span><span>${busy ? 'Indisponible' : 'Disponible'}</span></div>`
    + `<div><span>Durée fixe</span><span>30 min</span></div><div><span>Quota cible du jour</span><span>${valid ? '0 / ∞' : 'Inconnu'}</span></div></div>`
    + `<button type="button" id="hlaunch" ${valid && !busy ? '' : 'disabled'}>Lancer le piratage</button>`
    + `<section><h3>Missions en cours</h3>${(hackCards() + excCards()) || '<p>Aucune mission disponible</p>'}</section>`
    + (ui.toasts.length ? `<div class="toasts">${ui.toasts.map((t) => `<div>${t.text}</div>`).join('')}</div>` : '');
}
// Opérations › Flotte › Forage : cible, 1 Foreuse orbitale, Mineurs ; « Missions en cours » en 3 phases (vrai jeu, 08/11).
function mineCards() {
  const now = Date.now() / 1000;
  const clockOf = (end) => { const left = Math.max(0, Math.round(end - now)), d = new Date(end * 1000);
    return `<div><span>Arrivée : ${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}</span><span>${two(Math.floor(left / 3600))}:${two(Math.floor(left % 3600 / 60))}:${two(left % 60)}</span></div>`; };
  return state.mining.active.map((m) => m.phase === 'retour'
    ? `<div class="mcard"><div><span>Retour</span><span>1 U</span></div>${clockOf(m.end)}<div><span>Origine</span><span>Inconnue</span><span>${m.site}</span><span>KameGrazi</span></div><div><span>Destination</span><span>${m.origin}</span><span>${m.origin_coords}</span><span>KameGrazi</span></div></div>`
    : `<div class="mcard"><div><span>Forage</span><span>1 U</span></div>${m.phase === 'extraction' ? '<div><span>Extraction en cours</span></div>' : clockOf(m.end)}`
      + `<div><span>Origine</span><span>${m.origin}</span><span>${m.origin_coords}</span><span>KameGrazi</span></div><div><span>Destination</span><span>Planete miniere</span><span>${m.site}</span></div></div>`).join('');
}
// Navette de forage (code public, 17/12/2026) : un seul engin par forage ; une ligne d'engin n'existe que s'il y en a en stock ;
// saisir un engin efface l'autre ; la Navette part sans Mineur (champ bloqué à 0).
function mineForm(p) {
  const f = ui.form, valid = /^[A-Z]\\d{2} \\d{2} \\d{2}$/.test(f.target), st = state.mining.drills;
  const fo = st.foreuse > 0 ? (+f.foreuse || 0) : 0, na = st.navette > 0 ? (+f.navette || 0) : 0;
  const ok = valid && fo + na === 1 && (fo === 1 ? (+f.mineur || 0) >= 1 : !(+f.mineur));
  return `<div class="cible"><label>Cible</label><input type="text" id="target" placeholder="G46 50 50" value="${f.target}">${valid ? `<span class="font-mono">${f.target}</span>` : ''}</div>`
    + '<div><span>Type de mission spéciale</span><span>Forage</span></div>'
    + (st.foreuse > 0 ? `<div class="operations-unit-row"><span>Foreuse orbitale</span><span>Stock : ${st.foreuse}</span><input type="number" id="foreuse" aria-label="Quantité Foreuse orbitale" value="${f.foreuse}"></div>` : '')
    + (st.navette > 0 ? `<div class="operations-unit-row"><span>Navette de forage</span><span>Stock : ${st.navette}</span><input type="number" id="navette" aria-label="Quantité Navette de forage" value="${f.navette}"></div>` : '')
    + `<div><span>Mineur</span><span>Stock : 1 686 919</span><input type="number" id="mineur" aria-label="Quantité Mineur" value="${f.mineur}"></div>`
    + `<button type="button" id="mlaunch" ${ok ? '' : 'disabled'}>Lancer la flotte</button>`
    + `<section><h3>Missions en cours</h3>${mineCards() || '<p>Aucune mission disponible</p>'}</section>`
    + (ui.toasts.length ? `<div class="toasts">${ui.toasts.map((t) => `<div>${t.text}</div>`).join('')}</div>` : '');
}
// Opérations › Transport (relevé du vrai jeu, 23/11) : cible (liste « Vos colonies »), composition, cargaison, bouton de lancement
// #raid-launch-btn (Flotte) ou #pillars-launch-btn (Piliers), « LANCEMENT BLOQUÉ » / « VORTEX BLOQUÉ » tant qu'il est grisé.
const CAPACITY = {'Grand Transporteur': 1e7, 'Petit Transporteur': 1e6, 'Transporteur II': 1e8, 'Testo Civil Transpo Destroy Def': 1e9, '>Lentus': 1e8};
const RES3 = ['Fer', 'Cristal', 'Éther'];
function trForm(p) {
  const units = p.units[METHOD()], f = ui.form, fleet = METHOD() === 'FLEET';
  const valid = /^[A-Z]\\d{2} \\d{2} \\d{2}$/.test(f.target);
  // Capacité vraie = celle des unités saisies ; affichée : idem, sauf piliers « capacité fixe » (tout le stock, comme le vrai jeu le 05/12)
  const capacity = (n) => (fleet ? state.exp.fleet_models?.[n]?.capacity : undefined) ?? CAPACITY[n] ?? 0;
  const cap = Object.entries(f.units).reduce((s, [n, q]) => s + (+q || 0) * capacity(n), 0);
  const shown = !fleet && state.pillar_static_cap ? Object.entries(units).reduce((s, [n, c]) => s + c * (CAPACITY[n] || 0), 0) : cap;
  const crew = Object.values(f.units).reduce((s, q) => s + (+q || 0), 0);  // vrai jeu (28/11) : 480 m³ de soute pris par vaisseau
  const total = RES3.reduce((s, r) => s + (+f.cargo[r] || 0), 0);
  const closed = !fleet && (state.pillars[p.name] || {closed: false}).closed;
  const ok = valid && cap > 0 && total > 0 && total <= cap - 480 * crew && RES3.every((r) => (+f.cargo[r] || 0) <= p.stocks[r])
    && !closed && (!fleet || missionsCount() < state.missions_max);
  // Vrai jeu (23/11) : « Vos colonies » = <div data-testid="raid-target-planets-list"> ; une entrée = un bouton avec deux textes (nom, adresse).
  const colonies = '<div data-testid="raid-target-planets-list">' + state.planets.map((pl) => `<button type="button" class="colony" data-c="${pl.coords}"><span>${pl.name}</span> <span>${pl.coords}</span></button>`).join('') + '</div>';
  const rows = Object.entries(units).map(([n, c]) => `<div><span>${n}</span><span>${fleet ? 'Disponibles' : 'Stock'} : ${int(c)}</span><input type="text" placeholder="0" class="unit" data-u="${n}" aria-label="Quantité ${n}" value="${f.units[n] || ''}"></div>`).join('');
  const cargo = RES3.map((r) => `<div><input type="text" placeholder="0" class="cargo" data-r="${r}" aria-label="Cargaison : ${r}" value="${f.cargo[r] || ''}"></div>`).join('');
  // Vrai jeu (28/11) : encadré rouge au-dessus du bouton, qui reste cliquable ; ici le serveur refuse le lancement (409).
  const dest = state.planets.find((pl) => pl.coords === f.target), room = (dest && dest.room) || {};
  const full = RES3.some((r) => room[r] !== undefined && (+f.cargo[r] || 0) > room[r]);
  const warning = full ? '<div role="alert"><span>La planète cible ne peut pas accueillir autant de ressources.</span></div>' : '';
  const label = ok ? (fleet ? 'Lancer la flotte' : 'Lancer le vortex') : (fleet ? 'LANCEMENT BLOQUÉ' : 'VORTEX BLOQUÉ');
  const dialog = ui.modelsOpen ? `<div role="dialog" aria-label="Modèles de ${ui.way}"><div class="dialog-body"><div><span>Modèles de ${ui.way}</span><button type="button" id="mclose" aria-label="Fermer">x</button></div>`
    + '<div><span>Modèles enregistrés</span>' + state.exp.models[METHOD()].map((m, i) => `<div><div><span>${m.name}</span><span>${Object.values(m.units).reduce((s, q) => s + q, 0)} Unités</span></div>`
      + `<button type="button" class="apply" data-i="${i}" title="Appliquer le modèle">></button><button type="button" class="del" data-i="${i}" title="Supprimer">x</button></div>`).join('') + '</div></div></div>' : '';
  return `<div class="cible"><h3>Coordonnées</h3><label>Cible</label><input type="text" id="target" placeholder="G46 50 50" value="${f.target}">${valid ? `<span class="font-mono">${f.target}</span>` : ''}`
    + `<button type="button" aria-label="Vos colonies">VOS COLONIES</button>${colonies}</div>`
    + `<div><h3>2. Composition</h3><button type="button" id="models-btn">Modèles</button>${rows}</div><button type="button">Mobilisation générale</button>`
    + `<div><h3>3. Logistique et chargement</h3><span>Capacité de soute</span><span>${int(shown)} m³</span><span>Espace libre : ${int(shown - 480 * crew)} m³</span>${cargo}`
    + `<span>Temps de trajet</span><span>${ok && fleet ? (state.flight_times ? fmtClock(state.flight_times[f.target]) : '00:37:14') : '—'}</span>`
    + warning + `<button type="button" ${fleet ? 'id="raid-launch-btn"' : 'id="pillars-launch-btn"'} ${ok ? '' : 'disabled'}>${label}</button></div>` + dialog;
}
// Fonderie (relevé du vrai jeu, Kael 08/12) : carte « Attaque groupée » dans Opérations et page Recyclage (Débris, Cible, Recycleur I / II).
// La validité de la cible (débris présents) est calculée À LA SAISIE de la cible, comme si le jeu validait à chaque frappe.
const foundryClock = (t) => new Date(t * 1000).toLocaleTimeString('fr-FR');
function foundryDebris() { const f = state.foundry; return !!f && Date.now() / 1000 >= f.debris_at; }
function foundryCard() {
  const f = state.foundry;
  if (!f) return '';
  return f.ops.map((o) => {
    const left = Math.max(0, Math.round(o.engagement_at - Date.now() / 1000));
    const iso = new Date((o.engagement_at + (f.skew || 0)) * 1000).toISOString();
    return '<section class="grouped-operation"><header class="grouped-operation__header"><h3>Attaque groupée</h3></header><div class="grouped-operation__body">'
      + `<div class="grouped-operation__overview"><div><div class="grouped-operation__label">Cible</div><h4 class="grouped-operation__target">${o.target}</h4>`
      + `<div class="grouped-operation__address"><svg width="8" height="8"></svg> ${o.address}</div></div>`
      + `<div class="grouped-operation__engagement"><div class="grouped-operation__label">Engagement</div><div class="grouped-operation__countdown" role="timer">${two(Math.floor(left / 60))}:${two(left % 60)}</div><time datetime="${iso}">${foundryClock(o.engagement_at)}</time></div></div>`
      + (o.resolving ? '<p data-testid="grouped-attack-resolving">Résolution en cours</p>' : '') + '<button type="button" id="recall-mine">Rappeler ma flotte</button></div></section>';
  }).join('');
}
function recForm(p) {
  const f = ui.form, stock = state.recyclers[p.name] || {}, units = ['Recycleur I', 'Recycleur II'];
  const shape = /^[A-Z]\\d{2} \\d{2} \\d{2}$/.test(f.target), valid = shape && !!f.debris, refused = shape && !f.debris;
  const trip = ((state.foundry || {}).travel || {})[p.name];
  const total = units.reduce((s, u) => s + (+f.units[u] || 0), 0);
  const ok = valid && total > 0 && units.every((u) => (+f.units[u] || 0) <= (stock[u] || 0)) && missionsCount() < state.missions_max;
  const rows = units.map((u) => `<div class="operations-unit-row"><span>${u}</span><span>Stock : ${int(stock[u] || 0)}</span><input type="text" placeholder="0" class="unit" data-u="${u}" aria-label="Quantité ${u}" value="${f.units[u] || ''}"></div>`).join('');
  return `<div class="cible"><h3>Coordonnées</h3><button type="button">Planète</button><button type="button">Débris</button><label>Cible</label><input type="text" id="target" placeholder="G46 50 50" value="${f.target}"></div>`
    + `<div><h3>2. Composition de la flotte</h3>${rows}</div>`
    + `<div><h3>3. Logistique et chargement</h3><span>Temps de trajet</span><span>${ok && trip != null ? durationText(trip) : '—'}</span>`
    + `<span>Heure d’arrivée</span><span>${ok && trip != null ? new Date(Date.now() + trip * 1000).toLocaleTimeString('fr-FR') : '—'}</span>`
    + (refused ? '<p>Impossible de vérifier la destination. Réessayez.</p>' : '')
    + `<button type="button" id="raid-launch-btn" ${ok ? '' : 'disabled'}>${ok ? 'LANCER LA FLOTTE' : 'LANCEMENT BLOQUÉ'}</button></div>`;
}
// Alliance : onglets (Vue, Territoires, Techs) ; Techs = jetons + technologies (vrai jeu, 08/11).
function allianceMain() {
  const tabs = [['vue', 'Vue'], ['territoires', 'Territoires'], ['techs', '⚡ Techs']].map(([k, n]) =>
    `<button type="button" role="tab" class="allytab" data-k="${k}" aria-selected="${ui.allyTab === k}">${n}</button>`).join('');
  let body = '<p>Manifeste</p>';
  if (ui.allyTab === 'techs') {
    const a = state.alliance;
    const cards = a.techs.map((t) => {
      const prio = t.name === a.priority, open = prio && t.need > 0 && a.tokens > 0;
      const star = prio ? `Retirer ${t.name} de la priorité de dons de l’alliance` : `Marquer ${t.name} comme priorité de dons de l’alliance`;
      // Membre sans droits (vrai jeu, Kael 26/11) : ni étoile ni bouton, seulement une icône sur la technologie prioritaire.
      const mark = a.leader ? `<button type="button" class="star" aria-label="${star}">*</button>`
        : (prio ? `<div role="img" aria-label="${t.name} est la priorité de dons de l’alliance"></div>` : '');
      return `<article>${mark}<h3>${t.name}</h3>`
        + (t.need > 0 ? `<div><span>Progression</span><span>${t.progress} / ${t.need}</span></div>`
          + `<button type="button" class="tok" data-c="1" ${open ? '' : 'disabled'}>+1 jeton</button><button type="button" class="tok" data-c="max" ${open ? '' : 'disabled'}>Max. (+${a.tokens})</button>`
          : '<p>Technologie au niveau maximal</p>') + '</article>';
    }).join('');
    // Titre avec icône, comme sur le vrai jeu (08/11)
    const countdown = a.tokens === 0 && a.hide_empty_countdown ? 'Synchronisation…' : (a.countdown || 'Prochain jeton dans : 1h 40m');
    body = `<div><h2><svg width="24" height="24"><circle cx="12" cy="12" r="10"></circle></svg>Jetons d’alliance</h2><span>${a.tokens}</span><span>/${a.max}</span><span>${countdown}</span></div>${cards}`;
  }
  return '<h2>Alliance</h2><div role="tablist" aria-label="Sections de l’alliance">' + tabs + '</div>' + body
    + (ui.allyMsg ? `<div class="toast">${ui.allyMsg}</div>` : '');
}
// Missions : onglets Missions / Quêtes / Événements ; « Récupérer » quand l'objectif est atteint (vrai jeu, 08/11).
function dailyQuestsSection() {
  const d = state.daily, busy = d.cards.filter((c) => c.status === 'Active' || c.status === 'Réussie').length;
  const cell = (n, max, word) => `<div><div>${n}/${max}</div><div>${word}</div></div>`;
  const cards = d.cards.map((c, i) => {
    const buttons = c.status === 'Disponible'
      ? `<button type="button" class="dq" data-act="accept" data-i="${i}"${busy >= 2 ? ' disabled aria-disabled="true"' : ''}>Accepter</button><button type="button" class="dq" data-act="reroll" data-i="${i}">Actualiser</button>`
      : c.status === 'Réussie' ? `<button type="button" class="dq" data-act="claim" data-i="${i}">Récupérer</button>` : '';
    return `<article><header><span>${c.status}</span><h3>${c.title}</h3></header><div><span>Durée : ${c.hours || 8} h</span><span aria-label="+${c.xp || 700} XP">+${c.xp || 700}</span><span aria-label="+${c.echos || 3} ÉCHOS">+${c.echos || 3}</span><span>${c.progress}/${c.goal}</span></div><div>${buttons}</div></article>`;
  }).join('');
  return `<section aria-label="Quêtes quotidiennes"><h2>Quêtes quotidiennes</h2><div>${cell(d.accepted, 5, 'acceptées')}${cell(d.rerolls, 3, 'actualisations')}${cell(busy, 2, 'occupées')}</div><div>${cards}</div></section>`;
}
function missionsMain() {
  if (ui.missionTab === 'quests' && state.daily) {
    return '<h2>Missions</h2><div role="tablist">' + [['missions', 'Missions'], ['quests', 'Quêtes'], ['events', 'Événements']].map(([k, n]) =>
      `<button type="button" role="tab" class="mtab" data-k="${k}" aria-selected="${ui.missionTab === k}">${n}</button>`).join('')
      + '<button type="button">Actualiser</button></div>' + dailyQuestsSection();
  }
  const tabs = [['missions', 'Missions'], ['quests', 'Quêtes'], ['events', 'Événements']].map(([k, n]) =>
    `<button type="button" role="tab" class="mtab" data-k="${k}" aria-selected="${ui.missionTab === k}">${n}</button>`).join('');
  const list = ui.missionTab === 'missions' ? state.missions : ui.missionTab === 'quests' ? state.quests : [];
  const rows = list.map((m, i) => `<div class="mrow"><span>${m.name}</span>`
    + (m.claimed ? '<span>Récupéré</span>'
      : m.progress >= m.goal ? `<button type="button" class="claim" data-list="${ui.missionTab}" data-i="${i}" aria-label="Récupérer ${m.reward}">Récupérer</button>`
      : `<span>${m.progress} / ${m.goal}</span>`) + '</div>').join('');
  return '<h2>Missions</h2><div role="tablist">' + tabs + '<button type="button">Actualiser</button></div>'
    + `<section><h3>Quotidiennes</h3>${rows}</section>` + (ui.missionMsg ? `<div role="status">${ui.missionMsg}</div>` : '') + ruinEvents();
}
// Empire › Inventaire (vrai jeu, 15/11) : un vrai <table>, une colonne par planète puis « Total » ; en-tête sur deux lignes (nom +
// coordonnées, puis « Ordre d'affichage » avec des champs à NE PAS toucher) ; une ligne de section = une seule cellule (colspan 100) ;
// « Tour à résonance » s'écrit avec une minuscule ; niveaux de technologies « — » par planète (une seule valeur dans le total).
const EMPIRE_GROUPS = [
  ['Installations minières', ['Mine de Fer', 'Extracteur de Cristal', "Synthétiseur d'Éther"]],
  ['Installations énergétiques', ['Centrale Énergétique', 'Centrale à Impulsion']],
  ['Installations de stockage', ['Hangar de Fer', 'Hangar de Cristal', "Cuve d'Éther"]],
  ['Installations techniques', ['Usine Robot', 'Chantier Spatial', 'Centre de Recherche', 'Caserne', 'Institut de Formation', 'Tour à Résonance',
                                'Matrice de Coalescence', 'Terraformeur']],
];
// Vue d'ensemble (relevée sur le vrai jeu, Asterion, 13/12) : panneau de gauche avec deux cartes « libellé puis valeur »
// (Points, Classement « rang / joueurs » sur Asterion, « rang » seul sur Kael). `account.hidden` : panneau absent (le jeu a changé) ; `account.late_ms` : il arrive en retard.
function overviewMain() {
  const a = state.account || {};
  if (a.hidden) return '<h2>Vue d’ensemble</h2>';
  const big = (n) => String(n).replace(/\\B(?=(\\d{3})+(?!\\d))/g, String.fromCharCode(8239));
  const card = (label, value) => `<div><div class="lbl">${label}</div><div class="val">${value}</div></div>`;
  return '<h2>Vue d’ensemble</h2><aside class="overview-panel"><section><h2>Joueur</h2></section><div class="grid">'
    + card('Points', big(a.points)) + card('Classement', a.players ? `${a.rank} / ${a.players}` : `${a.rank}`)  // Kael n'affiche que le rang + '</div></aside>';
}
function empireMain() {
  const tabs = [['dash', 'Tableau de bord'], ['inv', 'Inventaire']].map(([k, n]) =>
    `<button type="button" role="tab" class="etab" data-k="${k}" aria-selected="${ui.empireTab === k}">${n}</button>`).join('');
  if (ui.empireTab !== 'inv') return '<h2>Empire</h2><div role="tablist">' + tabs + '</div><section><h3>Production</h3></section>';
  const cols = state.empire_reversed ? [...state.planets].reverse() : state.planets;
  const num = (v) => String(v).replace(/\\B(?=(\\d{3})+(?!\\d))/g, String.fromCharCode(8239));
  const section = (name) => `<tr><td colspan="100">${name}</td></tr>`;
  const row = (label, cells, total) => `<tr class="hover"><td>${label}</td>${cells.map((c) => `<td>${c}</td>`).join('')}<td>${total}</td></tr>`;
  const level = (pl, name) => (pl.buildings.find((b) => b.name === name) || {level: 0}).level;
  let body = section('Caractéristiques') + row('Cases', cols.map((pl, i) => `${100 + i * 15} / 240`), '558 / 901');
  body += section('Ressources en stock') + ['Fer', 'Cristal', 'Éther'].map((r) => row(r, cols.map((pl) => num(Math.floor(pl.stocks[r]))),
    num(Math.floor(cols.reduce((a, pl) => a + pl.stocks[r], 0))))).join('');
  EMPIRE_GROUPS.forEach(([title, names]) => {
    body += section(title) + names.map((n) => row(n === 'Tour à Résonance' ? 'Tour à résonance' : n, cols.map((pl) => level(pl, n)),
      cols.reduce((a, pl) => a + level(pl, n), 0))).join('');
  });
  const unit = (pl, name) => (pl.prod.find((i) => i.section === 'population' && i.name === name) || {owned: 0}).owned;
  const unitNames = ['Soldat', ...state.planets[0].prod.filter((i) => i.section === 'population').map((i) => i.name)];
  body += section('Unités terrestres') + unitNames.map((n) => row(n, cols.map((pl) => n === 'Soldat' ? 1000 : unit(pl, n)),
    cols.reduce((a, pl) => a + (n === 'Soldat' ? 1000 : unit(pl, n)), 0))).join('');
  body += section('Technologies civiles') + state.tech.filter((t) => t.tab === 'Civil').map((t) => row(t.name, cols.map(() => '—'), t.level)).join('');
  body += section('Technologies militaires') + state.tech.filter((t) => t.tab === 'Militaire').map((t) => row(t.name, cols.map(() => '—'), t.level)).join('');
  const head = '<thead><tr><th>Objet</th>' + cols.map((pl) => `<th><div><span>${pl.name}</span><span>${pl.coords}</span></div></th>`).join('') + '<th>Total</th></tr>'
    + '<tr><th>Ordre d’affichage</th><th></th>' + cols.slice(1).map((pl, i) => `<th><input type="number" value="${i + 1}" aria-label="Ordre ${pl.name}"></th>`).join('') + '<th></th></tr></thead>';
  return '<h2>Empire</h2><div role="tablist">' + tabs + `</div><div class="inv"><table>${head}<tbody>${body}</tbody></table></div>`;
}
// Opérations › « Gérer les Piliers » : une ligne par planète, colonne Piliers (bouton ou compte à rebours) et Champ de force.
function pillarsDialog() {
  if (!ui.pillarsOpen) return '';
  const now = Date.now() / 1000;
  const rows = state.planets.map((pl) => {
    const st = state.pillars[pl.name] || {closed: false, pending: null};
    const left = st.pending ? Math.max(0, Math.round(st.pending.end - now)) : 0;
    const pil = st.pending ? `<div title="Changement de statut en cours..."><span>${Math.floor(left / 60)} min ${left % 60} s</span></div>`
      : st.closed ? `<button type="button" class="pil" data-p="${pl.name}" data-to="open" title="Réactiver les Piliers (permet les missions terrestres)">ACTIVER</button>`
      : `<button type="button" class="pil" data-p="${pl.name}" data-to="close" title="Désactiver les Piliers (protège contre les attaques terrestres)">DÉSACTIVER</button>`;
    const ff = st.closed ? '<button type="button" class="ff" disabled title="Les Piliers doivent être actifs pour activer le champ de force.">ACTIVER</button>'
      : '<button type="button" class="ff" title="Champ de force des Piliers">ACTIVER</button>';
    return `<li aria-label="${pl.name}"><h3><button type="button" aria-label="${pl.name}"><span>${pl.name}</span><span>${pl.coords}</span></button></h3>`
      + `<div role="group" aria-label="Piliers"><span>Piliers</span>${pil}</div><div role="group" aria-label="Champ de force"><span>Champ de force</span>${ff}</div></li>`;
  }).join('');
  const c = ui.pillarConfirm;
  const confirm = c ? `<div role="dialog" aria-label="${c.verb} les Piliers — ${c.planet}"><p>Êtes-vous sûr de vouloir ${c.verb} les Piliers sur cette colonie ? Cette action prendra 1 heure.</p>`
    + `<button type="button" id="pcancel">Annuler</button><button type="button" id="pok">${c.verb}</button></div>` : '';
  return `<div role="dialog" aria-modal="true" aria-label="Gérer les Piliers"><button type="button" class="pclose" aria-label="Fermer">x</button>`
    + `<h2>Gérer les Piliers</h2><ul>${rows}</ul><button type="button" class="pclose">Fermer</button></div>` + confirm
    + (ui.toasts.length ? `<div role="alert" class="pillar-toasts">${ui.toasts.map((t) => `<div>${t.text}</div>`).join('')}</div>` : '');
}
const missionsCount = () => state.exc.active.length + state.exc.other_missions + (state.hack.active ? 1 : 0)
  + state.mining.active.length + state.exp.active;
function opsMain() {
  const ex = state.exp;
  const ways = ['Piliers', 'Flotte'].map((w) => `<button type="button" class="way operations-vector${ui.way === w ? ' selected' : ''}" data-way="${w}">${w.toUpperCase()}</button>`).join('');
  const missions = [['ATTAQUE', 'Attaque'], ['TRANSPORT', 'Transport'], ['DEPLOY', 'Déploiement'], ['EXPLORATION', 'Exploration'], ['EXCAVATION', 'Fouille'], ['HACKING', 'Piratage']]
    .map(([m, label]) => `<button type="button" class="mission operations-mission${ui.mission === m ? ' selected' : ''}" data-m="${m}">${label}</button>`).join('');
  let body = '';
  if (ui.mission === 'ATTAQUE') body = '<div><span>2. Composition de mission</span></div><button type="button">LANCEMENT BLOQUÉ</button>';
  if (ui.mission === 'EXPLORATION') body = expForm(state.planets[state.active]);
  if (ui.mission === 'EXCAVATION') body = excForm(state.planets[state.active]);
  if (ui.mission === 'HACKING') body = hackForm();
  if (ui.mission === 'MINING') body = mineForm(state.planets[state.active]);
  if (['TRANSPORT', 'DEPLOY'].includes(ui.mission)) body = trForm(state.planets[state.active]);
  if (ui.mission === 'RECYCLE') body = recForm(state.planets[state.active]);
  const route = state.route_names ? '<div class="route">' + state.planets.map((pl) => `<div class="endpoint"><span>${pl.name}</span><button type="button" class="route-coords">${pl.coords}</button></div>`).join('') + '</div>' : '';
  return route + `<h2>Opérations</h2><button type="button" id="gpil">Gérer les Piliers</button><div class="ops-count"><span>Missions actives : ${missionsCount()} / ${state.missions_max}</span></div><div><span>Moyen de lancement</span>` + ways + '</div><div><span>Mission</span>' + missions + '</div>' + body + pillarsDialog() + foundryCard();
}
function sensors() {
  if (!ui.sensorsOpen) return '<div class="sensors" hidden></div>';
  const now = Date.now() / 1000;
  const clockOf = (n) => `${two(Math.floor(n / 3600))}:${two(Math.floor(n % 3600 / 60))}:${two(n % 60)}`;
  const side = (s) => `<span>${s.planet}</span><span>${s.player}</span>`;
  // Structure du vrai jeu : une carte .rounded-2xl avec les trois blocs fleet-radar-* et les boutons d'adresse (export 21/11)
  // `late_ms` : la carte n'arrive que quelque temps après l'ouverture du panneau (constaté sur le vrai jeu, 23/11)
  const rows = state.movements.map((m, i) => {
    if (m.late_ms && Date.now() - ui.sensorsAt < m.late_ms) return '';
    const clock = m.end ? clockOf(Math.max(0, Math.round(m.end - now))) : m.countdown;
    const back = m.no_recall || m.type === 'Retour' ? '' : `<button type="button" class="fleet-recall" data-i="${i}" aria-label="Préparer le retour de la flotte">r</button>`;
    return `<div class="rounded-2xl border mv"><div>${m.type}</div><div>${m.units || '476051 U'}</div><div>Arrivée: ${m.arrival}</div><div>${clock}</div>`
      + `<div class="flex"><div data-testid="fleet-radar-left-endpoint">${side(m.origin)}</div><button type="button">${m.origin.coords}</button>`
      + `<div data-testid="fleet-radar-route-direction"></div><div data-testid="fleet-radar-right-endpoint">${side(m.destination)}</div><button type="button">${m.destination.coords}</button></div>`
      + `<button type="button" aria-label="Localiser dans la galaxie">l</button>${back}</div>`;
  }).join('');
  const dialog = ui.recallDialog == null ? '' : recallDialog();
  return `<section id="game-utility-content-sensors" role="tabpanel" data-testid="sensors-overlay-panel"><span>CAPTEURS INTERSTELLAIRES</span>`
    + `<button type="button">Tous</button><button type="button">Attaques</button><button type="button">Espionnage</button><button type="button">Logistique</button>${rows}</section>${dialog}`;
}
// Durée du retour affichée par la fenêtre (selon la règle du faux jeu : vol déjà fait, ou durée fixe)
function returnSeconds(m) {
  const rule = state.recall;
  return rule.mode === 'constant' ? rule.return_seconds : Math.max(1, Math.round(Date.now() / 1000 - m.start));
}
const fmtClock = (n) => `${two(Math.floor(n / 3600))}:${two(Math.floor(n % 3600 / 60))}:${two(n % 60)}`;
// Texte réel de la fenêtre (vrai jeu, 23/11) : une HEURE d'arrivée, pas une durée.
function returnText(m) {
  const d = new Date(Date.now() + returnSeconds(m) * 1000);
  const when = `${two(d.getDate())}/${two(d.getMonth() + 1)}/${d.getFullYear()} ${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`;
  return `Confirmer le retour. Si vous confirmez maintenant, la flotte reviendra le ${when}.`;
}
function recallDialog() {
  const m = state.movements[ui.recallDialog];
  if (!m) return '';
  const confirm = state.recall.no_confirm ? '' : '<button type="button" id="recall-ok">Confirmer le retour</button>';
  return `<div role="dialog" aria-label="Retour de la flotte"><p id="recall-clock">${returnText(m)}</p>`
    + `<button type="button" id="recall-cancel">Annuler</button>${confirm}</div>`;
}
function render() {
  if (!state) return;
  const p = state.planets[state.active], s = sec();
  const title = {buildings: 'Industrie', facilities: 'Infrastructures', tech: 'Laboratoire'}[s] || 'Vue';
  const isProd = ['staff', 'shipyard', 'specialized', 'defense', 'operations', 'galaxy', 'alliance', 'missions', 'empire', 'overview'].includes(s);
  let cards = '';
  if (isProd) cards = '';
  else if (s === 'tech') cards = state.tech.filter((t) => t.tab === ui.techTab).map((t) => techCard(p, t, state.research_busy)).join('');
  else cards = p.buildings.filter((b) => b.section === s).map((b) => card(p, b, 'build', p.busy)).join('');
  const rowTag = state.planet_rows ? 'div' : 'button'; // planet_rows : entrées qui ne sont pas des boutons (vrai jeu, 20/11)
  const planets = state.planets.map((pl, i) => `<${rowTag} class="pl" data-i="${i}"><span>${pl.name}</span><span>${pl.coords}</span>`
    + `<span>${md(pl.stocks.Fer)}</span><span>${md(pl.stocks.Cristal)}</span><span>${md(pl.stocks['Éther'])}</span></${rowTag}>`).join('');
  // Liste des planètes des utilitaires (relevé Kael du 13/12) : dans la page même panneau fermé, jamais visible ;
  // « FER : n » puis un élément role="meter" « N cap. » par ressource.
  const capsPanel = () => state.no_caps ? '' : '<div data-testid="planet-utility-scroll" hidden>' + state.planets.map((pl) => `<div class="planet-utility-row"><button type="button" aria-label="${pl.name} ${pl.coords}"></button>`
    + ['Fer', 'Cristal', 'Éther'].map((r) => `<span aria-label="${r.toUpperCase()} : ${int(pl.stocks[r])}"></span><span role="meter" aria-label="${int(pl.caps[r])} cap."></span>`).join('') + '</div>').join('') + '</div>';
  document.getElementById('root').innerHTML =
    `<div class="gamehdr"><button type="button"><span class="gclock">${clockText(new Date())}</span></button></div>`
    + '<div class="launcher"><button id="open-planets"><span class="sr-only">Planètes / Favoris / Piliers</span></button><button hidden><span class="sr-only">Planètes</span></button><button id="open-sensors"><span class="sr-only">Capteurs</span><span class="game-utility-badge game-utility-badge--fleet">' + state.movements.length + '</span></button>'
    + '<button><span class="sr-only">Chat</span></button><button><span class="sr-only">Favoris</span></button></div>'
    + `<div class="planet"><span>${p.name}</span><span>${p.coords}</span></div>`
    + (state.ruins_on ? '<button type="button" id="mail-btn" aria-label="Messagerie"></button>' : '')
    + `<button type="button" id="planet-btn" aria-label="Sélectionner la planète active"><span>${p.name}</span><span>${p.coords}</span></button>`
    + `<div id="navlist" ${navOpen ? '' : 'hidden'}><span>Navigation</span>${state.planets.map((pl, i) => `<${rowTag} class="npl" data-i="${i}"><span>${pl.name}</span><span>${pl.coords}</span></${rowTag}>`).join('')}</div>`
    + `<div class="res"><div aria-label="FER : ${big(p.stocks.Fer)}"><span>${big(p.stocks.Fer)}</span><span>FER</span></div><div aria-label="CRISTAL : ${big(p.stocks.Cristal)}"><span>${big(p.stocks.Cristal)}</span><span>CRISTAL</span></div>`
    + `<div aria-label="ÉTHER : ${big(p.stocks['Éther'])}"><span>${big(p.stocks['Éther'])}</span><span>ÉTHER</span></div><div><span>${int(p.energy)}</span><span>ÉNERGIE</span></div>`
    + '<div><span>4 808</span><span>ASTRIUM</span></div><div><span>492</span><span>ÉCHOS</span></div></div>'
    + (isProd ? `<main${s === 'galaxy' && state.ruins_on ? ' aria-label="Carte continue de la galaxie"' : ''}>${s === 'operations' ? opsMain() : s === 'galaxy' ? galaxyMain() : s === 'alliance' ? allianceMain() : s === 'missions' ? missionsMain() : s === 'empire' ? empireMain() : s === 'overview' ? overviewMain() : prodMain(p, s)}</main>` : `<main><h2>${title}</h2>${(s === 'buildings' || s === 'facilities') ? '<div>' + [['buildings', 'Industrie'], ['facilities', 'Infrastructures']].map(([k, n]) => `<button type="button" role="tab" class="tabnav" aria-selected="${k === s}" data-s="${k}">${n}</button>`).join('') + '</div>' : ''}${s === 'tech' ? '<div>' + ['Civil', 'Militaire'].map((n) => `<button type="button" role="tab" class="techtab" aria-selected="${n === ui.techTab}" data-t="${n}">${n}</button>`).join('') + '</div>' : ''}${(s === 'buildings' || s === 'facilities') ? queueBanner('build', p) : s === 'tech' ? queueBanner('tech', p) : ''}<div class="grid">${cards}</div></main>`)
    + '<nav><button class="nav" data-s="facilities"><span class="sr-only">Installations</span></button><button class="nav" data-s="tech"><span class="sr-only">Laboratoire</span></button>'
    + '<button class="nav" data-s="staff"><span class="sr-only">Population</span></button><button class="nav" data-s="shipyard"><span class="sr-only">Chantier spatial</span></button>'
    + '<button class="nav" data-s="specialized"><span class="sr-only">Appareils spécialisés</span></button><button class="nav" data-s="defense"><span class="sr-only">Défenses</span></button><button class="nav" data-s="operations"><span class="sr-only">Opérations</span></button><button class="nav" data-s="galaxy"><span class="sr-only">Galaxie</span></button>'
    + '<button><span class="sr-only">Vue d’ensemble</span></button></nav>'
    + `<div id="overlay" ${overlayOpen ? '' : 'hidden'}><button id="close-ov">Fermer</button><button>Arrêter la rotation</button>${planets}</div>`
    + sensors() + capsPanel()
    + (state.bonus ? '<button type="button" data-guidance-target="activity-bonus" id="bonus"><span data-testid="navigation-bonus-pulse" aria-hidden="true"></span>Bonus</button>' : '')
    + (ui.bonusMsg ? `<div class="bonus-toast">${ui.bonusMsg}</div>` : '')
    + (state.popup ? '<div role="dialog"><button>Confirmer</button></div>' : '') + ruinOverlays();
  if (s === 'ranking') renderRanking(state.account);
  wireRuins();
  document.getElementById('open-planets').onclick = () => { overlayOpen = true; render(); };
  document.getElementById('open-sensors').onclick = async () => { ui.sensorsOpen = !ui.sensorsOpen; if (!ui.sensorsOpen) ui.recallDialog = null; ui.sensorsAt = Date.now(); await load();
    state.movements.forEach((m) => { if (m.late_ms) setTimeout(render, m.late_ms + 50); }); };
  document.querySelectorAll('.fleet-recall').forEach((b) => b.onclick = () => { ui.recallDialog = +b.dataset.i; render(); });
  const rcancel = document.getElementById('recall-cancel'); if (rcancel) rcancel.onclick = () => { ui.recallDialog = null; render(); };
  const rok = document.getElementById('recall-ok');
  if (rok) rok.onclick = async () => {
    const index = ui.recallDialog;
    await fetch('/api/recall', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({index})});
    // stay_open : constaté sur le vrai jeu (23/11), la fenêtre reste affichée alors que le rappel est pris en compte.
    if (!state.recall.stay_open) ui.recallDialog = null;
    await load();
  };
  document.getElementById('close-ov').onclick = () => { overlayOpen = false; render(); };
  document.querySelectorAll('.nav').forEach((b) => b.onclick = () => { history.pushState({}, '', '/game/asterion/' + b.dataset.s); render(); });
  document.querySelectorAll('.techtab').forEach((b) => b.onclick = () => { ui.techTab = b.dataset.t; render(); });
  // Onglets lents (vrai jeu) : l'adresse change tout de suite, le contenu du nouvel onglet arrive un instant après.
  document.querySelectorAll('.tabnav').forEach((b) => b.onclick = () => {
    if (state.slow_tabs) { staleSec = sec(); staleUntil = Date.now() + 600; }
    history.pushState({}, '', '/game/asterion/' + b.dataset.s);
    if (state.slow_tabs) setTimeout(render, 650); else render();
  });
  document.getElementById('planet-btn').onclick = () => { navOpen = !navOpen; render(); };
  document.querySelectorAll('.npl').forEach((b) => b.onclick = async () => {
    await fetch('/api/select', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({index: +b.dataset.i})});
    navOpen = false;
    await load();
  });
  document.querySelectorAll('.pl').forEach((b) => b.onclick = async () => {
    await fetch('/api/select', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({index: +b.dataset.i})});
    if (state.close_on_select) overlayOpen = false;
    await load();
  });
  const post = (url, body) => fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const refreshMap = async () => {
    const r = await (await post('/map/continuous/window', {zoom: ui.zoom, dx: ui.dx, dy: ui.dy})).json();
    ui.windowRows = r.rows || [];
    ui.freeRows = r.free_rows || [];
    ui.paged = !!(r.projection || {}).pagination;
    ui.windowId = r.projection.windowId;
    ui.nextAfter = ((r.projection || {}).pagination || {}).nextAfterRef || null;
    render();
  };
  document.querySelectorAll('.zoom').forEach((b) => b.onclick = async () => {
    if (+b.dataset.z === 0) ui.dx = ui.dy = 0;
    ui.zoom = Math.max(0, Math.min(3, ui.zoom + (+b.dataset.z)));
    await refreshMap();
  });
  const surface = document.querySelector('main.continuous-map');
  if (surface) surface.onkeydown = (event) => {
    const delta = {ArrowRight:[1,0], ArrowUp:[0,1], ArrowLeft:[-1,0], ArrowDown:[0,-1]}[event.key];
    if (!delta) return;
    event.preventDefault();
    ui.dx += delta[0];
    ui.dy += delta[1];
    clearTimeout(ui.panTimer);
    ui.panTimer = setTimeout(refreshMap, 110);
  };
  const zl = document.getElementById('zoom-level');
  if (zl) {
    zl.oninput = () => { ui.zoomLevel = +zl.value; };
    zl.onchange = () => { ui.zoomLevel = +zl.value; post('/api/_zoom', {level: +zl.value}); };
  }
  const list = document.querySelector('.continuous-inspector__list');
  if (list) list.onscroll = async () => {
    if (!ui.nextAfter || list.scrollTop + list.clientHeight < list.scrollHeight - 4) return;
    const after = ui.nextAfter; ui.nextAfter = null;
    const r = await (await post('/map/continuous/list/page', {zoom: ui.zoom, dx: ui.dx, dy: ui.dy, afterRef: after, windowId: ui.windowId, generation: 1})).json();
    ui.nextAfter = r.nextAfterRef || null;
  };
  const mo = document.getElementById('more'); if (mo) mo.onclick = () => { ui.listShown += 25; render(); };
  document.querySelectorAll('.drone').forEach((b) => b.onclick = async () => {
    const r = await (await post('/map/continuous/destination', {coords: b.dataset.c, action: 'DRONE'})).json();
    if (r.refused) {  // les messages s'empilent et disparaissent chacun après 3 s ; un message identique encore affiché n'est pas répété
      if (ui.toasts.some((x) => x.text === r.refused)) return;
      const t = {text: r.refused};
      ui.toasts.push(t);
      setTimeout(() => { ui.toasts = ui.toasts.filter((x) => x !== t); render(); }, 3000);
    } else ui.report = r.report;
    render();
  });
  const rcl = document.getElementById('rclose'); if (rcl) rcl.onclick = () => { ui.report = null; render(); };
  const rdl = document.getElementById('rdel'); if (rdl) rdl.onclick = async () => {
    await post('/api/_spy_delete', {planet: ui.report.planet});
    ui.report = null;
    render();
  };
  const tgt = document.getElementById('target');
  // wipe_target : le formulaire se redessine juste après la saisie et efface la cible (supposé sur le vrai jeu, 08/11)
  if (tgt) tgt.oninput = () => {
    if (state.wipe_target > 0) { state.wipe_target--; ui.form.target = ''; render(); return; }  // saisie perdue
    ui.form.target = fmtTarget(tgt.value); ui.form.debris = foundryDebris(); render();
  };
  document.querySelectorAll('.unit').forEach((i) => i.oninput = () => { ui.form.units[i.dataset.u] = i.value; render(); });
  document.querySelectorAll('.cargo').forEach((i) => i.oninput = () => { ui.form.cargo[i.dataset.r] = i.value.replace(/\\s/g, ''); render(); });
  document.querySelectorAll('.colony').forEach((b) => b.onclick = () => { ui.form.target = b.dataset.c; render(); });
  const tl = document.getElementById('raid-launch-btn') || document.getElementById('pillars-launch-btn');
  if (tl) tl.onclick = async () => {
    const f = ui.form;
    if (ui.mission === 'RECYCLE') {
      const planet = state.planets[state.active];
      for (const [u, q] of Object.entries(f.units)) if (+q > 0) await post('/api/recycle', {planet: planet.name, unit: u, count: +q, address: f.target});
      ui.form = {...ui.form, target: '', units: {}, debris: false};
      await load();
      return;
    }
    const r = await post('/api/transport', {mission: ui.mission, method: METHOD(), target: f.target, cargo: Object.fromEntries(RES3.map((k) => [k, +f.cargo[k] || 0])),
                                            units: Object.fromEntries(Object.entries(f.units).map(([k, v]) => [k, +v || 0]))});
    if (r.ok) ui.form = {...ui.form, target: '', units: {}, cargo: {}};
    await load();
  };
  const cp = document.getElementById('copies'); if (cp) cp.onchange = () => { ui.form.copies = cp.value; render(); };
  const du = document.getElementById('duration'); if (du) du.onchange = () => { ui.form.duration = du.value; render(); };
  const mb = document.getElementById('models-btn'); if (mb) mb.onclick = () => { ui.modelsOpen = true; render(); };
  const mc = document.getElementById('mclose'); if (mc) mc.onclick = () => { ui.modelsOpen = false; render(); };
  document.querySelectorAll('.apply').forEach((b) => b.onclick = () => {
    const m = state.exp.models[METHOD()][+b.dataset.i];
    ui.form.units = Object.fromEntries(Object.entries(m.units).map(([k, v]) => [k, String(v)]));
    ui.modelsOpen = false;
    render();
  });
  document.querySelectorAll('.del').forEach((b) => b.onclick = () => post('/api/_forbidden', {what: 'Supprimer un modèle'}));
  const rc = document.getElementById('recall'); if (rc) rc.onclick = () => post('/api/_forbidden', {what: 'Préparer le retour de la flotte'});
  document.querySelectorAll('.edur').forEach((b) => b.onclick = () => { ui.form.hours = +b.dataset.h; render(); });
  document.querySelectorAll('.hero').forEach((r) => r.onchange = () => { ui.form.mira = r.value === 'mira' && r.checked; render(); });
  document.querySelectorAll('.mtab').forEach((b) => b.onclick = () => { ui.missionTab = b.dataset.k; render(); });
  document.querySelectorAll('.etab').forEach((b) => b.onclick = () => { ui.empireTab = b.dataset.k; render(); });
  document.querySelectorAll('.claim').forEach((b) => b.onclick = async () => {
    const r = await (await post('/api/claim', {list: b.dataset.list, index: +b.dataset.i})).json();
    ui.missionMsg = r.message;
    setTimeout(() => { ui.missionMsg = null; render(); }, 3000);
    await load();
  });
  document.querySelectorAll('.dq').forEach((b) => b.onclick = async () => { await post('/api/dquest', {action: b.dataset.act, index: +b.dataset.i}); await load(); });
  document.querySelectorAll('.allytab').forEach((b) => b.onclick = () => { ui.allyTab = b.dataset.k; render(); });
  document.querySelectorAll('.star').forEach((b) => b.onclick = () => post('/api/_forbidden', {what: 'Changer la priorité de dons'}));
  document.querySelectorAll('.tok').forEach((b) => b.onclick = async () => {
    const r = await (await post('/api/token', {count: b.dataset.c})).json();
    if (r.message) { ui.allyMsg = r.message; setTimeout(() => { ui.allyMsg = null; render(); }, 3000); }
    await load();
  });
  const bn = document.getElementById('bonus');
  if (bn) bn.onclick = async () => {
    const r = await (await post('/api/bonus', {})).json();
    ui.bonusMsg = r.message;
    setTimeout(() => { ui.bonusMsg = null; render(); }, 4000);
    await load();
  };
  const fo = document.getElementById('foreuse'); if (fo) fo.oninput = () => { ui.form.foreuse = fo.value; if (+fo.value > 0) ui.form.navette = ''; render(); };
  const na = document.getElementById('navette');
  if (na) na.oninput = () => { ui.form.navette = na.value; if (+na.value > 0) { ui.form.foreuse = ''; ui.form.mineur = ''; } render(); };
  const mi = document.getElementById('mineur');
  if (mi) mi.oninput = () => { ui.form.mineur = (+ui.form.navette > 0 && state.mining.drills.navette > 0) ? '' : mi.value; render(); };
  const ml = document.getElementById('mlaunch');
  if (ml) ml.onclick = async () => {
    const drill = state.mining.drills.navette > 0 && +ui.form.navette === 1 ? 'navette' : 'foreuse';
    const r = await (await post('/api/mine', {target: ui.form.target, miners: drill === 'navette' ? 0 : +ui.form.mineur, drill})).json();
    if (r.message) { const t = {text: r.message}; ui.toasts.push(t); setTimeout(() => { ui.toasts = ui.toasts.filter((x) => x !== t); render(); }, 3000); }
    if (r.message) ui.form = {...ui.form, target: '', mineur: '', navette: ''};
    await load();
  };
  const hg = document.getElementById('hlaunch');
  if (hg) hg.onclick = async () => {
    const r = await (await post('/api/hack', {target: ui.form.target})).json();
    if (r.ok && state.hack.no_effect === false) {
      const t = {text: 'Vortex généré. Mission de Piratage en cours.'};
      ui.toasts.push(t);
      setTimeout(() => { ui.toasts = ui.toasts.filter((x) => x !== t); render(); }, 3000);
    }
    if (r.refused) {
      const t = {text: r.refused};
      ui.toasts.push(t);
      setTimeout(() => { ui.toasts = ui.toasts.filter((x) => x !== t); render(); }, 3000);
    }
    await load();
  };
  const eg = document.getElementById('elaunch');
  if (eg) eg.onclick = async () => {
    const f = ui.form;
    const r = await post('/api/excavate', {target: f.target, hours: f.hours, mira: f.mira,
                                           units: Object.fromEntries(Object.entries(f.units).map(([k, v]) => [k, +v || 0]))});
    if (r.ok) ui.form = {target: '', units: {}, copies: '1', duration: '1', hours: 6, mira: false};
    await load();
  };
  const go = document.getElementById('launch');
  if (go) go.onclick = async () => {
    const f = ui.form;
    const r = await post('/api/explore', {method: METHOD(), target: f.target, copies: +f.copies, duration: +f.duration,
                                          units: Object.fromEntries(Object.entries(f.units).map(([k, v]) => [k, +v || 0]))});
    if (r.ok) ui.form = {target: '', units: {}, copies: '1', duration: '1'};
    await load();
  };
  const gp = document.getElementById('gpil'); if (gp) gp.onclick = () => { ui.pillarsOpen = true; render(); };
  document.querySelectorAll('.pclose').forEach((b) => b.onclick = () => { ui.pillarsOpen = false; ui.pillarConfirm = null; render(); });
  document.querySelectorAll('.pil').forEach((b) => b.onclick = () => {
    ui.pillarConfirm = {planet: b.dataset.p, to: b.dataset.to, verb: b.dataset.to === 'open' ? 'ACTIVER' : 'DÉSACTIVER'}; render();
  });
  document.querySelectorAll('.ff').forEach((b) => b.onclick = () => post('/api/_forbidden', {what: 'Champ de force des Piliers'}));
  const pc = document.getElementById('pcancel'); if (pc) pc.onclick = () => { ui.pillarConfirm = null; render(); };
  const pk = document.getElementById('pok');
  if (pk) pk.onclick = async () => {
    const c = ui.pillarConfirm;
    const r = await (await post('/api/pillar', {planet: c.planet, to: c.to})).json();
    ui.pillarConfirm = null;
    if (r.refused) { const t = {text: r.refused}; ui.toasts.push(t); setTimeout(() => { ui.toasts = ui.toasts.filter((x) => x !== t); render(); }, 3000); }
    await load();
  };
  document.querySelectorAll('.way').forEach((b) => b.onclick = () => { ui.way = b.dataset.way; render(); });
  document.querySelectorAll('.mission').forEach((b) => b.onclick = () => { ui.mission = b.dataset.m; render(); });
  document.querySelectorAll('.tab').forEach((b) => b.onclick = () => { ui.tab = b.dataset.tab; render(); });
  document.querySelectorAll('.stab').forEach((b) => b.onclick = () => { ui.ship = b.dataset.stab; render(); });
  document.querySelectorAll('.mode').forEach((b) => b.onclick = async () => {
    await fetch('/api/ship_mode', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({mode: b.dataset.mode})});
    await load();
  });
  document.querySelectorAll('button[data-max]').forEach((b) => b.onclick = async () => {
    const holder = b.parentElement; const input = holder.querySelector('input'); const prod = holder.querySelector('.prod');
    const r = await (await fetch('/api/affordable', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({section: prod.dataset.section, name: prod.dataset.name})})).json();
    input.value = r.count; if (prod.hasAttribute('disabled') || prod.dataset.section === 'specialized') prod.disabled = !Number(input.value);
    if (prod.dataset.section === 'population') input.dispatchEvent(new Event('input'));
  });
  // Vrai jeu (Kael, 12/12) : « Lancer » des appareils spécialisés reste grisé tant que le champ de quantité est vide.
  document.querySelectorAll('.ctl input').forEach((i) => i.oninput = () => {
    const prod = i.parentElement.querySelector('.prod');
    if (prod && prod.dataset.section === 'specialized') prod.disabled = !Number(i.value);
    if (prod?.dataset.section !== 'population') return;
    // Sur Kael, le prix devient celui du lot entier dès la saisie, avec ses propres arrondis.
    const item = state.planets[state.active].prod.find(x => x.name === prod.dataset.name);
    const costs = i.closest('.card').querySelector('h3').nextElementSibling.nextElementSibling;
    const qty = Number(i.value) || 1;
    costs.replaceChildren(...Object.entries(item.costs).map(([k, v]) => {
      const span = document.createElement('span');
      span.textContent = CK[k] + ': ' + int(Math.floor((item.rates?.[k] ?? v) * qty));
      return span;
    }));
  });
  // Encart du vrai jeu (26/11) : titre « Production longue », texte, boutons ANNULER et CONFIRMER ; rien ne part sans CONFIRMER.
  const longWarning = () => new Promise((done) => {
    const box = document.createElement('div'); box.id = 'long-warning';
    box.innerHTML = '<h3>Production longue</h3><p>Ce pack de production dure 1 j 10 h. Confirmez-vous son lancement ?</p><button id="lw-no">ANNULER</button><button id="lw-yes">CONFIRMER</button>';
    document.body.appendChild(box);
    box.querySelector('#lw-no').onclick = () => { box.remove(); done(false); };
    box.querySelector('#lw-yes').onclick = () => { box.remove(); done(true); };
  });
  document.querySelectorAll('.prod').forEach((b) => b.onclick = async () => {
    const input = b.parentElement.querySelector('input'); if (!input || !input.value) return;
    if (state.long_warning === 'native' && !confirm('La file de production dépassera 1 jour. Continuer ?')) return;
    if (state.long_warning === true && !(await longWarning())) return;
    await fetch('/api/produce', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({section: b.dataset.section, name: b.dataset.name, qty: +input.value})});
    await load();
  });
  document.querySelectorAll('.act').forEach((b) => b.onclick = async () => {
    await fetch('/api/upgrade', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({section: sec(), name: b.dataset.name, kind: b.dataset.kind})});
    await load();
  });
}

// --- Recyclage des ruines (événement) : structure relevée sur le vrai jeu le 2026-12-02 (voir app/ruin_pages.py) ---
const RUIN_FILTERS = ['Planètes de joueurs', 'Planètes Errants', 'Planètes libres', 'Planètes minières', 'Cibles faibles', 'Cibles fortes',
  'Mes flottes', 'Flottes alliées', 'Ennemies détectées', 'Convois autorisés', 'Ruines', 'Failles d’exploration', 'Points PvE',
  'Débris de combat', 'Sites de fouille', 'Relais d’alliance', 'Fédération', 'Comptoirs Vellambre', 'Soleils'];
const SECTORS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('');
function ruinFilters() { if (!ui.ruinFilters) ui.ruinFilters = Object.fromEntries(RUIN_FILTERS.map((n) => [n, true])); return ui.ruinFilters; }
const ruinZoneOf = (a) => String(Math.floor(+a.slice(1, 3) / 20) + 1);
const ruinByAddress = (a) => state.ruins.find((r) => r.address === a);
const mmss = (s) => `${two(Math.floor(s / 60))}:${two(s % 60)}`;
const durationText = (s) => `${Math.floor(s / 3600) ? Math.floor(s / 3600) + ' h ' : ''}${Math.floor(s % 3600 / 60)} min ${s % 60} s`;
function ruinRow(a) {
  return `<div class="continuous-inspector__list-row"><button type="button">Ruines d’événement ${a}</button><div class="continuous-inspector__list-actions">`
    + `<button type="button" class="ruin-debris" data-a="${a}" aria-label="Récupérer les débris"></button></div></div>`;
}
// --- Scan des Errants : structure relevée sur le vrai jeu le 2026-12-02 (voir app/errant_scan.py) ---
const errZoneRows = (sector, zone) => (state.errant_rows || []).filter((r) => r.address[0] === sector && ruinZoneOf(r.address) === zone);
function errRow(r) {
  const avatar = r.faction ? `<img src="/assets/thumbs/${r.faction}-01-executeur-48.webp?v=1" alt="Avatar de ${r.owner}">` : '';
  return `<div class="continuous-inspector__list-row"><button type="button" class="continuous-inspector__list-avatar">${avatar}</button>`
    + `<button type="button" class="err-name">${r.owner} [AI]</button><button type="button" class="err-line" data-a="${r.address}">${r.planet} · ${r.address}</button></div>`;
}
function errList(sector, zone, f) {
  if (!(state.errant_rows || []).length) return '';
  const all = f['Planètes Errants'] ? errZoneRows(sector, zone) : [];
  ui.errFresh = ui.errFresh || {};
  const head = `<div class="continuous-inspector__title"><h1>${all.length} éléments visibles</h1></div>`;
  if (state.errant_expire && !ui.errFresh[sector + zone]) {
    return head + '<p>La consultation de ce secteur a expiré. Rechargez-la manuellement.</p><button type="button" id="errreload">Recharger</button>';
  }
  const shown = all.slice(0, ui.errShown || 25);
  const more = all.length > shown.length ? '<button type="button" id="errmore">Afficher la suite</button>' : '';
  return head + `<section class="continuous-inspector__list">${shown.map(errRow).join('')}${more}</section>`;
}
function errDetail() {
  const r = (state.errant_rows || []).find((x) => x.address === ui.errSel);
  if (!r) return '';
  return `<section class="continuous-inspector__detail"><p class="continuous-inspector__address">${r.address}</p>`
    + `<button type="button" class="continuous-inspector__profile-name"><strong>${r.owner} [AI]</strong></button>`
    + `<div class="continuous-inspector__rankings"><button type="button" class="continuous-inspector__points"><span><small>Points du joueur</small><strong>${r.points_text}</strong></span></button></div></section>`;
}

// --- Sondage des Errants classés (GRAZI-166) : ligne d'Errant avec Flotte / Piliers / Sonde / Drone, Messagerie et rapports de sonde ---
const searchPool = () => [...state.ruins, ...(state.errant_rows || [])];
const errByAddress = (a) => (state.errant_rows || []).find((r) => r.address === a);
function probeRow(r) {
  const off = (flag) => (flag ? 'disabled' : '');
  return `<div class="continuous-inspector__list-row"><button type="button" class="continuous-inspector__list-avatar"></button>`
    + `<button type="button" class="err-name">${r.owner} [AI]</button><button type="button" class="err-line" data-a="${r.address}">${r.planet} · ${r.address}</button>`
    + '<button type="button" aria-label="Flotte"></button><button type="button" aria-label="Piliers"></button>'
    + `<button type="button" aria-label="Sonde" class="probe-sonde" data-a="${r.address}" ${off(r.sonde_off)}></button>`
    + `<button type="button" aria-label="Drone" class="probe-drone" data-a="${r.address}" ${off(r.drone_off)}></button></div>`;
}
function parisParts(ms) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat('fr-FR', {timeZone: 'Europe/Paris', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false}).formatToParts(new Date(ms)).map((p) => [p.type, p.value]));
  return {short: `${parts.day}/${parts.month} ${parts.hour}:${parts.minute}`, full: `${parts.day}/${parts.month}/${parts.year} ${parts.hour}:${parts.minute}`};
}
function mailModal() {
  if (!ui.mailOpen) return '';
  const msgs = (state.messages || []).filter((m) => m.ready_at <= Date.now() / 1000).sort((a, b) => b.ready_at - a.ready_at);
  const limit = ui.mailLimit || state.mail_limit || msgs.length;
  const more = msgs.length > limit ? '<button id="mail-more">Charger plus</button>' : '';
  const rows = msgs.slice(0, limit).map((m) => `<div class="message-inbox-row"><div class="message-inbox-line"><button type="button" class="message-inbox-open" data-id="${m.id}">${m.owner}</button>`
    + `<span class="message-inbox-target">${m.planet}</span><span class="message-inbox-coordinates"><button type="button">${m.address}</button></span>`
    + `<time>${parisParts(m.ready_at * 1000).short}</time><span class="sr-only">Espionnage : ${m.planet} ${m.address}</span></div></div>`).join('');
  const sel = msgs.find((m) => m.id === ui.mailSel);
  const lines = sel ? ['Fer', 'Cristal', 'Éther'].map((k) => `<div><dt>${k}</dt><dd>${int(sel.resources[k])}</dd></div>`).join('') : '';
  const reader = sel ? `<header class="message-reader-header"><h1 class="message-reader-subject">Rapport de sonde : ${sel.planet}</h1>`
    + `<div class="message-reader-identifiers"><span><span>Message</span><code>m-${sel.id}</code></span><span><span>Rapport</span><code>r-${sel.id}</code></span></div>`
    + `<div class="message-reader-date"><time>${parisParts(sel.ready_at * 1000).full}</time></div></header><dl class="message-report-resources">${lines}</dl>` : '';
  return '<div class="mail"><h2 class="message-banner-title"><span>Communication</span><button type="button" aria-label="Fermer" id="mail-close">x</button></h2>'
    + `<div role="tablist">${['Tout', 'Espionnage'].map((t) => `<button type="button" role="tab" class="mtab" aria-selected="${(ui.mailTab || 'Tout') === t}">${t}</button>`).join('')}</div>${rows}${more}${reader}</div>`;
}
function wireProbes() {
  const post = (url, body) => fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const toast = (text) => {  // même comportement que les refus du Drone de la Galaxie : empilés, 3 s chacun, un identique n'est pas répété
    if (ui.toasts.some((x) => x.text === text)) return;
    const t = {text};
    ui.toasts.push(t);
    setTimeout(() => { ui.toasts = ui.toasts.filter((x) => x !== t); render(); }, 3000);
  };
  document.querySelectorAll('.probe-drone').forEach((b) => b.onclick = async () => {
    const r = await (await post('/map/continuous/destination', {coords: b.dataset.a, action: 'DRONE'})).json();
    if (r.refused) toast(r.refused); else ui.report = r.report;
    render();
  });
  document.querySelectorAll('.probe-sonde').forEach((b) => b.onclick = async () => {
    const r = await (await post('/map/continuous/destination', {coords: b.dataset.a, action: 'SONDE'})).json();
    if (r.refused) toast(r.refused);
    render();
  });
  const mb = document.getElementById('mail-btn'); if (mb) mb.onclick = async () => { await load(); ui.mailOpen = true; render(); };
  const more = document.getElementById('mail-more');
  if (more) more.onclick = () => { ui.mailLimit = (ui.mailLimit || state.mail_limit) + state.mail_limit; render(); };
  const mc = document.getElementById('mail-close'); if (mc) mc.onclick = () => { ui.mailOpen = false; render(); };
  document.querySelectorAll('.mtab').forEach((t) => t.onclick = () => { ui.mailTab = t.textContent; render(); });
  document.querySelectorAll('.message-inbox-open').forEach((b) => b.onclick = () => { setTimeout(() => { ui.mailSel = +b.dataset.id; render(); }, state.mail_delay_ms || 0); });
}
function ruinPanel() {
  if (!state.ruins_on) return '';
  const tabs = ((state.errant_rows || []).length ? ['Ensemble', 'Planète sélectionnée', 'Secteurs'] : ['Ensemble', 'Secteurs']).map((n) => `<button type="button" role="tab" class="rtab" data-t="${n}" aria-selected="${(ui.ruinTab || 'Ensemble') === n}">${n}</button>`).join('');
  const f = ruinFilters(), changed = RUIN_FILTERS.filter((n) => !f[n]).length;
  const boxes = RUIN_FILTERS.map((n) => `<label><input type="checkbox" class="rfilter" data-n="${n}" ${f[n] ? 'checked' : ''}>${n}</label>`).join('');
  const menu = ui.ruinFilterOpen ? `<section aria-label="Filtres"><button type="button" aria-label="Fermer les filtres" id="rf-close">x</button>${boxes}`
    + '<label><input type="checkbox" id="rf-keep">Mémoriser mes filtres</label></section>' : '';
  const sector = ui.ruinSector || 'A', zone = ui.ruinZone || '1';
  const secteurs = (ui.ruinTab === 'Secteurs')
    ? `<div><select aria-label="Secteur" id="rsector">${SECTORS.map((x) => `<option value="${x}" ${x === sector ? 'selected' : ''}>${x}</option>`).join('')}</select>`
      + `<select aria-label="Sous-zone" id="rzone">${[1, 2, 3, 4, 5].map((z) => `<option value="${z}" ${String(z) === zone ? 'selected' : ''}>${z} · ${(z - 1) * 20}-${z * 20 - 1}</option>`).join('')}</select></div>`
      + (f['Ruines'] ? state.ruins.filter((r) => r.address[0] === sector && ruinZoneOf(r.address) === zone).map((r) => ruinRow(r.address)).join('') : '') + errList(sector, zone, f)
    : ui.ruinTab === 'Planète sélectionnée' ? errDetail()
    : (ui.ruinSelected ? (errByAddress(ui.ruinSelected) ? probeRow(errByAddress(ui.ruinSelected)) : ruinRow(ui.ruinSelected)) : '');
  const typed = (ui.ruinSearch || '').replace(/ /g, '').toUpperCase();
  const results = typed ? searchPool().filter((r) => r.address.replace(/ /g, '').startsWith(typed)).map((r) => `<li><button type="button" class="gres" data-a="${r.address}">${r.address}</button></li>`).join('') : '';
  return `<div role="tablist">${tabs}</div><button type="button" id="rfilters">Filtres${changed ? ' ' + changed : ''}</button>${menu}<ul aria-label="Résultats de recherche" id="gresults">${results}</ul>${secteurs}`;
}
function ruinDialog() {
  const a = ui.ruinDialog;
  if (!a) return '';
  const p = state.planets[state.active], stock = state.recyclers[p.name] || {}, units = Object.keys(stock).filter((u) => stock[u] > 0);
  const q = ui.ruinQty || {}, total = units.reduce((n, u) => n + (+q[u] || 0), 0), trip = (state.recycle_travel[p.name] || {})[a];
  const rows = units.map((u) => `<div class="urow"><span>${u}</span><span>Stock : ${stock[u]}</span><input type="text" placeholder="0" aria-label="Quantité ${u}" value="${q[u] || ''}" class="rq" data-u="${u}"></div>`).join('');
  const blocked = state.recycle_blocked || !total;
  return '<div class="ruin-dialog"><button type="button" aria-label="Fermer" id="rd-close">x</button><button type="button" id="rd-field">ACTIVER LE CHAMP DE FORCE</button>'
    + '<button type="button" id="rd-pillars">DÉSACTIVER LES PILIERS</button><h2>Moyen de lancement</h2>'
    + '<div><button type="button" class="operations-vector">Piliers</button><button type="button" class="operations-vector selected">Flotte</button></div><h2>Mission</h2>'
    + ['Attaque', 'Transport', 'Déploiement', 'Défense', 'Espionnage', 'Recyclage', 'Exploration', 'Forage'].map((m) => `<button type="button" class="operations-mission${m === 'Recyclage' ? ' selected fleet' : ''}">${m}</button>`).join('')
    + `<label>Cible</label><p><span>${a}</span></p><h3>2. Composition de la flotte</h3><section><h4>Appareils spécialisés</h4><button type="button" id="rd-max">Max</button>${rows}</section>`
    + '<button type="button" id="rd-general">Mobilisation générale</button><h3>3. Logistique et chargement</h3>'
    + `<span>Temps de trajet</span><span id="rd-travel">${total && trip != null ? durationText(trip) : '—'}</span>`
    + `<span>Heure d’arrivée</span><span id="rd-arrival">${total && trip != null ? new Date(Date.now() + trip * 1000).toLocaleTimeString('fr-FR') : '—'}</span>`
    + `<button type="button" id="rd-go" ${blocked ? 'disabled' : ''}>${blocked ? 'LANCEMENT BLOQUÉ' : 'LANCER LA FLOTTE'}</button></div>`;
}
function ruinOverlays() {
  if (!state.ruins_on) return '';
  const w = state.wave_popup;
  const popup = w ? `<div aria-label="Nouvelle vague détectée" style="position:fixed;inset:0;pointer-events:none"><article style="pointer-events:auto">`
    + '<button type="button" aria-label="Fermer l’alerte" id="wave-close">x</button><p>Ruée de ruines</p><h2>Nouvelle vague détectée</h2>'
    + `<dl><div><dt>Champs de ruines apparus</dt><dd>${w.count}</dd></div><div><dt>Début de vague</dt><dd>10:00</dd></div><div><dt>Fin de vague au plus tard</dt><dd>11:00</dd></div></dl>`
    + '<button type="button">Plus tard</button><button type="button">Ouvrir la galaxie</button></article></div>' : '';
  const r = state.ruins_rules;
  const rules = ui.rulesOpen ? '<div role="dialog" aria-label="Apparitions"><button type="button" aria-label="Fermer" id="ev-close">x</button><h2>Apparitions</h2>'
    + `<div><span><svg width="8" height="8"></svg>Ruines par vague</span><span>${r.per_wave}</span></div><div><span><svg width="8" height="8"></svg>Cadence</span><span>${r.cadence}</span></div>`
    + `<div><span><svg width="8" height="8"></svg>Plafond</span><span>${r.ceiling} recycleurs par mission</span></div><div><span><svg width="8" height="8"></svg>Durée d’affichage</span><span>${r.display}</span></div></div>` : '';
  return popup + ruinDialog() + rules;
}
function ruinEvents() {
  if (!state.ruins_on || ui.missionTab !== 'events') return '';
  const card = '<button type="button" id="ev-card">Événement · Actif Ruée de Ruines 29/11/2026 01:00 UTC+1 - 04/12/2026 01:00 UTC+1</button>';
  const open = ui.eventOpen ? `<section><h4>Apparitions</h4><span>Cadence · ${state.ruins_rules.cadence}</span><button type="button" id="ev-rules">APPARITIONS</button></section>` : '';
  return card + open;
}
function ruinTip(event) {
  let tip = document.getElementById('ruin-tip');
  const a = ui.ruinSelected, ruin = a && ruinByAddress(a);
  if (!ruin) { if (tip) tip.remove(); return; }
  if (!tip) { tip = document.createElement('div'); tip.id = 'ruin-tip'; document.body.appendChild(tip); }
  const left = Math.max(0, Math.round((ruin.expire - Date.now() / 1000)));
  tip.innerHTML = `<strong>Champ de ruines événementiel</strong><span>Expire dans ${mmss(left)}</span><span>Maximum : ${ruin.maximum} recycleurs</span>`;
}
function wireRuins() {
  if (!state.ruins_on) return;
  wireProbes();
  const post = (url, body) => fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  document.querySelectorAll('.rtab').forEach((b) => b.onclick = () => {
    ui.ruinTab = b.dataset.t; ui.errShown = 25;
    if (state.errant_expire === 'retour' && b.dataset.t === 'Secteurs') ui.errFresh = {};  // vrai jeu : la consultation expire aussi entre deux lectures
    render();
  });
  document.querySelectorAll('.err-line').forEach((b) => b.onclick = () => { ui.errSel = b.dataset.a; ui.ruinTab = 'Planète sélectionnée'; render(); });
  document.querySelectorAll('.err-name').forEach((b) => b.onclick = () => post('/api/_forbidden', {what: 'fiche du joueur : ' + b.textContent}));
  const errMore = document.getElementById('errmore'); if (errMore) errMore.onclick = () => { ui.errShown = (ui.errShown || 25) + 25; render(); };
  const errReload = document.getElementById('errreload'); if (errReload) errReload.onclick = () => { ui.errFresh[(ui.ruinSector || 'A') + (ui.ruinZone || '1')] = true; render(); };
  const fb = document.getElementById('rfilters'); if (fb) fb.onclick = () => { ui.ruinFilterOpen = !ui.ruinFilterOpen; render(); };
  const fc = document.getElementById('rf-close'); if (fc) fc.onclick = () => { ui.ruinFilterOpen = false; render(); };
  document.querySelectorAll('.rfilter').forEach((i) => i.onchange = () => { ruinFilters()[i.dataset.n] = i.checked; setTimeout(render, 0); });
  const sc = document.getElementById('rsector'); if (sc) sc.onchange = () => { ui.ruinSector = sc.value; ui.errShown = 25; render(); };
  const zn = document.getElementById('rzone'); if (zn) zn.onchange = () => { ui.ruinZone = zn.value; ui.errShown = 25; render(); };
  const search = document.querySelector('input[aria-label="Recherche de destination"]');
  if (search) {
    search.value = ui.ruinSearch || '';
    search.oninput = () => { ui.ruinSearch = search.value; const typed = search.value.replace(/ /g, '').toUpperCase();
      document.getElementById('gresults').innerHTML = typed ? searchPool().filter((r) => r.address.replace(/ /g, '').startsWith(typed)).map((r) => `<li><button type="button" class="gres" data-a="${r.address}">${r.address}</button></li>`).join('') : '';
      document.querySelectorAll('.gres').forEach((b) => b.onclick = pickResult); };
  }
  const pickResult = (e) => { ui.ruinSelected = e.currentTarget.dataset.a; ui.ruinSearch = ''; ui.ruinTab = 'Ensemble'; render(); };
  document.querySelectorAll('.gres').forEach((b) => b.onclick = pickResult);
  document.querySelectorAll('.ruin-debris').forEach((b) => b.onclick = () => { ui.ruinDialog = b.dataset.a; ui.ruinQty = {}; render(); });
  const main = document.querySelector('main'); if (main) main.onmousemove = ruinTip;
  const wc = document.getElementById('wave-close'); if (wc) wc.onclick = async () => { await post('/api/wave_popup_close', {}); await load(); };
  const rdc = document.getElementById('rd-close'); if (rdc) rdc.onclick = () => { ui.ruinDialog = null; render(); };
  ['rd-field', 'rd-pillars', 'rd-general'].forEach((id) => { const b = document.getElementById(id); if (b) b.onclick = () => post('/api/_forbidden', {what: b.textContent}); });
  const p = state.planets[state.active], stock = state.recyclers[p.name] || {};
  const refresh = () => {  // met à jour trajet et bouton sans redessiner (le champ garde le focus)
    const a = ui.ruinDialog, q = ui.ruinQty || {}, total = Object.keys(q).reduce((n, u) => n + (+q[u] || 0), 0), trip = (state.recycle_travel[p.name] || {})[a];
    document.getElementById('rd-travel').textContent = total && trip != null ? durationText(trip) : '—';
    document.getElementById('rd-arrival').textContent = total && trip != null ? new Date(Date.now() + trip * 1000).toLocaleTimeString('fr-FR') : '—';
    const go = document.getElementById('rd-go'), blocked = state.recycle_blocked || !total;
    go.disabled = blocked; go.textContent = blocked ? 'LANCEMENT BLOQUÉ' : 'LANCER LA FLOTTE';
  };
  document.querySelectorAll('.rq').forEach((i) => i.oninput = () => { ui.ruinQty = ui.ruinQty || {}; ui.ruinQty[i.dataset.u] = i.value.replace(/[^0-9]/g, ''); refresh(); });
  const mx = document.getElementById('rd-max'); if (mx) mx.onclick = () => {
    ui.ruinQty = ui.ruinQty || {};
    const ruin = ruinByAddress(ui.ruinDialog);
    Object.keys(stock).filter((u) => stock[u] > 0).forEach((u) => { ui.ruinQty[u] = String(Math.min(stock[u], state.max_beyond_ruin ? stock[u] : (ruin ? 999 : stock[u]))); });
    document.querySelectorAll('.rq').forEach((i) => { i.value = ui.ruinQty[i.dataset.u] || ''; }); refresh();
  };
  const go = document.getElementById('rd-go');
  if (go) go.onclick = async () => {
    const q = ui.ruinQty || {};
    for (const u of Object.keys(q)) if (+q[u]) await post('/api/recycle', {planet: p.name, address: ui.ruinDialog, unit: u, count: +q[u]});
    ui.ruinDialog = null; await load();
  };
  const ec = document.getElementById('ev-card'); if (ec) ec.onclick = () => { ui.eventOpen = !ui.eventOpen; render(); };
  const er = document.getElementById('ev-rules'); if (er) er.onclick = () => { ui.rulesOpen = true; render(); };
  const ex = document.getElementById('ev-close'); if (ex) ex.onclick = () => { ui.rulesOpen = false; render(); };
}
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && ui.rulesOpen) { ui.rulesOpen = false; render(); } });
// Vrai jeu (code public du 16/12/2026) : les évènements et leurs missions sont gardés dans la mémoire de l'onglet.
const RUNTIME_KEY = 'aleryos:runtime-events-cache:v1';
function cacheEvents() {
  if (!Array.isArray(state.runtime_events)) return;
  sessionStorage.setItem(RUNTIME_KEY, JSON.stringify({ contextKey: 'mock', entries: state.runtime_events, fetchedAt: Date.now() }));
}
async function load() { state = await (await fetch('/api/state')).json(); cacheEvents(); render(); }
setInterval(() => {  // la durée de retour affichée avance en direct (le texte seul change, comme dans une page à compteur)
  const clock = document.getElementById('recall-clock');
  if (state && clock && state.movements[ui.recallDialog]) clock.textContent = returnText(state.movements[ui.recallDialog]);
}, 250);
window.addEventListener('popstate', render);
document.getElementById('refuse').onclick = () => document.getElementById('cookies').remove();
load();
</script></body></html>"""


def _seconds(text: str) -> float:
    """« 10 h 43 min » → 38580 ; « 4 j 18 h » ; « 15h 36m » ; « 5.00s » (durées des cartes du faux jeu)."""
    units = {"j": 86400, "h": 3600, "min": 60, "m": 60, "s": 1}
    return float(sum(float(n) * units[u] for n, u in re.findall(r"(\d+(?:\.\d+)?)\s*(j|h|min|m|s)", text or ""))) or 3600.0


def create_mock_game() -> FastAPI:
    app = FastAPI()
    app.state.game = initial_state()

    def _denied() -> bool:
        g = app.state.game
        return g["require_auth"] and not g["logged_in"]

    @app.get("/", response_class=HTMLResponse)
    async def login_page():
        g = app.state.game
        if g["require_auth"] and g["logged_in"]:
            return RedirectResponse("/servers")
        return LOGIN_PAGE

    @app.post("/api/login")
    async def login(request: Request):
        g, body = app.state.game, await request.json()
        g["login_attempts"] += 1
        if body.get("password") != "good-password":
            raise HTTPException(401, "identifiants invalides")
        g["logged_in"] = True
        return {"ok": True}

    @app.get("/servers", response_class=HTMLResponse)
    async def servers():
        return RedirectResponse("/") if _denied() else SERVERS

    @app.get("/game/asterion/{section}", response_class=HTMLResponse)
    async def page(section: str):
        return RedirectResponse("/") if _denied() else PAGE

    def _settle_pillars(g: dict) -> None:
        """Un changement de Piliers arrivé à son heure devient effectif."""
        for st in g["pillars"].values():
            if st.get("pending") and st["pending"]["end"] <= time.time():
                st["closed"], st["pending"] = st["pending"]["to"] == "close", None

    @app.get("/api/state")
    async def get_state():
        g = app.state.game
        _settle_pillars(g)
        return {**g, "planets": [{k: v for k, v in p.items()} for p in g["planets"]]}

    @app.post("/api/pillar")
    async def pillar(request: Request):
        """Confirmation dans « Gérer les Piliers » : changement effectif dans 1 h ; refusé au-delà de 2 planètes fermées
        (le jeu compte au clic : une réouverture en cours libère la place)."""
        g, body = app.state.game, await request.json()
        _settle_pillars(g)
        pl = g["pillars"]
        st = pl.setdefault(body["planet"], {"closed": False, "pending": None})
        g["actions"].append({"kind": "pillar", "planet": body["planet"], "to": body["to"]})
        if g["pillar_no_effect"]:
            return {"ok": True}
        if st["pending"]:
            return {"refused": "Un changement de statut est déjà en cours."}
        if body["to"] == "close":
            def counted(s: dict) -> bool:
                return (s["closed"] and not (s["pending"] and s["pending"]["to"] == "open")) or bool(s["pending"] and s["pending"]["to"] == "close")
            if sum(1 for name, s in pl.items() if name != body["planet"] and counted(s)) >= 2:
                return {"refused": "Vous ne pouvez pas désactiver les Piliers de plus de 2 planètes en même temps."}
        st["pending"] = {"to": body["to"], "end": time.time() + 3600}
        return {"ok": True}

    @app.post("/api/_room")
    async def set_room(request: Request):
        """Crochet de test : place restante des entrepôts d'une planète ({"planet", "room": {ressource: quantité}})."""
        body = await request.json()
        next(p for p in app.state.game["planets"] if p["name"] == body["planet"])["room"] = body["room"]
        return {"ok": True}

    @app.post("/api/_pillars")
    async def set_pillars(request: Request):
        """Crochet de test : état des Piliers ({planète: {"closed", "pending_to", "end_in"}}) et clic sans effet."""
        body, g = await request.json(), app.state.game
        if "no_effect" in body:
            g["pillar_no_effect"] = body["no_effect"]
        for name, units in (body.get("units") or {}).items():  # unités au sol par planète (Piliers) : {planète: {unité: effectif}}
            next(pl for pl in g["planets"] if pl["name"] == name)["units"]["PILLARS"].update(units)
        if "static_capacity" in body:
            g["pillar_static_cap"] = body["static_capacity"]  # vrai jeu 05/12 : la soute affichée ne suit pas la sélection
        for name, p in (body.get("planets") or {}).items():
            pending = {"to": p["pending_to"], "end": time.time() + p.get("end_in", 3600)} if p.get("pending_to") else None
            g["pillars"][name] = {"closed": bool(p.get("closed")), "pending": pending}
        return {"ok": True}

    @app.post("/api/select")
    async def select(request: Request):
        body = await request.json()
        app.state.game["active"] = int(body["index"])
        return {"ok": True}

    @app.post("/api/upgrade")
    async def upgrade(request: Request):
        g, body = app.state.game, await request.json()
        planet = g["planets"][g["active"]]
        research = body.get("kind") == "tech"
        items = g["tech"] if research else planet["buildings"]
        item = next((i for i in items if i["name"] == body["name"]), None)
        if item is None:
            raise HTTPException(404)
        busy = g["research_busy"] if research else planet["busy"]
        if busy or not all(planet["stocks"][k] >= v for k, v in item["costs"].items()):
            raise HTTPException(409, "indisponible")
        if not g["no_debit"]:
            for k, v in item["costs"].items():
                planet["stocks"][k] -= v
        item["pending"] = True  # le niveau n'augmente qu'à la fin de la construction (voir _complete)
        end = time.time() + (g.get("queue_seconds") or _seconds(item["duration"]))  # fin de la file, affichée dans la bannière
        if research:
            g["research_busy"] = True
            g["research_end"] = end
        else:
            planet["busy"] = True
            planet["queue_end"] = end
        g["actions"].append({"kind": "research" if research else "building", "planet": planet["name"], "name": item["name"], "level_after": item["level"] + 1})
        if g["popup_after_click"]:
            g["popup"] = True
        return {"ok": True}

    def _prod_item(section: str, name: str):
        planet = app.state.game["planets"][app.state.game["active"]]
        item = next((i for i in planet["prod"] if i["section"] == section and i["name"] == name), None)
        if item is None:
            raise HTTPException(404)
        return planet, item

    def _afford(planet, item) -> int:
        rates = item.get("rates", item["costs"])
        maximum = int(min(planet["stocks"][k] // v for k, v in rates.items() if v > 0))
        return min(maximum, item.get("maximum", maximum))

    @app.post("/api/ship_mode")
    async def ship_mode(request: Request):
        app.state.game["ship_mode"] = (await request.json())["mode"]
        return {"ok": True}

    @app.post("/api/affordable")
    async def affordable(request: Request):
        body = await request.json()
        planet, item = _prod_item(body["section"], body["name"])
        return {"count": _afford(planet, item)}

    @app.post("/api/produce")
    async def produce(request: Request):
        g, body = app.state.game, await request.json()
        planet, item = _prod_item(body["section"], body["name"])
        qty = int(body["qty"])
        if qty < 1 or qty > _afford(planet, item):
            raise HTTPException(409, "ressources insuffisantes")
        if body["section"] == "ship" and g["ship_mode"] != "construction":
            raise HTTPException(409, "mode Assemblages : composants requis")
        if not g["no_debit"]:
            for k, v in item.get("rates", item["costs"]).items():
                planet["stocks"][k] -= int(v * qty)
        if g["no_debit"]:
            pass  # clic sans aucun effet visible : ni débit, ni file d'attente
        elif body["section"] == "population" or g.get("slow_build"):
            item["queue"] += qty  # entraînement ou fabrication longue : l'effectif n'augmente qu'à la fin (voir _complete)
        else:
            item["owned"] += qty
        g["actions"].append({"kind": "production", "section": body["section"], "planet": planet["name"], "name": item["name"],
                             "qty": qty, "mode": g["ship_mode"] if body["section"] == "ship" else None})
        if g["popup_after_click"]:
            g["popup"] = True
        return {"ok": True}

    @app.post("/api/_galaxy")
    async def set_galaxy(request: Request):
        app.state.game["galaxy"] = (await request.json())["rows"]
        return {"ok": True}

    @app.post("/api/_recall")
    async def set_recall(request: Request):
        app.state.game["recall"].update(await request.json())
        return {"ok": True}

    @app.post("/api/recall")
    async def recall(request: Request):
        """Confirmation du retour d'une flotte : la flotte devient un « Retour » qui arrive dans la durée affichée."""
        g = app.state.game
        index = int((await request.json())["index"])
        move = g["movements"][index]
        now = time.time()
        seconds = g["recall"]["return_seconds"] if g["recall"]["mode"] == "constant" else max(1, round(now - move["start"]))
        g["actions"].append({"kind": "recall", "index": index, "duration": seconds, "at": now})
        if not g["recall"]["no_effect"]:
            move.update({"type": "Retour", "start": now, "end": now + seconds, "origin": move["destination"], "destination": move["origin"]})
        return {"ok": True}

    @app.post("/api/_movements")
    async def set_movements(request: Request):
        app.state.game["movements"] = (await request.json())["movements"]
        return {"ok": True}

    @app.post("/api/_exp")
    async def set_exp(request: Request):
        body = await request.json()
        g = app.state.game
        exp = g["exp"]
        for key in ("daily", "daily_max", "active", "active_max", "no_effect", "models", "seconds", "hide_missions", "cap", "weights", "away_cards", "fleet_models"):
            if key in body:
                exp[key] = body[key]
        if "shift_missions" in body:  # explorations en retard : leur fin affichée recule
            for m in exp.get("missions", []):
                m["end"] += body["shift_missions"]
        if "return_missions" in body:  # explorations rentrées : retire les cartes dont la fin est passée et libère les places
            now = time.time()
            done = [m for m in exp.get("missions", []) if m["end"] <= now]
            exp["missions"] = [m for m in exp.get("missions", []) if m["end"] > now]
            exp["active"] = max(0, exp["active"] - len(done))
        if "map_api" in body:
            g["map"]["api"] = body["map_api"]
        for key in ("page_size", "list_dead"):  # pagination de la carte : objets par réponse ; liste qui ne répond plus
            if "map_" + key in body:
                g["map"][key] = body["map_" + key]
        for index, by_method in (body.get("units") or {}).items():
            for method, units in by_method.items():
                g["planets"][int(index)]["units"][method].update(units)
        return {"ok": True}

    ZOOM_RADII = (300, 1000, 4000, 20000)  # demi-largeur de la fenêtre visible (unités de carte) selon le cran de zoom

    def window_objects(g: dict, zoom: int, body: dict) -> list[dict]:
        """Objets de la fenêtre visible (planètes, brèches, errants, mines, emplacements libres en dernier, comme le vrai serveur)."""
        positions, breaches = g["map"]["positions"], g["map"]["breaches"]
        cx, cy = positions.get(g["planets"][g["active"]]["coords"], [0, 0])
        radius = ZOOM_RADII[zoom]
        cx += round(body.get("dx", 0) * radius * 0.32)
        cy += round(body.get("dy", 0) * radius * 0.32)

        def inside(x, y, r=radius):
            return abs(x - cx) <= r and abs(y - cy) <= r

        objects = [{"kind": "PLANET", "address": c, "positionMilli": [x * 1000, y * 1000]} for c, (x, y) in positions.items() if inside(x, y)]
        objects += [{"kind": "BREACH", "address": a, "positionMilli": [x * 1000, y * 1000]} for a, x, y in breaches if inside(x, y)]
        objects += [{"kind": "PVE_PLANET", "address": a, "name": n, "positionMilli": [x * 1000, y * 1000]}
                    for a, n, x, y in g["map"]["errants"] if inside(x, y)]
        objects += [{"kind": "MINING", "address": a, "name": "Planete miniere", "miningResourceType": r, "capabilities": ["MINING", "ESPIONAGE"],
                     "positionMilli": [x * 1000, y * 1000]} for a, r, x, y in g["mining"]["mines"] if inside(x, y)]
        objects += [{"kind": "FREE_SLOT", "address": a, "positionMilli": [x * 1000, y * 1000], "capabilities": ["COLONIZE", "EXCAVATION"]}
                    for a, x, y in g["map"]["free"] if inside(x, y)]
        return objects

    @app.post("/map/continuous/window")
    async def map_window(request: Request):
        """Fenêtre visible de la carte, comme le vrai serveur : DETAIL (objets et positions) de près, SUMMARY de loin.
        Avec `map.page_size`, seuls les premiers objets sont livrés et `pagination.nextAfterRef` donne la suite (25 sur le vrai jeu)."""
        g, body = app.state.game, await request.json()
        zoom = max(0, min(3, int(body.get("zoom", 1))))
        positions, breaches = g["map"]["positions"], g["map"]["breaches"]
        cx, cy = positions.get(g["planets"][g["active"]]["coords"], [0, 0])
        radius = ZOOM_RADII[zoom]
        cx += round(body.get("dx", 0) * radius * 0.32)
        cy += round(body.get("dy", 0) * radius * 0.32)

        def inside(x, y, r=radius):
            return abs(x - cx) <= r and abs(y - cy) <= r

        objects = window_objects(g, zoom, body)
        free = g["map"]["free"]
        free_rows = [a for a, x, y in free if inside(x, y, radius if g["map"]["api"] else ZOOM_RADII[2])]
        detail = zoom <= 2 and g["map"]["api"]
        # Sans le détail (secours), la liste « Ensemble » montre quand même les brèches proches
        rows = [a for a, x, y in breaches if inside(x, y, radius if g["map"]["api"] else ZOOM_RADII[2])]
        bounds = [[(cx - radius) * 1000, (cy - radius) * 1000], [(cx + radius) * 1000, (cy + radius) * 1000]]
        size = g["map"].get("page_size")
        projection = {"mode": "DETAIL" if detail else "SUMMARY", "boundsMilli": bounds, "objects": objects if detail else [],
                      "summary": {"freePlanets": sum(1 for o in objects if o["kind"] == "FREE_SLOT")}}
        if detail and size:
            projection.update(windowId=str(time.monotonic_ns()), generation=1)
            projection["pagination"] = {"nextAfterRef": str(size) if len(objects) > size else None, "total": len(objects)}
            projection["objects"] = objects[:size]
        return {"success": True, "rows": rows, "free_rows": free_rows, "projection": projection}

    @app.post("/map/continuous/list/page")
    async def map_list_page(request: Request):
        """Portion suivante de la liste (chargée quand le joueur descend la liste), après la référence `afterRef`."""
        g, body = app.state.game, await request.json()
        if g["map"].get("list_dead"):
            raise HTTPException(503, "liste indisponible")
        g["map"]["list_pages"] = g["map"].get("list_pages", 0) + 1
        objects = window_objects(g, max(0, min(3, int(body.get("zoom", 1)))), body)
        start, size = int(body["afterRef"]), g["map"]["page_size"]
        end = start + size
        return {"success": True, "windowId": body.get("windowId"), "generation": body.get("generation"),
                "objects": objects[start:end], "nextAfterRef": str(end) if end < len(objects) else None}

    @app.post("/map/continuous/destination")
    async def destination(request: Request):
        """Clic sur Drone ou Sonde d'une ligne de la Galaxie : message (piliers fermés, refus), rapport de drone, ou envoi d'une sonde
        dont le rapport arrive dans la Messagerie (`sonde_delay` secondes plus tard)."""
        g, body = app.state.game, await request.json()
        row = next((r for r in g["galaxy"] if r["coords"] == body["coords"]), None)
        if row is None:  # planète d'Errant du scan (liste « Ensemble » après une recherche d'adresse)
            found = next(r for r in g["errant_rows"] if r["address"] == body["coords"])
            row = {**found, "coords": found["address"]}
        sonde = body.get("action") == "SONDE"
        g["actions"].append({"kind": "sonde" if sonde else "drone", "target": row["coords"], "planet": row["planet"]})
        if row.get("closed") and not sonde:
            return {"refused": "Impossible d'atteindre la cible : les piliers de la colonie de destination sont désactivés."}
        if row.get("refuse"):
            return {"refused": row["refuse"]}
        resources = row.get("spy") or {"Fer": 0, "Cristal": 0, "Éther": 0}
        if sonde:
            mails = g.setdefault("messages", [])
            mails.append({"id": len(mails) + 1, "owner": row.get("owner") or row.get("player", ""), "planet": row["planet"], "address": row["coords"],
                          "resources": resources, "ready_at": time.time() + row.get("sonde_delay", 0)})
            return {"launched": True}
        return {"report": {"planet": row["planet"], "resources": resources}}

    @app.post("/api/_spy_delete")
    async def spy_delete(request: Request):
        app.state.game["actions"].append({"kind": "spy_delete", "planet": (await request.json())["planet"]})
        return {"ok": True}

    @app.post("/api/_zoom")
    async def zoom_level(request: Request):
        app.state.game["actions"].append({"kind": "zoom", "level": (await request.json())["level"]})
        return {"ok": True}

    @app.post("/api/explore")
    async def explore(request: Request):
        g, body = app.state.game, await request.json()
        exp, planet = g["exp"], g["planets"][g["active"]]
        copies = int(body["copies"])
        units = {k: int(v) for k, v in body["units"].items() if int(v) > 0}
        avail = planet["units"][body["method"]]
        if (not units or exp["daily"] + copies > exp["daily_max"] or exp["active"] + copies > exp["active_max"]
                or any(q * copies > avail.get(n, 0) for n, q in units.items())):
            raise HTTPException(409, "exploration refusée")
        if exp["no_effect"]:
            return {"ok": True}  # clic sans effet visible : le compteur ne bouge pas
        exp["daily"] += copies
        exp["active"] += copies
        for _ in range(copies):  # une carte « Missions en cours » par exploration ; fin = durée choisie (ou `seconds` imposé par le test)
            exp.setdefault("missions", []).append({"origin": planet["name"], "origin_coords": planet["coords"], "target": body["target"],
                                                   "units": sum(units.values()), "composition": units, "end": time.time() + (exp.get("seconds") or int(body["duration"]) * 3600)})
        for n, q in units.items():
            avail[n] -= q * copies
        g["actions"].append({"kind": "exploration", "planet": planet["name"], "method": body["method"], "target": body["target"],
                             "units": units, "copies": copies, "duration": int(body["duration"])})
        return {"ok": True}

    @app.post("/api/excavate")
    async def excavate(request: Request):
        """« Lancer la fouille » : refusée si l'équipe, les places ou le site ne conviennent pas (comme le vrai jeu)."""
        g, body = app.state.game, await request.json()
        exc, planet = g["exc"], g["planets"][g["active"]]
        units = {k: int(v) for k, v in body["units"].items() if int(v) > 0}
        avail = planet["units"]["EXCAVATION"]
        if (not 1 <= sum(units.values()) <= 5000 or len(exc["active"]) >= exc["max"]
                or any(q > avail.get(n, 0) for n, q in units.items())
                or any(a["site"] == body["target"] for a in exc["active"]) or (body["mira"] and exc["mira_busy"])):
            raise HTTPException(409, "fouille refusée")
        if exc["no_effect"]:
            return {"ok": True}  # clic sans effet visible : le compteur ne bouge pas
        for n, q in units.items():
            avail[n] -= q
        hours = int(body["hours"])
        exc["active"].append({"origin": planet["name"], "site": body["target"], "name": f"Site {body['target']}", "hours": hours,
                              "end": time.time() + hours * 3600 * (1 - (exc["mira_cut"] if body["mira"] else 0))})  # Mira réduit la durée
        exc["mira_busy"] = exc["mira_busy"] or bool(body["mira"])
        g["actions"].append({"kind": "excavation", "planet": planet["name"], "target": body["target"], "units": units,
                             "hours": hours, "mira": bool(body["mira"])})
        return {"ok": True}

    @app.post("/api/transport")
    async def transport(request: Request):
        """« Lancer » un transport : débite la planète active ; les Piliers créditent la destination tout de suite, la Flotte non."""
        g, body = app.state.game, await request.json()
        planet = g["planets"][g["active"]]
        cargo = {k: int(v) for k, v in body["cargo"].items() if int(v) > 0}
        dest = next((p for p in g["planets"] if p["coords"] == body["target"]), None)
        closed = (g["pillars"].get(planet["name"]) or {}).get("closed")
        room = (dest or {}).get("room") or {}  # place restante des entrepôts de la cible (crochet /api/_room)
        if dest is None or not cargo or any(planet["stocks"][k] < v for k, v in cargo.items()) or (body["method"] == "PILLARS" and closed) \
                or any(v > room.get(k, v) for k, v in cargo.items()):
            raise HTTPException(409, "transport refusé")
        for k, v in cargo.items():
            planet["stocks"][k] -= v
            if body["method"] == "PILLARS":
                dest["stocks"][k] += v
        if body["method"] == "FLEET":
            g["exc"]["other_missions"] += 1
            if g.get("flight_times"):
                move = _movement("Déploiement" if body.get("mission") == "DEPLOY" else "Transport", (planet["name"], planet["coords"], "KameGrazi"),
                                 (dest["name"], dest["coords"], "KameGrazi"))
                units = sum(int(q or 0) for q in body["units"].values())
                move.update(start=time.time(), end=time.time() + g["flight_times"][body["target"]], units=f"{units} U")
                g["movements"].append(move)
        g["actions"].append({"kind": "deployment" if body.get("mission") == "DEPLOY" else "transport", "planet": planet["name"], "target": dest["name"], "method": body["method"],
                             "cargo": cargo, "units": body["units"]})
        return {"ok": True}

    @app.post("/api/mine")
    async def mine(request: Request):
        """« Lancer la flotte » en mission Forage : refusé si la cible n'est pas une planète minière ou si elle est déjà forée."""
        g, body = app.state.game, await request.json()
        m, planet = g["mining"], g["planets"][g["active"]]
        if body["target"] not in [a for a, _r, _x, _y in m["mines"]] or any(a["site"] == body["target"] for a in m["active"]):
            raise HTTPException(409, "forage refusé")
        if m["no_effect"]:
            return {"message": None}
        m["active"].append({"origin": planet["name"], "origin_coords": planet["coords"], "site": body["target"], "phase": "aller",
                            "end": time.time() + 730})
        drill = body.get("drill", "foreuse")
        if m["drills"].get(drill, 0) <= 0:
            raise HTTPException(409, "aucun engin")
        m["drills"][drill] -= 1  # l'engin part avec la flotte
        g["actions"].append({"kind": "mining", "planet": planet["name"], "target": body["target"], "miners": int(body["miners"]),
                             "drill": drill})
        return {"message": "Flotte en route : mission Forage."}

    @app.post("/api/_mine")
    async def set_mine(request: Request):
        """Crochet de test : forages (phase aller|extraction|retour, « end_in » secondes), planètes minières, clic sans effet."""
        body, m = await request.json(), app.state.game["mining"]
        if "active" in body:
            m["active"] = [{"origin_coords": "M69 38 06", **a, "end": time.time() + a.get("end_in", 600)} for a in body["active"]]
        for key in ("mines", "no_effect", "drills"):
            if key in body:
                m[key] = body[key]
        return {"ok": True}

    @app.post("/api/claim")
    async def claim(request: Request):
        """« Récupérer » d'une mission (ou d'une quête) dont l'objectif est atteint."""
        g, body = app.state.game, await request.json()
        item = g[body["list"]][int(body["index"])]
        if item["claimed"] or item["progress"] < item["goal"]:
            raise HTTPException(409, "rien à récupérer")
        item["claimed"] = True
        g["actions"].append({"kind": "claim", "list": body["list"], "name": item["name"]})
        return {"message": "5 Astrium et 5 XP réclamés."}

    @app.post("/api/dquest")
    async def daily_quest(request: Request):
        """Accepter, actualiser ou récupérer une carte de quête quotidienne (limites du jeu : 5 / 3 / 2 cartes occupées)."""
        g, body = app.state.game, await request.json()
        d, card = g["daily"], g["daily"]["cards"][int(body["index"])]
        busy = sum(1 for c in d["cards"] if c["status"] in ("Active", "Réussie"))
        act = body["action"]
        if act == "accept" and card["status"] == "Disponible" and d["accepted"] < 5 and busy < 2:
            card["status"], d["accepted"] = "Active", d["accepted"] + 1
            card["title"] = card.get("title_after", card["title"])  # vrai jeu : une carte de points acceptée affiche la valeur calculée à la place du %
            if card["progress"] >= card["goal"]:
                card["status"] = "Réussie"
        elif act == "reroll" and card["status"] == "Disponible" and d["rerolls"] < 3 and d["pool"]:
            card.update(title=d["pool"].pop(0), progress=0, goal=5)
            d["rerolls"] += 1
        elif act == "claim" and card["status"] == "Réussie":
            card["status"] = "Réclamée"
        else:
            raise HTTPException(409, "action refusée")
        g["actions"].append({"kind": "dquest", "verb": act, "title": card["title"]})
        return {"ok": True}

    @app.post("/api/_daily")
    async def set_daily(request: Request):
        app.state.game["daily"] = await request.json()
        return {"ok": True}

    @app.post("/api/token")
    async def token(request: Request):
        """« +1 jeton » ou « Max. » sur la technologie prioritaire."""
        g, body = app.state.game, await request.json()
        a = g["alliance"]
        tech = next(t for t in a["techs"] if t["name"] == a["priority"])
        count = a["tokens"] if body["count"] == "max" else 1
        if count <= 0 or tech["need"] <= 0:
            raise HTTPException(409, "aucun jeton à donner")
        if a["no_effect"]:
            return {"message": None}
        a["tokens"] -= count
        tech["progress"] += count
        g["actions"].append({"kind": "token", "tech": tech["name"], "count": count})
        return {"message": f"Don effectué : {count} jeton(s)."}

    @app.post("/api/_alliance")
    async def set_alliance(request: Request):
        body, a = await request.json(), app.state.game["alliance"]
        for key in ("tokens", "priority", "no_effect", "leader", "countdown", "hide_empty_countdown"):
            if key in body:
                a[key] = body[key]
        return {"ok": True}

    @app.post("/api/bonus")
    async def bonus(request: Request):
        """Clic sur « Bonus » : gain crédité, bouton retiré (prochain gain plus tard)."""
        g = app.state.game
        if not g["bonus"]:
            raise HTTPException(409, "aucun bonus disponible")
        g["bonus"] = False
        g["actions"].append({"kind": "bonus", "planet": g["planets"][g["active"]]["name"]})
        return {"message": "Bonus récupéré (12 min) : +11 077 267 Fer, +7 989 190 Cristal, +2 823 034 Éther, +8 Astrium, +0 Échos."}

    @app.post("/api/_bonus")
    async def set_bonus(request: Request):
        app.state.game["bonus"] = bool((await request.json())["available"])
        return {"ok": True}

    @app.post("/api/hack")
    async def hack(request: Request):
        """« Lancer le piratage » : refusé (message) si les piliers de l'Errant sont fermés, sinon Naël part 30 minutes."""
        g, body = app.state.game, await request.json()
        h, planet = g["hack"], g["planets"][g["active"]]
        if h["busy"] or h["active"]:
            raise HTTPException(409, "Naël est indisponible")
        row = next((r for r in g["galaxy"] if r.get("coords") == body["target"]), None)
        g["actions"].append({"kind": "hack", "planet": planet["name"], "target": body["target"]})
        if row is not None and row.get("closed"):
            return {"refused": "Impossible d'atteindre la cible : les piliers de la colonie de destination sont désactivés."}
        if h["no_effect"]:
            return {"ok": True}
        h["active"] = {"origin": planet["name"], "origin_coords": planet["coords"], "target": body["target"],
                       "name": row["planet"] if row else body["target"], "end": time.time() + 1800}
        return {"ok": True}

    @app.post("/api/_account")
    async def set_account(request: Request):
        """Crochet de test : points du compte, rang, nombre de joueurs ; `hidden` fait disparaître le panneau de la page."""
        body, g = await request.json(), app.state.game
        g["account"] = {**g["account"], **body}
        return {"ok": True}

    @app.post("/api/_errants")
    async def set_errants(request: Request):
        """Crochet de test : Errants de la carte {owner, faction, planet, address, points}, consultation expirée au premier affichage."""
        body, g = await request.json(), app.state.game
        g["ruins_on"] = True  # le panneau Galaxie (onglets, filtres, secteurs) est celui de l'événement
        g["errant_expire"] = body.get("expire", False) or False  # vrai : expirée au premier affichage ; « retour » : aussi à chaque retour sur « Secteurs »
        g["galaxy"] = []  # la liste de base n'est pas affichée en même temps que celle des secteurs (vrai jeu : une seule liste)
        g["errant_rows"] = [{**r, "points_text": f"{r['points']:,}".replace(",", "\u202f")} for r in body.get("rows", [])]
        return {"ok": True}

    @app.post("/api/_ruins")
    async def set_ruins(request: Request):
        """Crochet de test : active l'événement (ruines {address, expire_in, maximum}, recycleurs par planète, trajets, pop-up)."""
        body, g = await request.json(), app.state.game
        g["ruins_on"] = True
        for key in ("recyclers", "recycle_travel", "recycle_blocked", "wave_popup", "ruins_rules"):
            if key in body:
                g[key] = body[key]
        if "ruins" in body:
            g["ruins"] = [{"address": r["address"], "expire": time.time() + r["expire_in"], "maximum": r.get("maximum", 4)} for r in body["ruins"]]
        return {"ok": True}

    @app.post("/api/_foundry")
    async def set_foundry(request: Request):
        """Crochet de test : attaques groupées affichées {target, address, in_s, resolving}, débris présents `debris_delay_s` secondes après
        l'engagement de la première, décalage d'horloge `skew` (s) de l'heure ISO, recycleurs par planète. `ops: []` retire la carte."""
        body, g = await request.json(), app.state.game
        if "ops" in body:  # sans `ops`, seuls les recycleurs changent : les attaques affichées restent
            now = time.time()
            ops = [{"target": o["target"], "address": o["address"], "engagement_at": now + o["in_s"], "resolving": o.get("resolving", False)} for o in body["ops"]]
            first = ops[0]["engagement_at"] if ops else now
            g["foundry"] = {"ops": ops, "debris_at": first + body.get("debris_delay_s", 0), "skew": body.get("skew", 0)} if ops else None
        if "recyclers" in body:
            g["recyclers"] = body["recyclers"]
        if "travel" in body and g["foundry"]:  # trajet (secondes) de chaque planète vers la cible, une fois les débris là
            g["foundry"]["travel"] = body["travel"]
        return {"ok": True}

    @app.post("/api/recycle")
    async def recycle(request: Request):
        """Lancement d'une flotte de recyclage : le stock de la planète baisse, l'envoi est noté dans les actions."""
        g, body = app.state.game, await request.json()
        stock = g["recyclers"].setdefault(body["planet"], {})
        if stock.get(body["unit"], 0) < body["count"]:
            return {"refused": "Stock insuffisant."}
        stock[body["unit"]] -= body["count"]
        g["actions"].append({"kind": "recycle", "planet": body["planet"], "address": body["address"], "unit": body["unit"], "count": body["count"],
                             "at": time.time(), "travel_s": ((g.get("foundry") or {}).get("travel") or {}).get(body["planet"])})
        return {"ok": True}

    @app.post("/api/wave_popup_close")
    async def wave_popup_close():
        g = app.state.game
        g["wave_popup"] = None
        g["actions"].append({"kind": "wave_popup_closed"})
        return {"ok": True}

    @app.post("/api/_hack")
    async def set_hack(request: Request):
        """Crochet de test : Naël occupé, piratage en cours (« end_in » secondes) ou terminé (active: null), clic sans effet."""
        body, h = await request.json(), app.state.game["hack"]
        for key in ("busy", "no_effect", "late_state"):
            if key in body:
                h[key] = body[key]
        if "active" in body:
            a = body["active"]
            h["active"] = None if a is None else {"origin_coords": "M69 38 06", "name": a["target"], **a, "end": time.time() + a.pop("end_in", 1800)}
        return {"ok": True}

    @app.post("/api/_exc")
    async def set_exc(request: Request):
        """Crochet de test : plafond, Fouilles en cours (« end_in » en secondes), Mira, autres missions, clic sans effet."""
        body, exc = await request.json(), app.state.game["exc"]
        for key in ("max", "mira_busy", "other_missions", "no_effect", "rt_rate", "mira_cut"):
            if key in body:
                exc[key] = body[key]
        if "missions_max" in body:  # places de mission du compte (en-tête d'Opérations)
            app.state.game["missions_max"] = body["missions_max"]
        if "active" in body:
            exc["active"] = [{"name": f"Site {a['site']}", **a, "end": time.time() + a.pop("end_in", 3600)} for a in body["active"]]
        return {"ok": True}

    @app.post("/api/_runtime_events")
    async def set_runtime_events(request: Request):
        """Crochet de test : évènements tels que le vrai jeu les garde (event, availability, missions)."""
        app.state.game["runtime_events"] = (await request.json())["entries"]
        return {"ok": True}

    @app.post("/api/_forbidden")
    async def forbidden(request: Request):
        app.state.game["actions"].append({"kind": "forbidden", "what": (await request.json())["what"]})
        return {"ok": True}

    @app.post("/api/_prod")
    async def set_prod(request: Request):
        body = await request.json()
        planet = app.state.game["planets"][int(body["index"])]
        item = next(i for i in planet["prod"] if i["name"] == body["name"])
        item.update({k: body[k] for k in ("owned", "queue", "costs", "rates", "maximum") if k in body})
        return {"ok": True}

    # --- crochets de test -------------------------------------------------------
    @app.post("/api/_reset")
    async def reset(request: Request):
        app.state.game = initial_state()
        patch = await request.json() if (await request.body()) else {}
        g = app.state.game
        for key in ("mail_limit", "mail_delay_ms", "flight_times", "close_on_select", "no_debit", "popup_after_click", "require_auth", "slow_build", "slow_tabs", "long_warning", "wipe_target", "empire_reversed", "planet_rows", "cost_labels", "route_names", "queue_seconds", "no_caps"):
            if key in patch:
                g[key] = patch[key]
        for index, levels in (patch.get("levels") or {}).items():  # niveaux de bâtiments imposés : {index de planète: {nom: niveau}}
            for building in g["planets"][int(index)]["buildings"]:
                building["level"] = levels.get(building["name"], building["level"])
        for index, units in (patch.get("units") or {}).items():  # effectifs de population imposés : {index de planète: {nom: effectif}}
            for item in g["planets"][int(index)]["prod"]:
                if item["section"] == "population":
                    item["owned"] = units.get(item["name"], item["owned"])
        for index in patch.get("hide_upgrade") or []:
            g["planets"][int(index)]["hide_upgrade"] = True
        for index, energy in (patch.get("energy") or {}).items():
            g["planets"][int(index)]["energy"] = energy
        for index, stocks in (patch.get("stocks") or {}).items():
            g["planets"][int(index)]["stocks"].update(stocks)
        return {"ok": True}

    @app.post("/api/_logout")
    async def logout():
        app.state.game["logged_in"] = False  # session expirée
        return {"ok": True}

    @app.get("/api/_info")
    async def info():
        g = app.state.game
        return {"logged_in": g["logged_in"], "login_attempts": g["login_attempts"]}

    @app.post("/api/_caps")
    async def set_caps(request: Request):
        body = await request.json()
        app.state.game["planets"][int(body["index"])]["caps"].update(body["caps"])
        return {"ok": True}

    @app.post("/api/_stocks")
    async def set_stocks(request: Request):
        body = await request.json()
        app.state.game["planets"][int(body["index"])]["stocks"].update(body["stocks"])
        return {"ok": True}

    @app.post("/api/_complete")
    async def complete():
        g = app.state.game
        g["research_busy"] = False
        g["research_end"] = None
        for tech in g["tech"]:
            if tech.pop("pending", False):
                tech["level"] += 1
        for p in g["planets"]:
            p["busy"] = False
            p["queue_end"] = None
            for building in p["buildings"]:
                if building.pop("pending", False):
                    building["level"] += 1
            for item in p["prod"]:  # la population en file d'attente est terminée
                item["owned"] += item["queue"]
                item["queue"] = 0
        return {"ok": True}

    @app.get("/api/_actions")
    async def actions():
        return JSONResponse(app.state.game["actions"])

    return app
