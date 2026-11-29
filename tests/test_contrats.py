"""Tests des contrats entre composants : interfaces et règles de dépendance (section 4)."""
import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

from videosurveillance.api import ServiceAlerte
from videosurveillance.calcul import MoteurCalcul, MoteurNumba, MoteurNumpy
from videosurveillance.main import IControle

RACINE = Path(__file__).resolve().parent.parent


def test_interfaces_sont_abstraites():
    for interface in (IControle, MoteurCalcul, ServiceAlerte):
        with pytest.raises(TypeError):
            interface()


def test_icontrole_expose_les_methodes_du_document():
    for nom in ("lire_config", "appliquer_config", "demarrer", "arreter", "fermer"):
        assert inspect.isfunction(getattr(IControle, nom))


def test_deux_moteurs_seulement():
    assert {MoteurNumpy.nom, MoteurNumba.nom} == {"numpy", "numba"}
    assert issubclass(MoteurNumpy, MoteurCalcul) and issubclass(MoteurNumba, MoteurCalcul)


@pytest.mark.parametrize("module, interdits", [
    ("videosurveillance.calcul", ["tkinter", "requests", "videosurveillance.gui", "videosurveillance.main",
                                  "videosurveillance.camera", "videosurveillance.api"]),
    ("videosurveillance.main", ["tkinter", "videosurveillance.gui"]),
    ("videosurveillance.camera", ["tkinter", "videosurveillance.gui", "videosurveillance.calcul"]),
    ("videosurveillance.api", ["tkinter", "videosurveillance.gui", "videosurveillance.calcul"]),
    ("videosurveillance.messages", ["tkinter", "videosurveillance.gui", "videosurveillance.main"]),
])
def test_regles_de_dependance(module, interdits):
    """Chaque module s'importe seul, dans un interpréteur neuf, sans charger ce qui lui est interdit."""
    code = (f"import sys, json, {module}; "
            f"print(json.dumps([n for n in {interdits!r} if n in sys.modules]))")
    sortie = subprocess.run([sys.executable, "-c", code], cwd=RACINE, capture_output=True, text=True, check=True)
    assert json.loads(sortie.stdout) == []


def test_modeles_de_configuration_valides():
    config = json.loads((RACINE / "config.exemple.json").read_text(encoding="utf-8"))
    assert config["moteur"] in ("auto", "numpy", "numba")
    assert config["camera_authentification"] in ("aucune", "basic", "digest")
    secrets = json.loads((RACINE / "secrets.exemple.json").read_text(encoding="utf-8"))
    for cle, valeur in secrets.items():
        assert valeur == [] or str(valeur).startswith("<"), f"{cle} doit rester un espace réservé"


def test_secrets_exclus_du_depot():
    ignores = (RACINE / ".gitignore").read_text(encoding="utf-8").splitlines()
    for fichier in ("config.json", "secrets.json", "journaux/"):
        assert fichier in ignores
