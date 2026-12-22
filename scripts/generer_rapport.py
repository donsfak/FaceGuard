"""
Génère docs/FaceGuard_rapport_projet.pdf à partir de sa source HTML
(docs/rapport/rapport.html), avec Chromium en mode headless — le même moteur
que pour la première version du rapport.

Prérequis (une fois) :
    pip install playwright && python -m playwright install chromium-headless-shell

Usage :
    python scripts/generer_rapport.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "docs" / "rapport" / "rapport.html"
OUTPUT = ROOT / "docs" / "FaceGuard_rapport_projet.pdf"


def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("[ERREUR] pip install playwright && python -m playwright install chromium-headless-shell")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(SOURCE.as_uri(), wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        # Format, marges et pieds de page viennent de la règle @page du HTML.
        page.pdf(path=str(OUTPUT), prefer_css_page_size=True, print_background=True)
        browser.close()
    print(f"[OK] {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
