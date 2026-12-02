"""Tests de SuperviseurCalcul (A3.2) : lancement « spawn », Pret, file de capacité 1, arrêt borné puis forcé.

Chaque test lance un vrai processus, comme sous Windows. Les faux CALCUL ci-dessous sont des
fonctions du module, pour que le processus « spawn » puisse les retrouver par leur nom.
"""
import logging
import multiprocessing
import time

import numpy as np
import pytest

from videosurveillance.main import ErreurDemarrageCalcul, SuperviseurCalcul
from videosurveillance.messages import (
    Arret, ConfigCalcul, ErreurCalcul, Image, Pret, Reinitialiser, ResultatMesure,
)

PLEIN_ECRAN = ConfigCalcul(roi=(0, 0, 640, 480))
DELAI_PRET_S = 60.0          # large : démarrage d'un interpréteur, import de NumPy, chauffe
ATTENTE_FAUX_CALCUL_S = 1.0  # le faux CALCUL ne lit rien pendant ce temps


def _image(id_image: int) -> Image:
    return Image(id_image=id_image, horodatage=float(id_image), pixels=np.zeros((480, 640), dtype=np.uint8))


# ------------------------------------------------------------------ faux CALCUL (processus enfants)

def _lecture_differee(taches, resultats, moteur, config):
    """Envoie Pret, ne lit rien pendant un moment, puis renvoie le nom de chaque message reçu."""
    resultats.put(Pret(moteur="faux"))
    time.sleep(ATTENTE_FAUX_CALCUL_S)
    while True:
        message = taches.get()
        if isinstance(message, Arret):
            return
        resultats.put((type(message).__name__, getattr(message, "id_image", None)))


def _ignore_arret(taches, resultats, moteur, config):
    """Envoie Pret puis lit tous les messages sans jamais s'arrêter, Arret compris."""
    resultats.put(Pret(moteur="faux"))
    while True:
        taches.get()


def _erreur_au_demarrage(taches, resultats, moteur, config):
    resultats.put(ErreurCalcul(None, "démarrage de CALCUL impossible : panne simulée"))


def _muet(taches, resultats, moteur, config):
    time.sleep(60)


def _termine_aussitot(taches, resultats, moteur, config):
    raise SystemExit(3)


# ------------------------------------------------------------------ outils

@pytest.fixture
def superviseurs():
    """Fabrique de superviseurs ; chacun est arrêté à la fin du test, même en cas d'échec."""
    crees = []

    def fabriquer(cible=None):
        superviseur = SuperviseurCalcul() if cible is None else SuperviseurCalcul(cible=cible)
        crees.append(superviseur)
        return superviseur

    yield fabriquer
    for superviseur in crees:
        superviseur.arreter(2.0)


# ------------------------------------------------------------------ tests

def test_sans_lancement():
    superviseur = SuperviseurCalcul()
    assert not superviseur.est_actif()
    superviseur.arreter(1.0)                                         # sans effet
    with pytest.raises(RuntimeError):
        superviseur.envoyer(_image(1))
    with pytest.raises(RuntimeError):
        superviseur.recevoir(0.1)


def test_chaine_complete_avec_le_vrai_calcul(superviseurs, caplog):
    """Pret, processus daemon, une mesure par image, recevoir sans message, arrêt propre dans le délai."""
    superviseur = superviseurs()
    superviseur.lancer("numpy", PLEIN_ECRAN)
    assert superviseur.attendre_pret(DELAI_PRET_S) == Pret(moteur="numpy", raison_repli=None)
    assert superviseur.est_actif()
    calcul = [p for p in multiprocessing.active_children() if p.name == "CALCUL"]
    assert len(calcul) == 1 and calcul[0].daemon

    assert superviseur.recevoir(0.2) is None                         # aucun message : None après le délai
    for id_image in (1, 2, 3):
        superviseur.envoyer(_image(id_image))
        mesure = superviseur.recevoir(10.0)
        assert isinstance(mesure, ResultatMesure) and mesure.id_image == id_image
    assert superviseur.images_retirees == 0

    debut = time.monotonic()
    with caplog.at_level(logging.WARNING, logger="videosurveillance"):
        superviseur.arreter(10.0)
    assert time.monotonic() - debut < 10.0
    assert not superviseur.est_actif()
    assert superviseur.code_sortie == 0                              # fin normale, sur Arret
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_file_pleine_retire_les_images_les_plus_anciennes(superviseurs, caplog):
    superviseur = superviseurs(_lecture_differee)
    superviseur.lancer("numpy", PLEIN_ECRAN)
    superviseur.attendre_pret(DELAI_PRET_S)
    with caplog.at_level(logging.WARNING, logger="videosurveillance"):
        for id_image in (1, 2, 3):                                   # le faux CALCUL ne lit pas encore
            superviseur.envoyer(_image(id_image))
    assert superviseur.images_retirees == 2
    assert superviseur.recevoir(10.0) == ("Image", 3)                # seule la plus récente est analysée
    assert superviseur.recevoir(0.5) is None
    retraits = [r for r in caplog.records if "ImageRetiree" in r.getMessage()]
    assert len(retraits) == 2 and all(r.levelno == logging.WARNING for r in retraits)


def test_une_commande_n_est_jamais_retiree(superviseurs):
    """Image après une commande : l'image est retirée. Commande après une commande : la seconde attend."""
    superviseur = superviseurs(_lecture_differee)
    superviseur.lancer("numpy", PLEIN_ECRAN)
    superviseur.attendre_pret(DELAI_PRET_S)
    superviseur.envoyer(Reinitialiser())
    superviseur.envoyer(_image(1))                                   # retirée : la commande reste
    assert superviseur.images_retirees == 1
    superviseur.envoyer(PLEIN_ECRAN)                                 # attend que CALCUL prenne Reinitialiser
    recus = [superviseur.recevoir(10.0) for _ in range(2)]
    assert recus == [("Reinitialiser", None), ("ConfigCalcul", None)]  # aucune commande perdue, dans l'ordre
    assert superviseur.images_retirees == 1


def test_image_en_attente_retiree_par_une_commande(superviseurs):
    superviseur = superviseurs(_lecture_differee)
    superviseur.lancer("numpy", PLEIN_ECRAN)
    superviseur.attendre_pret(DELAI_PRET_S)
    superviseur.envoyer(_image(1))
    superviseur.envoyer(Reinitialiser())                             # l'image 1 cède sa place
    assert superviseur.images_retirees == 1
    assert superviseur.recevoir(10.0) == ("Reinitialiser", None)


def test_arret_force_si_calcul_ne_s_arrete_pas(superviseurs, caplog):
    superviseur = superviseurs(_ignore_arret)
    superviseur.lancer("numpy", PLEIN_ECRAN)
    superviseur.attendre_pret(DELAI_PRET_S)
    debut = time.monotonic()
    with caplog.at_level(logging.WARNING, logger="videosurveillance"):
        superviseur.arreter(0.5)
    duree = time.monotonic() - debut
    assert 0.5 <= duree < 5.0                                        # délai accordé, puis arrêt forcé
    assert not superviseur.est_actif()
    assert superviseur.code_sortie != 0
    assert any("ArretForce" in r.getMessage() for r in caplog.records)


def test_demarrage_en_erreur(superviseurs):
    superviseur = superviseurs(_erreur_au_demarrage)
    superviseur.lancer("numpy", PLEIN_ECRAN)
    with pytest.raises(ErreurDemarrageCalcul, match="panne simulée"):
        superviseur.attendre_pret(DELAI_PRET_S)


def test_demarrage_sans_pret_dans_le_delai(superviseurs):
    superviseur = superviseurs(_muet)
    superviseur.lancer("numpy", PLEIN_ECRAN)
    debut = time.monotonic()
    with pytest.raises(ErreurDemarrageCalcul, match="délai"):
        superviseur.attendre_pret(0.5)
    assert time.monotonic() - debut < 5.0
    superviseur.arreter(0.5)
    assert not superviseur.est_actif()


def test_processus_termine_avant_pret(superviseurs):
    superviseur = superviseurs(_termine_aussitot)
    superviseur.lancer("numpy", PLEIN_ECRAN)
    debut = time.monotonic()
    with pytest.raises(ErreurDemarrageCalcul, match="code de sortie 3"):
        superviseur.attendre_pret(DELAI_PRET_S)
    assert time.monotonic() - debut < DELAI_PRET_S / 2              # sans attendre tout le délai


def test_relance_apres_arret(superviseurs):
    superviseur = superviseurs(_lecture_differee)
    superviseur.lancer("numpy", PLEIN_ECRAN)
    superviseur.attendre_pret(DELAI_PRET_S)
    with pytest.raises(RuntimeError):
        superviseur.lancer("numpy", PLEIN_ECRAN)                     # déjà lancé
    superviseur.envoyer(_image(1))
    superviseur.envoyer(_image(2))
    assert superviseur.images_retirees == 1
    superviseur.arreter(5.0)

    superviseur.lancer("numpy", PLEIN_ECRAN)                         # nouvelle session
    assert superviseur.images_retirees == 0
    assert isinstance(superviseur.attendre_pret(DELAI_PRET_S), Pret)
    superviseur.envoyer(_image(3))
    assert superviseur.recevoir(10.0) == ("Image", 3)
