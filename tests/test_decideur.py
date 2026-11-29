"""Tests du Decideur (MAIN) sur des suites de mesures : aucune dépendance à numba ni à Tkinter."""
import pytest

from videosurveillance.main import Decideur


def test_decideur_demarre_au_repos():
    d = Decideur(seuil_fraction=0.02, seuil_global=0.6, persistance_n=3, anti_rafale_s=30, intervalle_s=1.0)
    assert d.etat == "REPOS" and d.compteur == 0


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : Decideur.traiter")
def test_alerte_apres_persistance():
    """Mesures [0.01, 0.05, 0.05, 0.05] avec N = 3 : AUCUNE, AUCUNE, AUCUNE, ALERTE."""


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : Decideur.traiter")
def test_anti_rafale():
    """Une détection confirmée pendant le délai anti-rafale donne DETECTION_SANS_ENVOI."""


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : Decideur.traiter")
def test_changement_global():
    """Une fraction au-dessus de seuil_global donne CHANGEMENT_GLOBAL et remet le compteur à zéro."""


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : Decideur.traiter")
def test_continuite():
    """Un écart de plus de deux intervalles entre deux mesures remet le compteur à zéro."""
