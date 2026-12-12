"""Génère 3 captures de la même maquette (3 tempéraments). Usage : python rendre.py"""
from pathlib import Path
from playwright.sync_api import sync_playwright

ICI = Path(__file__).resolve().parent
VARIANTES = [("A", "A — Technique, rigoureux, dense"), ("B", "B — Moderne, fluide, arrondi"), ("C", "C — Minimaliste, très aéré")]


def main() -> None:
    source = (ICI / "maquette.html").read_text(encoding="utf-8")
    with sync_playwright() as p:
        nav = p.chromium.launch()
        page = nav.new_page(viewport={"width": 1100, "height": 600})
        for code, label in VARIANTES:
            html = source.replace("VARIANT", code).replace("LABEL", label)
            page.set_content(html)
            page.screenshot(path=str(ICI / f"phase1-{code}.png"), full_page=True)
        nav.close()


if __name__ == "__main__":
    main()
