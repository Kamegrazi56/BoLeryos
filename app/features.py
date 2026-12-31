"""Fonctionnalités du bot et leurs réglages (activation, minuteur, priorité).

Chaque fonctionnalité a un interrupteur et un minuteur « entre X et Y minutes » : après chaque passage, le bot attend une
durée tirée au hasard entre les deux, puis relance. L'ordre de la liste est l'ordre de priorité. Les réglages sont gardés
dans `<data_dir>/features.json` et survivent à un redémarrage ; seul l'interrupteur général du bot repasse à OFF.
Une case « Fonctionner hors planning » (`ignore_planning`) dispense une fonctionnalité du planning général.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable


MAX_MINUTES = 24 * 60.0
FILE_NAME = "features.json"
DEFAULT_ENTRY: dict = {"enabled": False, "min_minutes": None, "max_minutes": None, "ignore_planning": False}


@dataclass(frozen=True)
class Feature:
    id: str
    label: str
    description: str
    run: Callable[[object], Awaitable[str]]  # reçoit le bot, renvoie une phrase de résultat pour le journal
    timer_label: str = "Relancer toutes les"  # texte devant le minuteur dans l'onglet Fonctionnalités
    # Relance automatique (Fouilles, Piratage) : pas de minuteur ; après chaque passage, le suivant est programmé à
    # l'heure renvoyée par `next_due(bot)` (fin de mission + délai du joueur), avec une vérification de secours.
    self_timed: bool = False
    next_due: Callable[[object], float | None] | None = None
    # Délai de la vérification de secours choisi par le joueur, en minutes (0 = désactivée) ; None : 30 minutes.
    recheck_minutes: Callable[[object], int | None] | None = None
    # Minuteur du jeu avec contrôle du joueur (Constructions, Recherches, Explorations) : après chaque passage, l'ordonnanceur repasse
    # à l'heure que renvoie `next_due(bot)` (fin de file, retour de flotte…). Le minuteur du joueur (minimum / maximum) reste le
    # contrôle quand `needs_loop(bot)` est vrai (ressources manquantes…) ou quand aucune heure n'est connue.
    needs_loop: Callable[[object], bool] | None = None
    # Urgente (événement à durée limitée) : passe devant toutes les autres dès qu'elle est due, quel que soit l'ordre des priorités.
    urgent: bool = False


class IncompletePass(Exception):
    """Le passage a rendu un bilan, mais une lecture indispensable a échoué."""


async def _run_constructions(bot) -> str:
    result = await bot.builder.run_pass()
    if bot.transporter.counter_errors:
        names = ", ".join(sorted(bot.transporter.counter_errors))
        raise IncompletePass(f"{result}. Transport bloqué pour {names} (compteur de missions illisible ou instable)")
    return result


async def _run_researches(bot) -> str:
    return await bot.researcher.run_pass()


async def _run_populations(bot) -> str:
    return await bot.recruiter.run_pass()


async def _run_ships(bot) -> str:
    return await bot.shipper.run_pass()


async def _run_components(bot) -> str:
    return await bot.producer.run_pass()


async def _run_devices(bot) -> str:
    return await bot.device_producer.run_pass()


async def _run_explorations(bot) -> str:
    return await bot.explorer.run_pass()


async def _run_excavations(bot) -> str:
    return await bot.excavator.run_pass()


async def _run_hackings(bot) -> str:
    return await bot.hacker.run_pass()


async def _run_minings(bot) -> str:
    return await bot.miner.run_pass()


async def _run_alliance_tokens(bot) -> str:
    return await bot.token_giver.run_pass()


async def _run_quests(bot) -> str:
    return await bot.quest_pass.run_pass()


async def _run_pillars(bot) -> str:
    return await bot.pillar.run_pass()


async def _run_fleets(bot) -> str:
    return await bot.fleet.run_pass()


async def _run_foundry(bot) -> str:
    return await bot.foundry.run_pass()


async def _run_combat_recycle(bot) -> str:
    return await bot.combat_recycle.run_pass()


async def _run_attack_alerts(bot) -> str:
    return await bot.attack_alert.run_pass()


async def _run_ruins(bot) -> str:
    return await bot.ruiner.run_pass()


async def _run_test(bot) -> str:
    return "passage de test : rien n'a été fait dans le jeu"


# Liste des fonctionnalités, de la plus prioritaire (par défaut) à la moins prioritaire.
# La fonctionnalité de test ne touche pas au jeu : elle sert à vérifier minuteurs, priorités et interrupteurs.
FEATURES: tuple[Feature, ...] = (
    Feature("fleet_save", "Fleet Save", "Protège les vaisseaux sélectionnés et les ressources entre deux colonies. Vérifie les attaques à chaque passage.", lambda bot: bot.fleet_save.run_pass(), timer_label="Surveiller toutes les"),
    Feature("attack_alerts", "Alerte d'attaque (Discord)", "Surveille les Capteurs interstellaires et signale chaque attaque qui vise une de vos planètes dans le salon Discord du panneau. L’alerte indique l’origine, la destination, la force et l’heure d’arrivée. Un seul message par attaque. Si Fleet Save est actif, il tente une évacuation. L’espionnage ne déclenche rien. Activez le pilotage et indiquez le salon dans l’onglet Discord. Plus le minuteur est court, plus l'alerte est rapide.", _run_attack_alerts,
            timer_label="Surveiller toutes les"),
    Feature("constructions", "Constructions de bâtiments", "Monte les bâtiments de la liste (onglet Constructions), dans l'ordre de priorité, jusqu'au niveau voulu : clique sur « Améliorer » et dépense les ressources du jeu. Le bot lit l'heure de fin de la file de chaque planète : il repasse à la plus proche fin. Pendant les travaux, une donneuse peut ravitailler les autres sans réserve pour son prochain chantier. Le minuteur sert de contrôle quand une planète manque de ressources (sauf transport en route : on repasse à son arrivée).", _run_constructions,
            timer_label="Contrôler toutes les", next_due=lambda bot: bot.builder.next_due(), needs_loop=lambda bot: bot.builder.needs_loop()),
    Feature("researches", "Recherches du Laboratoire", "Lance les recherches de la liste (onglet Recherches), dans l'ordre de priorité, jusqu'au niveau voulu : clique sur « Rechercher » sur la planète chargée des recherches et dépense ses ressources. Une seule recherche à la fois. Le bot lit l'heure de fin donnée par le jeu et repasse à ce moment-là ; le minuteur sert de contrôle quand aucune recherche n'est en cours.", _run_researches,
            timer_label="Contrôler toutes les", next_due=lambda bot: bot.researcher.next_due(), needs_loop=lambda bot: bot.researcher.needs_loop()),
    Feature("populations", "Recrutement de population", "Recrute les populations de la liste (onglet Population) : quantité fixe ou MAX à chaque passage, ou effectif à atteindre, population par population et planète par planète. Clique sur « Recruter » et dépense les ressources de la planète.", _run_populations),
    Feature("ships", "Assemblages de vaisseaux", "Construit les vaisseaux de la liste (onglet Assemblages) : quantité fixe ou MAX à chaque passage ou une seule fois, ou effectif à atteindre, sur toutes les planètes, une seule ou plusieurs. Construit avec des ressources (mode Construction), clique sur « Lancer » et dépense les ressources de la planète.", _run_ships),
    Feature("components", "Production de composants", "Produit les composants de la liste (onglet Composants) : quantité fixe ou MAX à chaque passage ou une seule fois, ou effectif à atteindre, sur toutes les planètes, une seule ou plusieurs. Clique sur « Produire » et dépense les ressources de la planète.", _run_components),
    Feature("devices", "Appareils spécialisés", "Produit les appareils spécialisés de la liste (onglet Appareils spé) : quantité à produire (à chaque passage ou une seule fois) ou quantité minimum à garder sur la planète, sur toutes les planètes, une seule ou plusieurs. Clique sur « Lancer » (page Appareils spécialisés) et dépense les ressources de la planète.", _run_devices),
    Feature("explorations", "Explorations", "Envoie des explorations (onglet Exploration) vers la brèche la plus proche de chaque planète choisie : Piliers ou Flotte, modèle du jeu ou quantités, copies et durée au choix. Relève brèches et modèles une fois par jour, respecte les quotas quotidien et d'explorations actives, et saute une planète à qui il manque quelque chose. Le bot lit l'heure de retour de chaque exploration en cours (retards compris) et repasse au plus proche retour ; le minuteur sert de contrôle quand il ne peut pas s'y fier.", _run_explorations,
            timer_label="Contrôler toutes les", next_due=lambda bot: bot.explorer.next_due(), needs_loop=lambda bot: bot.explorer.needs_loop()),
    Feature("excavations", "Fouilles", "Lance les Fouilles réglées (onglet Fouilles) : planètes de départ, Fouilles simultanées, durée et équipe (1 à 5 000 unités) de chaque Fouille, Mira Venn. Vise le site libre le plus proche sans Fouille en cours, relève les sites une fois par jour, et relance chaque Fouille à l'identique à sa fin plus le délai choisi.", _run_excavations,
            self_timed=True, next_due=lambda bot: bot.excavator.next_due(),
            recheck_minutes=lambda bot: bot.excavations.get()["recheck_min"]),
    Feature("hackings", "Piratage (expérience de Naël)", "Fait pirater en boucle par Naël Soryn l'Errant le plus proche de la planète choisie (onglet Piratage), pour son expérience : relance dès que le piratage précédent est fini et que le délai choisi est passé, et passe à l'Errant suivant si le jeu refuse la cible. Relève les Errants une fois par jour.", _run_hackings,
            self_timed=True, next_due=lambda bot: bot.hacker.next_due()),
    Feature("minings", "Forages de planètes minières", "Envoie des forages (onglet Forages) depuis les planètes choisies vers la planète minière la plus proche de la ressource voulue (Fer, Cristal, Éther), sans jamais deux forages sur la même : 1 Foreuse orbitale et le nombre de Mineurs réglé, autant de forages que de places. La flotte revient seule (soute pleine ou planète épuisée) ; la place est relancée au retour plus le délai choisi, sur la même planète minière si elle existe encore.", _run_minings,
            self_timed=True, next_due=lambda bot: bot.miner.next_due()),
    Feature("alliance_tokens", "Dons de jetons d'alliance", "Donne vos jetons d'alliance (onglet Alliance : tous, 1 ou 2 à chaque passage) à la technologie marquée « priorité de dons de l'alliance ». Ne donne rien si aucune technologie n'est prioritaire ; ne change jamais la priorité. Un jeton revient environ toutes les 2 h (6 au plus).", _run_alliance_tokens,
            timer_label="Donner des jetons toutes les"),
    Feature("quests", "Quêtes quotidiennes", "Gère les quêtes quotidiennes (Missions › Quêtes), sans réglage : récupère les quêtes réussies, accepte celles que vos fonctionnalités activées font avancer (Fouilles, Forages, Explorations, Constructions, Recherches, Population, Vaisseaux et composants, dons d'alliance) et actualise les autres tant qu'il reste des actualisations du jour. Respecte les limites du jeu : 5 acceptations, 3 actualisations, 2 cartes occupées. N'attaque, ne pille et n'échange jamais pour remplir une quête.", _run_quests,
            timer_label="Contrôler les quêtes toutes les", next_due=lambda bot: bot.quest_pass.next_due(), needs_loop=lambda bot: bot.quest_pass.needs_loop()),
    Feature("pillars", "Piliers programmés", "Ouvre ou ferme les Piliers des planètes aux dates et heures programmées (onglet Piliers) : le bot clique 1 h avant l'heure voulue (le changement prend 1 h dans le jeu) et confirme. Un changement qu'il n'a pas pu faire avec plus d'1 h de retard (bot sur OFF…) est abandonné. Ne touche jamais au champ de force.", _run_pillars,
            self_timed=True, next_due=lambda bot: bot.pillar.next_due()),
    Feature("fleets", "Retours de flottes", "Fait rentrer à l'heure voulue une flotte en vol (onglet Flottes) : le bot lit la durée de retour affichée par le jeu dans « Préparer le retour de la flotte » et confirme le rappel pour que la flotte arrive à l'heure choisie, quelques secondes avant (marge réglable). Jamais les flottes d'exploration, de fouille, de forage, de piratage ni d'espionnage.", _run_fleets,
            self_timed=True, next_due=lambda bot: bot.fleet.next_due()),
    Feature("ruins", "Recyclage des ruines (événement)", "Pendant l'événement « Ruée de Ruines » : dès que le pop-up « Nouvelle vague détectée » apparaît (ou que vous signalez la vague à la main ou par Discord), cherche les ruines sur la carte et envoie des recycleurs (Recycleur I ou II, nombre au choix ou « Max ») depuis la planète la plus proche de chaque ruine, si la flotte arrive avant l'expiration. Passe devant les autres fonctionnalités.", _run_ruins,
            self_timed=True, next_due=lambda bot: bot.ruiner.next_due(), recheck_minutes=lambda bot: 0, urgent=True),
    Feature("foundry", "Fonderie (événement)", "Envoie vos recycleurs sur la Fonderie quelques secondes après l'impact d'une attaque groupée (onglet Fonderie, semi-manuel) : vous faites reconnaître l'attaque, scanner vos recycleurs, choisir ceux qui partent, puis le bot clique « Lancer » à l'heure voulue (impact + délai réglé). Passe devant les autres fonctionnalités.", _run_foundry,
            self_timed=True, next_due=lambda bot: bot.foundry.next_due(), recheck_minutes=lambda bot: 0, urgent=True),
    Feature("combat_recycle", "Recyclage après combat", "Lit les Capteurs interstellaires, repère vos attaques (et celles qui vous visent) et envoie tous les recycleurs de la planète concernée sur le champ de débris quelques secondes après l'heure du combat (délai réglé dans l'onglet Recyclage de combat). Vous pouvez aussi programmer le recyclage d’une attaque groupée hors fonderie. Passe devant les autres fonctionnalités.", _run_combat_recycle,
            self_timed=True, next_due=lambda bot: bot.combat_recycle.next_due(), recheck_minutes=lambda bot: 0, urgent=True),
    Feature("test", "Test (ne fait rien)", "Écrit une ligne dans le journal à chaque passage. À retirer quand les vraies fonctionnalités arrivent.", _run_test),
)


class FeaturesError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__(" ; ".join(errors))
        self.errors = errors


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_entry(entry: dict, floor: float, timed: bool = True) -> dict:
    """Entrée complète et valide. Activer sans minuteur renseigné est refusé (sauf relance automatique : `timed` faux)."""
    errors: list[str] = []
    out = {"enabled": entry.get("enabled", False), "min_minutes": entry.get("min_minutes"), "max_minutes": entry.get("max_minutes"),
           "ignore_planning": entry.get("ignore_planning", False)}
    if not isinstance(out["enabled"], bool):
        errors.append("Activation : oui ou non.")
    if not isinstance(out["ignore_planning"], bool):
        errors.append("Fonctionner hors planning : oui ou non.")
    low, high = out["min_minutes"], out["max_minutes"]
    for name, value in (("minimum", low), ("maximum", high)):
        if value is not None and (not _is_number(value) or not floor <= value <= MAX_MINUTES):
            errors.append(f"Minuteur : le {name} doit être entre {floor:g} min et {MAX_MINUTES / 60:g} h.")
    if not errors and low is not None and high is not None and low > high:
        errors.append("Minuteur : le minimum dépasse le maximum.")
    if not errors and timed and out["enabled"] is True and (low is None or high is None):
        errors.append("Renseignez le minuteur (minimum et maximum en minutes) avant d'activer.")
    if errors:
        raise FeaturesError(errors)
    for key in ("min_minutes", "max_minutes"):
        if out[key] is not None:
            out[key] = float(out[key])
    return out


class FeatureStore:
    def __init__(self, data_dir: str | None, features: tuple[Feature, ...], floor: float) -> None:
        self._ids = [f.id for f in features]
        self._timed = {f.id: not f.self_timed for f in features}
        self._floor = floor
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / FILE_NAME if folder else None
        self._entries = {i: copy.deepcopy(DEFAULT_ENTRY) for i in self._ids}
        self._order = list(self._ids)
        if self._path is not None:
            self._load()

    def _load(self) -> None:
        try:
            saved = json.loads(self._path.read_text(encoding="utf8"))  # type: ignore[union-attr]
        except (OSError, ValueError):
            return  # absent ou illisible : valeurs par défaut
        if not isinstance(saved, dict):
            return
        entries = saved.get("features")
        for fid in self._ids:
            raw = entries.get(fid) if isinstance(entries, dict) else None
            if isinstance(raw, dict):
                try:
                    self._entries[fid] = validate_entry(raw, self._floor, self._timed[fid])
                except FeaturesError:
                    pass  # entrée refusée : fonctionnalité éteinte, minuteur à refaire
        order = saved.get("order")
        if isinstance(order, list):
            seen: list[str] = []
            for i in order:
                if i in self._ids and i not in seen:
                    seen.append(i)
            self._order = seen + [i for i in self._ids if i not in seen]  # nouvelle fonctionnalité : en dernier

    @property
    def persistent(self) -> bool:
        return self._path is not None

    @property
    def order(self) -> list[str]:
        return list(self._order)

    def get(self, fid: str) -> dict:
        return dict(self._entries[fid])

    def ignores_planning(self, fid: str) -> bool:
        """Activée et autorisée à travailler hors des plages du planning général."""
        entry = self._entries[fid]
        return bool(entry["enabled"] and entry["ignore_planning"])

    def any_ignores_planning(self, exclude: str | None = None) -> bool:
        return any(self.ignores_planning(fid) for fid in self._ids if fid != exclude)

    def update(self, fid: str, patch: dict) -> dict:
        if fid not in self._entries:
            raise KeyError(fid)
        cleaned = validate_entry({**self._entries[fid], **patch}, self._floor, self._timed[fid])
        self._entries[fid] = cleaned
        self._save()
        return dict(cleaned)

    def transfer(self, patches: dict[str, dict], commit: Callable[[], None]) -> None:
        """Changer les interrupteurs et le pilotage ensemble, sans réveiller une ancienne liste."""
        entries = self._entries.copy()
        for fid, patch in patches.items():
            entries[fid] = validate_entry(entries[fid] | patch, self._floor, self._timed[fid])
        changed = entries != self._entries
        if changed:
            self._write(entries)
        try:
            commit()
        except (OSError, ValueError):
            if changed:
                self._write(self._entries)
            raise
        self._entries = entries

    def set_order(self, order: list[str]) -> list[str]:
        if sorted(order) != sorted(self._ids):
            raise FeaturesError(["Priorités : la liste doit contenir chaque fonctionnalité une seule fois."])
        self._order = list(order)
        self._save()
        return self.order

    def _save(self) -> None:
        try:
            self._write(self._entries)
        except OSError:
            pass  # l'enregistrement est facultatif : le bot continue en mémoire

    def _write(self, entries: dict[str, dict]) -> None:
        if not self._path:
            return
        fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".features-")
        try:
            with os.fdopen(fd, "w", encoding="utf8") as f:
                json.dump({"order": self._order, "features": entries}, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
        finally:
            Path(tmp).unlink(missing_ok=True)
