"""Télécharge les icônes (SVG) de 3 bibliothèques pour la maquette phase 6. Usage : python recuperer.py"""
import sys
import urllib.request
from pathlib import Path

ICI = Path(__file__).resolve().parent / "icones"
NOMS = ["plus", "fermer", "valider", "deplier", "reglages", "actualiser", "lecture", "pause", "recherche", "alerte", "info", "fusee", "planete", "recherches", "usine"]
BIBLIOS = {
    "lucide": ("https://unpkg.com/lucide-static@0.468.0/icons/{}.svg",
               ["plus", "x", "check", "chevron-down", "settings", "refresh-cw", "play", "pause", "search", "triangle-alert", "info", "rocket", "globe", "flask-conical", "factory"]),
    "phosphor": ("https://unpkg.com/@phosphor-icons/core@2.1.1/assets/regular/{}.svg",
                 ["plus", "x", "check", "caret-down", "gear", "arrows-clockwise", "play", "pause", "magnifying-glass", "warning", "info", "rocket", "globe", "flask", "factory"]),
    "heroicons": ("https://unpkg.com/heroicons@2.1.5/24/outline/{}.svg",
                  ["plus", "x-mark", "check", "chevron-down", "cog-6-tooth", "arrow-path", "play", "pause", "magnifying-glass", "exclamation-triangle", "information-circle", "rocket-launch", "globe-alt", "beaker", "building-office-2"]),
}


def main() -> int:
    manque = 0
    for biblio, (modele, noms) in BIBLIOS.items():
        for nom, source in zip(NOMS, noms):
            try:
                with urllib.request.urlopen(modele.format(source), timeout=20) as r:
                    svg = r.read().decode("utf-8")
            except OSError as e:
                sys.stderr.write(f"{biblio}/{source}: {e}\n")
                manque += 1
                continue
            if "<svg" not in svg:
                manque += 1
                continue
            (ICI / f"{biblio}-{nom}.svg").write_text(svg, encoding="utf-8")
    return manque


if __name__ == "__main__":
    sys.exit(main())
