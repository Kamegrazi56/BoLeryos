"""Quêtes quotidiennes : onglet Missions › Quêtes, automatique et sans réglage.

Structure d'après le code public du jeu (11/12/2026) : section « Quêtes quotidiennes » avec trois compteurs (« N/5 acceptées »,
« N/3 actualisations », « N/2 occupées ») et des cartes (`article`) : titre (h3), état (Disponible, Active, Réussie, Réclamée,
Expirée) et boutons « Accepter » + « Actualiser » (carte disponible) ou « Récupérer » (carte réussie). Limites du jeu : 5 quêtes
acceptées par jour, 3 actualisations par jour, 2 cartes occupées (active ou réussie non récupérée) en même temps.
Le bot récupère ce qui est réussi, accepte les types cochés « Accepter » et actualise les types cochés « Actualiser » (réglages,
`quest_settings` ; par défaut : il accepte ce que ses fonctionnalités activées font avancer et actualise le reste). Il ne touche jamais
aux onglets Missions et Événements ni au reste du jeu.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from datetime import datetime

from . import human
from .builder import ConstructionPass
from .planets import GameUiError, Interrupted
from .planning import TIMEZONE
from .quest_catalog import EXPLORATION_GAINS, EXPLORATION_GAINS_MIN_QUOTA, NEVER_ACCEPTED, doable, kind_of, objective_of
from .excavations import slots as excavation_slots
from .quest_fiches import FORECAST_TYPES, Capacity, ends_capacity, excavation_capacity, exploration_capacity, gains_verdict, judge
from .quest_plans import REGEN_MINUTES, make_online, parse_hours, target_of, verdict
from .quest_points import POINTS_KEYS, judge_points
from .quest_settings import QuestSettings

MISSIONS_PATH = "missions"
PAGE_WAIT_SECONDS = 10.0
ACTION_WAIT_SECONDS = 6.0
CLAIM_WAIT_SECONDS = 15.0  # la carte peut rester visible pendant la confirmation de la récompense
GAME_WAIT_SECONDS = 300.0  # hors planning : temps laissé au jeu pour se rouvrir (session gardée, parfois reconnexion)
GAME_POLL_SECONDS = 2.0
AUTO_TIMER_SECONDS = 60.0  # le relevé automatique est vérifié chaque minute ; il ne part qu'une fois par jour
AUTO_RETRY_SECONDS = 600.0  # après un échec, nouvel essai au plus tôt 10 minutes plus tard
MAX_STEPS = 12  # sécurité : 5 acceptations + 3 actualisations + 2 récupérations, avec de la marge
MAX_ACCEPTED, MAX_REROLLS, MAX_OCCUPIED = 5, 3, 2
MARK = "data-bot-quest"
FEATURE_LABELS = {"excavations": "Fouilles", "explorations": "Explorations", "minings": "Forages", "constructions": "Constructions de bâtiments",
                  "researches": "Recherches du Laboratoire"}
ALLIANCE_KEY = "alliance_technology_donations"  # étape 1 : seul type accepté d'après sa faisabilité
HOLD_AFTER_SECONDS = 1800  # la pause des dons reste valable 30 min après l'heure prévue pour accepter (puis les dons reprennent seuls)
PLAN_GRACE_SECONDS = 300
DONATION_CHECK_SECONDS = 29 * 60  # laisse la place au délai aléatoire du minuteur (jusqu'à 45 s)
DONATION_FINAL_CHECK_SECONDS = 2 * 60
MEASURE_EVERY_SECONDS = 1800  # une quête de points acceptée est relue au moins toutes les 30 min (mesure de la vitesse du bot)

# Lit les compteurs et les cartes (texte seulement). Renvoie null tant que la section n'est pas affichée.
READ_BOARD_JS = """() => {
  const text = (e) => (e.textContent || '').replace(/\\s+/g, ' ').trim();
  const shown = (e) => e.getClientRects().length > 0;
  const section = [...document.querySelectorAll('main section')].find((s) => /^Quêtes quotidiennes$/i.test(s.getAttribute('aria-label') || ''));
  if (!section) return null;
  const counter = (word) => {
    const label = [...section.querySelectorAll('div')].find((e) => !e.children.length && new RegExp('^' + word + '$', 'i').test(text(e)));
    const m = label && label.previousElementSibling ? /^(\\d+)\\s*\\/\\s*(\\d+)$/.exec(text(label.previousElementSibling)) : null;
    return m ? Number(m[1]) : null;
  };
  const cards = [...section.querySelectorAll('article')].map((a) => {
    const status = [...a.querySelectorAll('span')].map(text).find((t) => /^(Active|Disponible|Réclamée|Réussie|Expirée)$/i.test(t)) || '';
    const buttons = [...a.querySelectorAll('button')].filter(shown).map((b) => ({
      label: text(b).replace(/\\s+/g, ' '), disabled: b.disabled || b.getAttribute('aria-disabled') === 'true'}));
    const labelled = (re) => { const e = [...a.querySelectorAll('[aria-label]')].find((x) => re.test(x.getAttribute('aria-label'))); return e ? Number(re.exec(e.getAttribute('aria-label'))[1]) : null; };
    const duration = ([...a.querySelectorAll('span')].map(text).find((t) => /^Durée\\s*:/i.test(t)) || '').replace(/^Durée\\s*:\\s*/i, '');
    const shownProgress = [...a.querySelectorAll('span, div')].map(text).find((t) => /^[\\d\\s\\u202f\\u00a0.,]+\\/[\\d\\s\\u202f\\u00a0.,]+$/.test(t));
    const digits = (t) => Number(t.replace(/[^\\d]/g, ''));
    const progress = shownProgress ? { value: digits(shownProgress.split('/')[0]), target: digits(shownProgress.split('/')[1]) } : null;
    return { title: text(a.querySelector('h3') || a), status, buttons, xp: labelled(/^\\+(\\d+)\\s*XP/i), echos: labelled(/^\\+(\\d+)\\s*(?:Échos|ÉCHOS)/i), duration, progress };
  });
  return { accepted: counter('acceptées'), rerolls: counter('actualisations'), occupied: counter('occupées'), cards };
}"""

# Marque le bouton `label` de la carte `index` (aucune action) ; faux si la carte ou le bouton a changé entre-temps.
MARK_BUTTON_JS = """([index, label, attribute]) => {
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  const section = [...document.querySelectorAll('main section')].find((s) => /^Quêtes quotidiennes$/i.test(s.getAttribute('aria-label') || ''));
  const card = section ? [...section.querySelectorAll('article')][index] : null;
  const button = card ? [...card.querySelectorAll('button')].find((b) => b.getClientRects().length && !b.disabled
    && b.getAttribute('aria-disabled') !== 'true' && (b.textContent || '').replace(/\\s+/g, ' ').trim().toLowerCase() === label.toLowerCase()) : null;
  if (!button) return false;
  button.setAttribute(attribute, '1');
  return true;
}"""

CLEAR_JS = "(attribute) => document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute))"


@dataclass(frozen=True)
class Action:
    verb: str  # « Récupérer », « Accepter » ou « Actualiser » : le texte exact du bouton
    index: int
    title: str


def _can(card: dict, label: str) -> bool:
    return any(b["label"].casefold() == label.casefold() and not b["disabled"] for b in card["buttons"])


def decide(board: dict, enabled: set[str], method: str, accept: set[str], reroll: set[str],
           verdicts: dict[str, str] | None = None, priority: list[str] | None = None,
           levels_off: dict[str, list[str]] | None = None, order: str = "theme") -> Action | None:
    """La prochaine action utile, ou None quand il n'y a plus rien à faire. Pur : ne touche pas à la page.

    `accept` / `reroll` : clés des types cochés dans les réglages. Un type que le bot sait remplir n'est accepté que si sa
    fonctionnalité est activée (sinon la quête resterait occupée sans avancer) ; un type qu'il ne sait pas remplir, une fois
    coché, est accepté : le joueur s'en charge lui-même.
    `verdicts` (titre de carte → « accept », « wait » ou « no ») : pour les dons d'alliance, la quête n'est acceptée que si le bot peut
    la remplir à temps (« accept »), et n'est pas actualisée tant qu'il attend d'avoir assez de jetons (« wait »).
    `priority` : ordre des thèmes ; `order` « theme » : le thème le plus haut passe d'abord, puis le plus d'XP ; « xp » : la carte qui rapporte
    le plus d'XP d'abord, puis l'ordre des thèmes. `levels_off` : niveaux (Vert, Bleu, Violet) décochés par type : jamais acceptés."""
    cards = board["cards"]
    for i, card in enumerate(cards):
        if _can(card, "Récupérer"):
            return Action("Récupérer", i, card["title"])
    accepted, rerolls, occupied = board["accepted"], board["rerolls"], board["occupied"]
    if None in (accepted, rerolls, occupied) or accepted >= MAX_ACCEPTED or occupied >= MAX_OCCUPIED:
        return None
    free = [(i, card, kind_of(card["title"])) for i, card in enumerate(cards) if card["status"].casefold() == "disponible"]

    def acceptable(card: dict, kind) -> bool:
        if not (kind and kind.key in accept and kind.key not in NEVER_ACCEPTED and _can(card, "Accepter")):
            return False
        if level_of(card) in (levels_off or {}).get(kind.key, []):
            return False  # ce niveau (couleur) est décoché pour ce type
        if verdicts is not None and kind.key == ALLIANCE_KEY:
            return verdicts.get(card["title"]) == "accept"
        if verdicts is not None and (kind.key in FORECAST_TYPES or kind.key in POINTS_KEYS or kind.key in EXPLORATION_GAINS):  # fouilles, explorations : accepter seulement si la capacité estimée suffit
            return doable(card["title"], enabled, method) and verdicts.get(card["title"]) == "accept"
        return not kind.features or doable(card["title"], enabled, method)

    rank = {key: n for n, key in enumerate(priority or [])}
    def sort_key(i: int, card: dict, kind) -> tuple:
        theme, xp = rank.get(kind.key, len(rank)), -(card.get("xp") or 0)
        return (xp, theme, i) if order == "xp" else (theme, xp, i)

    candidates = sorted(((*sort_key(i, card, kind), card) for i, card, kind in free if acceptable(card, kind)), key=lambda c: c[:3])
    if candidates:
        _, _, i, card = candidates[0]
        return Action("Accepter", i, card["title"])
    if rerolls < MAX_REROLLS:
        for i, card, kind in free:
            if kind and kind.key in reroll and _can(card, "Actualiser") and (verdicts or {}).get(card["title"]) != "wait":
                return Action("Actualiser", i, card["title"])
    return None


XP_LEVELS = {200: "Vert", 400: "Bleu", 700: "Violet"}  # gain de base de chaque couleur (wiki du jeu)


def level_of(card: dict) -> str | None:
    """Couleur d'une carte d'après son gain d'XP lu sur la carte ; None si illisible."""
    return XP_LEVELS.get(card.get("xp"))


def preview(cards: list[dict], accept: set[str], reroll: set[str], priority: list[str], levels_off: dict[str, list[str]], order: str) -> list[dict]:
    """Aperçu pour l'onglet (pur) : pour chaque carte disponible du dernier relevé, ce que les réglages en font, dans l'ordre où le bot
    les choisirait. La faisabilité (temps, jetons, capacité) n'est vérifiée qu'au passage : une carte « candidate » n'est acceptée que si elle est faisable."""
    rank = {key: n for n, key in enumerate(priority)}
    rows = []
    for i, card in enumerate(c for c in cards if c.get("status", "").casefold() == "disponible"):
        kind, level = kind_of(card["title"]), level_of(card)
        if kind is None:
            state, why = "ignorée", "type inconnu"
        elif kind.key in NEVER_ACCEPTED:
            state, why = "jamais", "jamais acceptée par le bot"
        elif kind.key not in accept:
            state, why = "jamais", "pas automatisée"
        elif level in levels_off.get(kind.key, []):
            state, why = "jamais", f"niveau {level.lower()} décoché"
        else:
            state, why = "candidate", ("acceptée s'il reste au moins 75 % du quota quotidien d'explorations (gain aléatoire)" if kind.key in EXPLORATION_GAINS
                                       else "acceptée si elle est faisable au passage")
        if state != "candidate":
            why += " — " + ("actualisée" if kind and kind.key in reroll else "laissée telle quelle")
        theme, xp = rank.get(kind.key, len(rank)) if kind else len(rank), -(card.get("xp") or 0)
        order_key = (0 if state == "candidate" else 1, *((xp, theme) if order == "xp" else (theme, xp)), i)
        rows.append({"title": card["title"], "level": level, "xp": card.get("xp"), "state": state, "why": why, "_k": order_key})
    rows.sort(key=lambda r: r["_k"])
    return [{k: v for k, v in r.items() if k != "_k"} for r in rows]


def _signature(board: dict) -> str:
    return repr((board["accepted"], board["rerolls"], board["occupied"], [(c["title"], c["status"]) for c in board["cards"]]))


def idle_reason(board: dict, enabled: set[str], method: str, settings: QuestSettings, verdicts: dict) -> str:
    """Précise les limites du tableau et les filtres quand aucune action n'a été choisie."""
    limits = {"accepted": ("acceptations", MAX_ACCEPTED), "occupied": ("places occupées", MAX_OCCUPIED)}
    missing = [k for k in (*limits, "rerolls") if board[k] is None]
    if missing:
        labels = {"accepted": "acceptations", "occupied": "places occupées", "rerolls": "actualisations"}
        return "compteur illisible — " + ", ".join(labels[k] for k in missing)
    full = [f"{label} {board[key]}/{maximum}" for key, (label, maximum) in limits.items() if board[key] >= maximum]
    if full:
        return "limite atteinte — " + ", ".join(full)
    reasons = []
    for card in board["cards"]:
        title = card["title"]
        if card["status"].casefold() != "disponible":
            continue
        kind = kind_of(title)
        if not kind:
            why = "type inconnu"
        elif kind.key in NEVER_ACCEPTED or kind.key not in settings.accepts():
            why = "acceptation exclue"
        elif not _can(card, "Accepter"):
            why = "Accepter indisponible"
        elif level_of(card) in settings.levels_off().get(kind.key, []):
            why = "couleur désactivée"
        elif kind.features and not enabled.intersection(kind.features):
            why = "aucune fonctionnalité requise active"
        elif kind.exploration_method and kind.exploration_method != method:
            why = "méthode d’exploration incompatible"
        else:
            why = "conditions de faisabilité non remplies"
        if kind and kind.key in settings.rerolls():
            if board["rerolls"] >= MAX_REROLLS:
                why += ", limite d’actualisations atteinte"
            elif verdicts.get(title) == "wait":
                why += ", actualisation en attente"
            elif not _can(card, "Actualiser"):
                why += ", Actualiser indisponible"
        reasons.append(f"{title} — {why}")
    return " ; ".join(reasons) or "aucune carte disponible"


def summary(board: dict) -> str:
    return f"{board['accepted']}/{MAX_ACCEPTED} acceptées, {board['rerolls']}/{MAX_REROLLS} actualisations, {board['occupied']}/{MAX_OCCUPIED} occupées"


class QuestPass(ConstructionPass):
    """Récupère, accepte et actualise les quêtes quotidiennes selon les fonctionnalités activées du bot."""

    feature_id = "quests"
    _timer: asyncio.Task | None = None
    _retry_at = 0.0
    _wait_until = 0.0  # epoch où une quête de dons attendue devient acceptable (0 : aucune attente)
    scanning = False  # relevé manuel en cours : garde la page du jeu ouverte même hors planning (voir `Bot.planning_pause`)

    def __init__(self, bot) -> None:
        super().__init__(bot)
        self._last_say: dict[str, str] = {}  # dernier commentaire écrit au journal par carte (pas de répétition)

    def _enabled(self) -> set[str]:
        store = self.bot.scheduler.store
        return {f for f in ("excavations", "minings", "explorations", "constructions", "researches", "populations", "ships",
                            "components", "alliance_tokens") if store.get(f)["enabled"]}

    async def run_pass(self) -> str:
        counts = {"Récupérer": 0, "Accepter": 0, "Actualiser": 0}
        try:
            board = await self._open()
            if board is None:
                return "aucune quête quotidienne affichée"
            self.bot.quest_seen.record(board["cards"])
            self.bot.quest_scan_day.mark_today()  # les cartes du jour sont relevées : pas de relevé automatique en plus
            board = await self._serve_plans(board)
            self._measure_points(board)
            board, verdicts = await self._assess_alliance(board)
            enabled, method = self._enabled(), str(self.bot.explorations.get().get("method", ""))
            settings = self.bot.quest_settings
            for _ in range(MAX_STEPS):
                verdicts.update(self._assess_points(board))
                verdicts.update(self._assess_gains(board))
                verdicts.update(self._assess_forecasts(board))  # à chaque tour : une carte actualisée vient d'arriver, il faut la juger aussi
                action = decide(board, enabled, method, settings.accepts(), settings.rerolls(), verdicts, settings.priority(),
                                settings.levels_off(), settings.order_mode())
                if action is None:
                    if not any(counts.values()):
                        self.bot.log(f"Quêtes — {idle_reason(board, enabled, method, settings, verdicts)}.", event=True)
                    break
                card_before = next((c for c in board["cards"] if c["title"] == action.title), {})  # le jeu change le titre d'une carte de points une fois acceptée
                board = await self._apply(action, board)
                counts[action.verb] += 1
                accepted_kind = kind_of(action.title) if action.verb == "Accepter" else None
                if accepted_kind and accepted_kind.key == ALLIANCE_KEY:
                    board = await self._start_alliance_plan(action, card_before, board)
                elif accepted_kind and accepted_kind.key in POINTS_KEYS:
                    self._start_points_plan(action, card_before)
        except Interrupted as exc:
            return f"interrompu ({exc})"
        except GameUiError as exc:
            self.bot.log(f"Quêtes : {exc}.", "warn", event=True, kind="failure")
            return f"arrêté ({exc})"
        done = [f"{n} {word}" for word, n in (("récupérée(s)", counts["Récupérer"]), ("acceptée(s)", counts["Accepter"]),
                                             ("actualisée(s)", counts["Actualiser"])) if n]
        return ("quêtes : " + ", ".join(done) if done else "rien à faire") + f" ({summary(board)})"

    # ------------------------------------------------------------------ dons d'alliance : accepter seulement si faisable (étape 1)
    def _online(self):
        ignore = bool(self.bot.scheduler.store.get("quests")["ignore_planning"])
        return make_online(self.bot.planning.get(), datetime.now(TIMEZONE), ignore)

    def _say_once(self, title: str, text: str) -> None:
        if self._last_say.get(title) != text:
            self._last_say[title] = text
            self.bot.log(f"Quêtes : « {title} » — {text}.", event=True)

    async def _assess_alliance(self, board: dict) -> tuple[dict, dict[str, str]]:
        """Pour chaque carte de dons d'alliance cochée « Accepter » : « accept » (faisable maintenant), « wait » (faisable en laissant les jetons
        s'accumuler : les dons de jetons sont mis en pause) ou « no ». Renvoie le tableau relu et les verdicts par titre de carte."""
        giver, settings = self.bot.token_giver, self.bot.quest_settings
        cards = [c for c in board["cards"] if c["status"].casefold() == "disponible" and _can(c, "Accepter")
                 and (kind_of(c["title"]) and kind_of(c["title"]).key == ALLIANCE_KEY) and ALLIANCE_KEY in settings.accepts()]
        giver.hold_until = self._wait_until = 0.0
        if not cards:
            return board, {}
        state = await giver.read_state()
        board = await self._open() or board  # la lecture des jetons a quitté la page des quêtes
        verdicts: dict[str, str] = {}
        waits: list[int] = []
        for card in cards:
            title = card["title"]
            v = self._alliance_verdict(card, state)
            verdicts[title] = v["verdict"]
            self._say_once(title, v["reason"] + (f" ({state['tokens']}/{state['max']} jetons, marge {settings.margin_percent()} %)" if state else ""))
            if v["verdict"] == "wait":
                waits.append(v["accept_in"])
        if waits:
            self._wait_until = time.time() + min(waits) * 60
            giver.hold_until = self._wait_until + HOLD_AFTER_SECONDS  # dons en pause : les jetons s'accumulent
        return board, verdicts

    # ------------------------------------------------------------------ fouilles, explorations : accepter seulement si la capacité estimée suffit
    def _capacity(self, key: str, horizon: float, online) -> tuple[Capacity | None, str]:
        """Ce que les réglages et l'état du bot permettent de terminer dans `horizon` minutes ; (None, raison) si on ne peut pas l'estimer."""
        bot = self.bot
        feature = FORECAST_TYPES[key][0]
        if not bot.scheduler.store.get(feature)["enabled"]:
            return None, f"la fonctionnalité « {FEATURE_LABELS[feature]} » est désactivée : non acceptée"
        now = time.time()
        if feature == "minings":  # fin connue seulement au retour de la flotte (phase « retour »)
            return ends_capacity([t["end"] for t in bot.minings.tracked() if t.get("phase") == "retour" and t.get("end")], now, horizon), ""
        if feature == "constructions":  # fin de la file de chaque planète lue par le bot
            return ends_capacity([st["end"] for st in bot.builder._states.values() if st.get("end")], now, horizon), ""
        if feature == "researches":
            end = getattr(bot.researcher, "_queue_end", None)
            return ends_capacity([end] if end else [], now, horizon), ""
        if feature == "excavations":
            settings = bot.excavations.get()
            lines = excavation_slots(settings, bot.excavator._all_planets())
            cap = bot.excavations.daily().get("max_active")
            lines = lines[:cap] if isinstance(cap, int) and cap > 0 else lines
            if not lines:
                return None, "aucune Fouille n'est réglée : non acceptée"
            return excavation_capacity(lines, bot.excavations.tracked(), time.time(), horizon, online, float(settings.get("delay_max") or 0)), ""
        counters = getattr(bot.explorer, "last_counters", None)
        if not counters:
            return None, "compteurs d'exploration pas encore lus (un passage Exploration doit d'abord les relever) : non acceptée"
        settings = bot.explorations.get()
        planets = settings["planets"] or [{"name": n, "copies": settings["copies"], "send": None} for n in bot.explorer._all_planets()]
        pairs = [(p["copies"], float(((p.get("send") or {}) if settings["per_planet"] else {}).get("duration") or settings["duration"])) for p in planets]
        return exploration_capacity(pairs, counters["active"][0], counters["active"][1], counters["daily"][0], counters["daily"][1], horizon, online), ""

    def _assess_forecasts(self, board: dict) -> dict[str, str]:
        """Verdicts (« accept » ou « no ») des cartes disponibles de type fouilles / explorations cochées « Accepter »."""
        verdicts: dict[str, str] = {}
        settings, online = self.bot.quest_settings, self._online()
        for card in board["cards"]:
            kind = kind_of(card["title"])
            if not (kind and kind.key in FORECAST_TYPES and kind.key in settings.accepts() and card["status"].casefold() == "disponible" and _can(card, "Accepter")):
                continue
            target, window = target_of(objective_of(card["title"])), parse_hours(card.get("duration") or "")
            if target is None or window is None:
                v = {"verdict": "no", "reason": "objectif ou durée illisible : non acceptée"}
            else:
                capacity, why = self._capacity(kind.key, window * 60 * (100 - settings.margin_percent()) / 100, online)
                v = judge(kind.key, target, window * 60, settings.margin_percent(), capacity, why)
            verdicts[card["title"]] = v["verdict"]
            self._say_once(card["title"], v["reason"])
        return verdicts

    # ------------------------------------------------------------------ points en pourcentage : mesurer, puis accepter d'après la mesure
    @staticmethod
    def _pct_of(title: str) -> float | None:
        """Le pourcentage écrit sur une carte disponible (« … de 4 % » → 4 ; « … de 0,25 % » → 0.25)."""
        found = re.search(r"(\d+(?:[.,]\d+)?)\s*%", title)
        return float(found.group(1).replace(",", ".")) if found else None

    def _start_points_plan(self, action: Action, card: dict) -> None:
        """Carte de points acceptée : note le pourcentage (la carte le remplacera par la valeur calculée) pour mesurer la base et la vitesse.
        `card` : la carte telle qu'elle était AVANT l'acceptation (après, son titre n'a plus le pourcentage)."""
        kind = kind_of(action.title)
        pct, window = self._pct_of(action.title), parse_hours(card.get("duration") or "")
        if kind is None or pct is None or window is None:
            return
        self.bot.quest_plans.add(kind.key, action.title, 0, window, pct=pct, next_check_at=time.time() + MEASURE_EVERY_SECONDS)
        self.bot.log(f"Quêtes : points — « {action.title} » acceptée ({pct:g} % en {window:g} h) : le bot mesure sa progression.", event=True)

    def _measure_points(self, board: dict) -> None:
        """Quêtes de points acceptées par le bot : lit la progression (valeur / objectif calculé par le jeu) pour mesurer la base et la vitesse ;
        à la réussite, note la vitesse minimale ; abandonne le suivi d'une quête réussie, réclamée ou expirée."""
        now = time.time()
        self._adopt_points_cards(board, now)
        for plan in (p for p in self.bot.quest_plans.get() if p["key"] in POINTS_KEYS):
            card = next((c for c in board["cards"] if (kind_of(c["title"]) or None) and kind_of(c["title"]).key == plan["key"]
                         and c["status"].casefold() != "disponible"), None)
            status = card["status"].casefold() if card else ""
            progress = (card or {}).get("progress")
            if progress and status == "active":
                self.bot.quest_points.observe(plan["key"], plan["pct"], progress["value"], progress["target"], now)
                self.bot.quest_plans.update(plan["title"], next_check_at=now + MEASURE_EVERY_SECONDS)
            elif status in ("réussie", "réclamée"):
                if progress:
                    self.bot.quest_points.observe(plan["key"], plan["pct"], progress["target"], progress["target"], now)
                    self.bot.quest_points.completed(plan["key"], progress["target"], plan["accepted_at"], now)
                self.bot.quest_plans.drop(plan["title"])
                self.bot.log(f"Quêtes : mesure des points terminée pour « {plan['title']} » (réussie).", event=True)
            elif card is None or status == "expirée" or now > plan["expires_at"] + PLAN_GRACE_SECONDS:
                self.bot.quest_plans.drop(plan["title"])
                self.bot.log(f"Quêtes : mesure des points arrêtée pour « {plan['title']} » ({status or 'carte absente'}).", event=True)

    def _adopt_points_cards(self, board: dict, now: float) -> None:
        """Carte de points active que le bot ne suit pas (acceptée à la main, ou avant un redémarrage) : si le relevé n'a vu, pour ce type et ce gain
        d'XP, qu'UN seul pourcentage, c'est le sien ; elle est alors suivie comme les autres (durée restante = durée affichée, au plus)."""
        tracked = {p["key"] for p in self.bot.quest_plans.get()}
        seen = self.bot.quest_seen.get()
        for card in board["cards"]:
            kind = kind_of(card["title"])
            if not (kind and kind.key in POINTS_KEYS and kind.key not in tracked and card["status"].casefold() == "active" and card.get("progress")):
                continue
            percents = [self._pct_of(o) for o in seen.get(kind.key, {}).get(str(card.get("xp")), {}).get("objectives", [])]
            percents = [p for p in percents if p is not None]
            window = parse_hours(card.get("duration") or "")
            if len(set(percents)) != 1 or window is None:
                continue
            self.bot.quest_plans.add(kind.key, card["title"], 0, window, pct=percents[0], next_check_at=now + MEASURE_EVERY_SECONDS)
            self.bot.log(f"Quêtes : points — carte active « {card['title']} » reprise ({percents[0]:g} % d'après le relevé) : le bot mesure sa progression.", event=True)
            tracked.add(kind.key)

    def _assess_gains(self, board: dict) -> dict[str, str]:
        """Gains d'exploration en % (aléatoires), cochés « Accepter » : seulement s'il reste au moins 75 % du quota quotidien d'explorations."""
        verdicts: dict[str, str] = {}
        settings = self.bot.quest_settings
        for card in board["cards"]:
            kind = kind_of(card["title"])
            if not (kind and kind.key in EXPLORATION_GAINS and kind.key in settings.accepts() and card["status"].casefold() == "disponible" and _can(card, "Accepter")):
                continue
            counters = getattr(self.bot.explorer, "last_counters", None)
            if not self.bot.scheduler.store.get("explorations")["enabled"]:
                v = {"verdict": "no", "reason": "la fonctionnalité « Explorations » est désactivée : non acceptée"}
            elif not counters:
                v = {"verdict": "no", "reason": "compteurs d'exploration pas encore lus (un passage Exploration doit d'abord les relever) : non acceptée"}
            else:
                v = gains_verdict(counters["daily"][0], counters["daily"][1], EXPLORATION_GAINS_MIN_QUOTA)
            verdicts[card["title"]] = v["verdict"]
            self._say_once(card["title"], v["reason"])
        return verdicts

    def _assess_points(self, board: dict) -> dict[str, str]:
        """Verdicts des cartes de points en pourcentage cochées « Accepter » : d'après la mesure, ou « apprentissage » avec la plus petite carte."""
        verdicts: dict[str, str] = {}
        settings = self.bot.quest_settings
        busy = {p["key"] for p in self.bot.quest_plans.get() if p["key"] in POINTS_KEYS}
        for card in board["cards"]:
            kind = kind_of(card["title"])
            if not (kind and kind.key in POINTS_KEYS and kind.key in settings.accepts() and card["status"].casefold() == "disponible" and _can(card, "Accepter")):
                continue
            pct, window = self._pct_of(card["title"]), parse_hours(card.get("duration") or "")
            if pct is None or window is None:
                v = {"verdict": "no", "reason": "pourcentage ou durée illisible : non acceptée"}
            else:
                state = self.bot.quest_points.state(kind.key)
                v = judge_points(pct, window * 60, settings.margin_percent(), state["base"], state["rates"], card.get("xp"), kind.key not in busy)
            verdicts[card["title"]] = v["verdict"]
            self._say_once(card["title"], v["reason"])
        return verdicts

    def _alliance_verdict(self, card: dict, state: dict | None) -> dict:
        """Verdict pour une carte de dons d'alliance d'après l'état des jetons lu dans le jeu (voir `quest_plans.verdict`)."""
        target, window = target_of(objective_of(card["title"])), parse_hours(card.get("duration") or "")
        if state is None or target is None or window is None:
            return {"verdict": "no", "accept_in": None, "reason": "faisabilité illisible (jetons, objectif ou durée) : non acceptée"}
        if state["priority"] is None:
            return {"verdict": "no", "accept_in": None, "reason": "aucune technologie n'est la priorité de dons de l'alliance : non acceptée"}
        next_in = state["next_in"] if state["next_in"] is not None else REGEN_MINUTES
        return verdict(target, window * 60, state["tokens"], next_in, self._online(), self.bot.quest_settings.margin_percent())

    async def simulate(self) -> dict:
        """Aucun clic, aucune pause des dons, aucun suivi : seulement la lecture et le calcul, pour vérifier sur le vrai jeu."""
        try:
            board = await self._open()
            cards = [c for c in (board or {"cards": []})["cards"] if c["status"].casefold() == "disponible"
                     and kind_of(c["title"]) and kind_of(c["title"]).key == ALLIANCE_KEY]
            state = await self.bot.token_giver.read_state()  # lu même sans carte : sert à vérifier la lecture des jetons sur le jeu réel
            if not cards:
                return {"result": "aucune carte de dons d'alliance disponible (état des jetons lu quand même)", "state": state, "cards": [],
                        "margin_percent": self.bot.quest_settings.margin_percent(), "ticked": ALLIANCE_KEY in self.bot.quest_settings.accepts()}
        except (Interrupted, GameUiError) as exc:
            return {"result": f"arrêté ({exc})", "state": None, "cards": []}
        rows = [{"title": c["title"], "duration": c.get("duration") or "", **{k: v for k, v in self._alliance_verdict(c, state).items()}} for c in cards]
        return {"result": f"{len(rows)} carte(s) de dons d'alliance étudiée(s)", "state": state, "cards": rows,
                "margin_percent": self.bot.quest_settings.margin_percent(), "ticked": ALLIANCE_KEY in self.bot.quest_settings.accepts()}

    async def _start_alliance_plan(self, action: Action, card: dict, board: dict) -> dict:
        """Quête de dons acceptée : note-la, lève la pause et donne tout de suite les jetons en stock (les suivants arriveront au fil du temps)."""
        target, window = target_of(objective_of(action.title)), parse_hours(card.get("duration") or "")
        self.bot.token_giver.hold_until = self._wait_until = 0.0
        if target is None or window is None:
            return board
        self.bot.quest_plans.add(ALLIANCE_KEY, action.title, target, window)
        self.bot.log(f"Quêtes : dons d'alliance — « {action.title} » acceptée, objectif {target} jeton(s) en {window:g} h.", event=True)
        return await self._donate_for_plan(action.title, board, None)

    async def _donate_for_plan(self, title: str, board: dict, previous_token_at: float | None) -> dict:
        """Donne tous les jetons en stock (même si les dons automatiques sont en pause), note l'heure du prochain jeton, revient aux quêtes."""
        before = await self.bot.token_giver.read_state()
        if before and before["next_in"] is not None:
            previous_token_at = time.time() + before["next_in"] * 60
        elif before and before["tokens"] >= before["max"]:
            previous_token_at = None  # à stock plein, le délai repart après le don
        result = await self.bot.token_giver.run_pass(amount="all", forced=True)
        self.bot.log(f"Quêtes : dons pour « {title} » — {result}.", event=True)
        state = await self.bot.token_giver.read_state()
        now = time.time()
        next_token_at = now + state["next_in"] * 60 if state and state["next_in"] is not None else previous_token_at
        self.bot.quest_plans.update(title, next_token_at=next_token_at)
        return await self._open() or board

    async def _serve_plans(self, board: dict) -> dict:
        """Quêtes de dons déjà acceptées : donne les jetons revenus ; abandonne le suivi d'une quête réussie, réclamée ou expirée."""
        for plan in (p for p in self.bot.quest_plans.get() if p["key"] == ALLIANCE_KEY):
            card = next((c for c in board["cards"] if c["title"] == plan["title"]), None)
            status = card["status"].casefold() if card else ""
            if card is None or status in ("réussie", "réclamée", "expirée") or time.time() > plan["expires_at"] + PLAN_GRACE_SECONDS:
                self.bot.quest_plans.drop(plan["title"])
                self.bot.log(f"Quêtes : suivi des dons terminé pour « {plan['title']} » ({status or 'carte absente'}).", event=True)
            elif status == "active":
                board = await self._donate_for_plan(plan["title"], board, plan.get("next_token_at"))
        return board

    def next_due(self) -> float | None:
        """Heure du prochain contrôle des dons, d'une mesure de points ou d'une acceptation différée."""
        now, times = time.time(), []
        for plan in self.bot.quest_plans.get():
            if plan["expires_at"] <= now:
                continue
            if plan["key"] in POINTS_KEYS:
                times.append(max(now + 60, min(plan["expires_at"], plan.get("next_check_at") or now + MEASURE_EVERY_SECONDS)))
            else:
                check = now + DONATION_CHECK_SECONDS
                if plan.get("next_token_at") is not None:
                    check = min(check, plan["next_token_at"] + 60)
                final = plan["expires_at"] - DONATION_FINAL_CHECK_SECONDS
                earliest = now + (60 if final >= now + 60 else 10)
                times.append(max(earliest, min(check, final)))
        if self._wait_until > now:
            times.append(max(now + 60, self._wait_until + 30))
        return min(times) if times else None

    def needs_loop(self) -> bool:
        """Sans heure attendue, le minuteur du joueur s'applique."""
        return self.next_due() is None

    async def _read(self) -> dict | None:
        board = await self._eval(READ_BOARD_JS)
        return board if board and board["cards"] and None not in (board["accepted"], board["rerolls"], board["occupied"]) else None

    async def _open(self) -> dict | None:
        page = self.page
        await self._goto(MISSIONS_PATH)
        end = time.monotonic() + PAGE_WAIT_SECONDS
        tab = page.get_by_role("tab", name=re.compile(r"^Quêtes", re.I))
        while time.monotonic() < end and not await tab.count():
            await asyncio.sleep(0.25)
        if not await tab.count():
            raise GameUiError("onglet « Quêtes » introuvable")
        if await tab.first.get_attribute("aria-selected") != "true":
            await self._guard()
            await human.click(page, tab.first, self.settings)
        while time.monotonic() < end:
            board = await self._read()
            if board:
                await asyncio.sleep(0.5)  # les boutons arrivent avec les cartes
                return await self._read()
            await asyncio.sleep(0.25)
        return None

    async def _apply(self, action: Action, before: dict) -> dict:
        """Clique le bouton de la carte et attend que le tableau change ; sinon arrête le passage (rien n'est supposé réussi)."""
        page = self.page
        if not await page.evaluate(MARK_BUTTON_JS, [action.index, action.verb, MARK]):
            raise GameUiError(f"bouton « {action.verb} » introuvable sur la carte « {action.title} »")
        try:
            await self._guard()
            await human.click(page, page.locator(f"[{MARK}]").first, self.settings)
        finally:
            await page.evaluate(CLEAR_JS, MARK)
        timeout = CLAIM_WAIT_SECONDS if action.verb == "Récupérer" else ACTION_WAIT_SECONDS
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            board = await self._read()
            if board and _signature(board) != _signature(before):
                self.bot.log(f"Quêtes : « {action.verb} » sur « {action.title} ».", event=True, kind="launch")
                await human.micro(self.settings)
                return board
            await asyncio.sleep(0.25)
        raise GameUiError(f"clic sur « {action.verb} » (« {action.title} ») sans effet visible après {timeout:g} s")

    async def observe(self) -> str:
        """Relevé seul : ouvre Missions › Quêtes, note les cartes (type, gain d'XP, objectif) et ne clique sur aucun bouton d'action."""
        try:
            board = await self._open()
        except Interrupted as exc:
            return f"interrompu ({exc})"
        except GameUiError as exc:
            return f"arrêté ({exc})"
        if board is None:
            return "aucune quête quotidienne affichée"
        new = self.bot.quest_seen.record(board["cards"])
        self.bot.quest_scan_day.mark_today()
        return f"{len(board['cards'])} carte(s) lue(s), {new} nouveauté(s) notée(s)"

    async def scan_now(self) -> str:
        return await self._exclusive(self.observe)

    async def simulate_now(self) -> dict:
        """« Simuler » (bouton) : lit les cartes de dons d'alliance et l'état des jetons, calcule ce que le bot déciderait, sans rien cliquer."""
        return await self._exclusive(self.simulate)

    async def _exclusive(self, job):
        """Relevé demandé par le joueur (bouton) : fonctionne aussi hors planning. Le jeu est rouvert avec la session gardée (jusqu'à
        5 minutes), le relevé est fait en lecture seule, puis le planning referme la page comme avant. Lève `QuestScanRefused` si
        le relevé est impossible (déjà en cours, contrôle manuel, jeu indisponible pour une autre raison que le planning)."""
        bot = self.bot
        if self.scanning:
            raise QuestScanRefused("un relevé des quêtes est déjà en cours")
        if bot._manual:
            raise QuestScanRefused("contrôle manuel activé : le bot n'agit plus")
        if bot.supervisor.game_blocker() and not bot.planning_closed():
            raise QuestScanRefused(bot.supervisor.game_blocker())
        self.scanning = True  # le planning cesse de fermer la page : la supervision la rouvre
        try:
            await self._wait_for_game()
            async with bot.work:
                return await job()
        finally:
            self.scanning = False

    async def _wait_for_game(self) -> None:
        deadline = time.monotonic() + GAME_WAIT_SECONDS
        while self.bot.supervisor.game_blocker():
            if self.bot._manual:
                raise QuestScanRefused("contrôle manuel activé : le bot n'agit plus")
            if time.monotonic() > deadline:
                raise QuestScanRefused("le jeu ne s'est pas rouvert à temps")
            await asyncio.sleep(GAME_POLL_SECONDS)


    # ------------------------------------------------------------------ relevé automatique (une fois par jour UTC, lecture seule)
    def ensure_timer(self) -> None:
        if self._timer is None or self._timer.done():
            self._timer = asyncio.create_task(self._timer_loop())

    async def shutdown(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            await asyncio.gather(self._timer, return_exceptions=True)
            self._timer = None

    async def _timer_loop(self) -> None:
        while True:
            await asyncio.sleep(AUTO_TIMER_SECONDS)
            try:
                await self.auto_tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — le minuteur ne doit jamais s'arrêter sur une erreur imprévue
                self.bot.log(f"Quêtes : erreur du relevé automatique ({type(exc).__name__}).", "error")

    async def auto_tick(self) -> str | None:
        """Relevé du jour, même si la fonctionnalité est désactivée, quand le jeu est ouvert (dans une plage du planning, jamais en
        rouvrant le jeu la nuit). Lecture seule. Renvoie le résultat, ou None si rien n'a été fait."""
        bot = self.bot
        if self.scanning or not bot.quest_scan_day.due() or time.monotonic() < self._retry_at:
            return None
        if bot._manual or bot.supervisor.game_blocker() or bot.planning_pause():
            return None  # jeu fermé, planning fermé ou contrôle manuel : on attend la prochaine ouverture
        try:
            result = await self.scan_now()
        except QuestScanRefused as exc:
            self._retry_at = time.monotonic() + AUTO_RETRY_SECONDS
            bot.log(f"Quêtes : relevé automatique reporté ({exc}).", "warn", event=True)
            return None
        bot.log(f"Quêtes : relevé automatique du jour — {result}.", event=True)
        return result


class QuestScanRefused(Exception):
    """Le relevé manuel des quêtes ne peut pas avoir lieu (raison en clair, pour le joueur)."""
