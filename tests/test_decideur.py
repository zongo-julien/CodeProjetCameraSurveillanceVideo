"""Tests du Decideur (MAIN) sur des suites de mesures : aucune dépendance à numba ni à Tkinter."""
import pytest

from videosurveillance.main import Decideur, Decision
from videosurveillance.messages import ResultatMesure

A, R, S, G = Decision.ALERTE, Decision.AUCUNE, Decision.DETECTION_SANS_ENVOI, Decision.CHANGEMENT_GLOBAL


def _decideur(**parametres) -> Decideur:
    valeurs = dict(seuil_fraction=0.02, seuil_global=0.6, persistance_n=3, anti_rafale_s=30, intervalle_s=1.0)
    valeurs.update(parametres)
    return Decideur(**valeurs)


def _suite(decideur, fractions, debut=0.0, pas=1.0):
    """Décisions pour une suite de fractions espacées de `pas` secondes."""
    return [decideur.traiter(ResultatMesure(i, debut + i * pas, f, 1.0)) for i, f in enumerate(fractions)]


def test_decideur_demarre_au_repos():
    d = Decideur(seuil_fraction=0.02, seuil_global=0.6, persistance_n=3, anti_rafale_s=30, intervalle_s=1.0)
    assert d.etat == "REPOS" and d.compteur == 0


def test_alerte_apres_persistance():
    """Mesures [0.01, 0.05, 0.05, 0.05] avec N = 3 : AUCUNE, AUCUNE, AUCUNE, ALERTE."""
    d = _decideur()
    assert _suite(d, [0.01, 0.05, 0.05, 0.05]) == [R, R, R, A]
    assert d.etat == "ALERTE" and d.compteur == 0 and d.derniere_alerte == 3.0


def test_etats_repos_suspect():
    d = _decideur()
    _suite(d, [0.05])
    assert d.etat == "SUSPECT" and d.compteur == 1
    d.traiter(ResultatMesure(1, 1.0, 0.01, 1.0))
    assert d.etat == "REPOS" and d.compteur == 0


def test_une_mesure_sous_le_seuil_interrompt_la_persistance():
    assert _suite(_decideur(), [0.05, 0.05, 0.01, 0.05, 0.05, 0.05]) == [R, R, R, R, R, A]


def test_seuil_strictement_depasse():
    assert _suite(_decideur(persistance_n=1), [0.02, 0.0201]) == [R, A]


def test_anti_rafale():
    """Une détection confirmée pendant le délai anti-rafale donne DETECTION_SANS_ENVOI."""
    d = _decideur()
    assert _suite(d, [0.05] * 6) == [R, R, A, R, R, S]
    assert d.etat == "ALERTE" and d.derniere_alerte == 2.0
    # Délai écoulé (30 s après la première alerte) : nouvelle alerte, retour par REPOS.
    assert _suite(d, [0.05] * 3, debut=31.0) == [R, R, A]
    assert d.derniere_alerte == 33.0


def test_changement_global():
    """Une fraction au-dessus de seuil_global donne CHANGEMENT_GLOBAL et remet le compteur à zéro."""
    d = _decideur()
    assert _suite(d, [0.05, 0.05, 0.7, 0.05, 0.05, 0.05]) == [R, R, G, R, R, A]
    d2 = _decideur()
    _suite(d2, [0.05, 0.05, 0.9])
    assert d2.compteur == 0 and d2.etat == "REPOS"


def test_continuite():
    """Un écart de plus de deux intervalles entre deux mesures remet le compteur à zéro."""
    d = _decideur()
    assert _suite(d, [0.05, 0.05]) == [R, R]
    assert d.traiter(ResultatMesure(2, 1.0 + 2.5, 0.05, 1.0)) == R     # écart de 2,5 s > 2 intervalles
    assert d.compteur == 1
    assert d.traiter(ResultatMesure(3, 4.5, 0.05, 1.0)) == R
    assert d.traiter(ResultatMesure(4, 6.5, 0.05, 1.0)) == A          # écart de 2 s : continuité conservée


def test_reinitialiser():
    d = _decideur()
    _suite(d, [0.05] * 3)
    d.reinitialiser()
    assert d.etat == "REPOS" and d.compteur == 0 and d.derniere_alerte is None
    assert _suite(d, [0.05] * 3, debut=5.0) == [R, R, A]
