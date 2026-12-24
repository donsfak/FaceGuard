"""
Régénère web/requirements-lock.txt : versions exactes de toutes les dépendances de la
plateforme web (directes et indirectes), pour une image Docker reproductible et un
audit de sécurité complet dans la CI (pip-audit).

    python scripts/verrouiller_dependances.py

À lancer avec Python 3.12 sous Linux (comme l'image Docker), après une modification
de web/requirements.txt ou pour monter de version. Rien n'est installé : pip résout
les versions (--dry-run) et en écrit le rapport.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REQUIREMENTS = ROOT / "web" / "requirements.txt"
LOCK = ROOT / "web" / "requirements-lock.txt"
HEADER = """# Versions exactes de TOUTES les dépendances de la plateforme web (directes et
# indirectes), utilisées par l'image Docker et auditées par la CI (pip-audit).
# Fichier généré, ne pas modifier à la main. Après un changement de
# web/requirements.txt, régénérer pour Python 3.12 (Linux) avec :
#   python scripts/verrouiller_dependances.py
"""


def main():
    if sys.version_info[:2] != (3, 12):
        print(f"Attention : Python {sys.version.split()[0]} ; l'image Docker utilise Python 3.12.")
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.json"
        subprocess.run([sys.executable, "-m", "pip", "install", "--dry-run", "--ignore-installed", "--quiet",
                        "--report", str(report), "-r", str(REQUIREMENTS)], check=True)
        installs = json.loads(report.read_text())["install"]
    pins = sorted((i["metadata"]["name"].lower().replace("_", "-"), i["metadata"]["version"]) for i in installs)
    LOCK.write_text(HEADER + "".join(f"{name}=={version}\n" for name, version in pins))
    print(f"{LOCK.relative_to(ROOT)} : {len(pins)} paquets.")


if __name__ == "__main__":
    main()
