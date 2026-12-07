"""Carte graphique du navigateur : NVIDIA d'abord, Intel en secours, processeur en dernier recours.

Sans carte graphique, Chromium dessine la carte du jeu avec le processeur (SwiftShader) et occupe plusieurs cœurs en
continu. Ici, l'hôte essaie chaque candidat dans l'ordre et VÉRIFIE ce que Chromium utilise vraiment (la carte que lui
annonce WebGL) : une carte « acceptée » sans que le navigateur s'en serve compterait pour rien. Le message d'erreur de
chaque carte écartée est gardé pour l'afficher dans l'interface.
"""

from __future__ import annotations

import asyncio
import glob
import os
import shutil
from dataclasses import dataclass, field

# Mot que doit contenir le nom de la carte annoncée par WebGL pour que le candidat soit validé
_MARQUES = {"nvidia": "nvidia", "intel": "intel"}
MODES = ("auto", "nvidia", "intel", "logiciel")
LIBELLES = {"nvidia": "NVIDIA", "intel": "Intel", "logiciel": "processeur (sans carte graphique)"}

_OPTIONS_GPU = ["--ignore-gpu-blocklist", "--enable-gpu-rasterization"]
_MESA_EGL = "/usr/share/glvnd/egl_vendor.d/50_mesa.json"
NVIDIA_SMI_DELAI = 5.0


@dataclass(frozen=True)
class Candidat:
    """Une façon de lancer Chromium : son nom, ses options et les variables d'environnement à ajouter."""
    nom: str
    options: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class EtatGpu:
    """Ce qui a été retenu, pour l'interface : mode, carte annoncée par le navigateur, erreurs des cartes écartées."""
    mode: str = ""  # vide tant que le navigateur n'a pas été lancé
    carte: str = ""
    erreurs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"mode": self.mode, "libelle": LIBELLES.get(self.mode, ""), "carte": self.carte, "erreurs": list(self.erreurs)}


def _egl(*, vulkan: bool = False) -> tuple[str, ...]:
    """Options de rendu par la carte (EGL, ou Vulkan quand EGL ne marche pas)."""
    if vulkan:
        return ("--use-angle=vulkan", "--enable-features=Vulkan", *_OPTIONS_GPU)
    return ("--use-gl=angle", "--use-angle=gl-egl", *_OPTIONS_GPU)


def nvidia_attendue(env: dict[str, str] | None = None) -> bool:
    """Vrai si le conteneur est censé voir une carte NVIDIA (périphérique présent, ou demandé au runtime Docker)."""
    env = os.environ if env is None else env
    if os.path.exists("/dev/nvidiactl") or glob.glob("/dev/nvidia[0-9]*"):
        return True
    return env.get("NVIDIA_VISIBLE_DEVICES", "").strip().lower() not in ("", "none", "void")


def intel_possible() -> bool:
    """Vrai si un périphérique de rendu (/dev/dri/renderD*) est visible : seul cas où Mesa peut dessiner."""
    return bool(glob.glob("/dev/dri/renderD*"))


def candidats(mode: str, *, nvidia: bool, intel: bool) -> list[Candidat]:
    """Candidats à essayer dans l’ordre ; le processeur est toujours le dernier, pour que le bot démarre quoi qu’il arrive."""
    liste: list[Candidat] = []
    if mode in ("auto", "nvidia") and (nvidia or mode == "nvidia"):
        # Vulkan d'abord : mesuré dans l'image sur l'écran virtuel (Xvnc), EGL y retombe sur llvmpipe (processeur)
        liste += [Candidat("nvidia", _egl(vulkan=True)), Candidat("nvidia", _egl())]
    if mode in ("auto", "intel") and (intel or mode == "intel"):
        liste.append(Candidat("intel", _egl(), {"__EGL_VENDOR_LIBRARY_FILENAMES": _MESA_EGL}))
    liste.append(Candidat("logiciel"))
    return liste


def carte_valide(candidat: Candidat, carte: str) -> bool:
    """Le navigateur dessine-t-il bien avec la carte demandée ? (le processeur est toujours accepté)"""
    marque = _MARQUES.get(candidat.nom)
    return marque is None or marque in carte.lower()


async def diagnostic_nvidia() -> str:
    """Réponse de `nvidia-smi` (message d'erreur du pilote), vide si l'outil n'existe pas dans le conteneur."""
    chemin = shutil.which("nvidia-smi")
    if chemin is None:
        return "nvidia-smi absent du conteneur (kit NVIDIA non actif ?)"
    try:
        proc = await asyncio.create_subprocess_exec(
            chemin, "-L", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        sortie, _ = await asyncio.wait_for(proc.communicate(), NVIDIA_SMI_DELAI)
    except (OSError, asyncio.TimeoutError):
        return "nvidia-smi ne répond pas"
    texte = sortie.decode("utf-8", "replace").strip()
    return "" if proc.returncode == 0 else f"nvidia-smi : {texte[:300]}"


def rendu_inaccessible() -> list[str]:
    """Périphériques /dev/dri/renderD* que l'utilisateur du conteneur ne peut pas ouvrir (groupe « render » absent)."""
    return [n for n in sorted(glob.glob("/dev/dri/renderD*")) if not os.access(n, os.R_OK | os.W_OK)]


def erreur_candidat(candidat: Candidat, detail: str) -> str:
    """Phrase d'erreur lisible pour l'interface ; pour l'Intel, ajoute la cause probable si le périphérique est fermé."""
    variante = " (Vulkan)" if "--use-angle=vulkan" in candidat.options else ""
    fermes = rendu_inaccessible() if candidat.nom == "intel" else []
    if fermes and len(fermes) == len(glob.glob("/dev/dri/renderD*")):
        detail += f" — cause probable : {', '.join(fermes)} inaccessible (le conteneur n'a pas le groupe « render »)"
    return f"{LIBELLES.get(candidat.nom, candidat.nom)}{variante} : {detail}"


def erreurs_utiles(etat: EtatGpu) -> list[str]:
    """Erreurs des cartes réellement écartées : celles d'une première variante d'une carte finalement utilisée n'en font pas partie."""
    marque = LIBELLES.get(etat.mode, "")
    return [e for e in etat.erreurs if not marque or not e.startswith(marque)]
