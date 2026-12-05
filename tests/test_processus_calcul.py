"""Tests du processus CALCUL (A3.1) : choix du moteur, Pret, boucle des messages, erreurs (tableau 23).

La plupart des tests appellent executer() dans le processus du test, avec des files queue.Queue :
executer ne se sert que de put() et get(), et le message Arret, déposé d'avance, termine la boucle.
Un dernier test lance un vrai processus « spawn », comme sous Windows.
"""
import multiprocessing
import queue

import numpy as np

from videosurveillance import calcul
from videosurveillance.calcul import MoteurCalcul, executer
from videosurveillance.messages import Arret, ConfigCalcul, ErreurCalcul, Image, Pret, Reinitialiser, ResultatMesure

PLEIN_ECRAN = ConfigCalcul(roi=(0, 0, 640, 480))


def _image(id_image: int, valeur: int = 0) -> Image:
    return Image(id_image=id_image, horodatage=float(id_image), pixels=np.full((480, 640), valeur, dtype=np.uint8))


def _lancer(messages, moteur: str = "numpy", config: ConfigCalcul = PLEIN_ECRAN) -> list:
    """Exécute CALCUL sur une suite de messages (Arret ajouté à la fin) et renvoie tous les résultats."""
    taches, resultats = queue.Queue(), queue.Queue()
    for message in [*messages, Arret()]:
        taches.put(message)
    executer(taches, resultats, moteur, config)
    sortie = []
    while not resultats.empty():
        sortie.append(resultats.get())
    return sortie


def test_pret_puis_une_mesure_par_image():
    sortie = _lancer([_image(1), _image(2), _image(3)])
    assert sortie[0] == Pret(moteur="numpy", raison_repli=None)
    assert [type(r) for r in sortie[1:]] == [ResultatMesure] * 3
    assert [r.id_image for r in sortie[1:]] == [1, 2, 3]
    assert all(r.fraction_changee == 0.0 for r in sortie[1:])


def test_auto_retient_un_moteur_et_explique_le_repli():
    pret = _lancer([], moteur="auto")[0]
    assert isinstance(pret, Pret) and pret.moteur in ("numpy", "numba")
    if pret.moteur == "numpy":
        assert pret.raison_repli                                     # le repli est toujours expliqué


def test_arret_seul_termine_la_boucle():
    assert _lancer([]) == [Pret(moteur="numpy", raison_repli=None)]


def test_reinitialiser_prend_l_image_suivante_comme_reference():
    sortie = _lancer([_image(1, 0), _image(2, 255), Reinitialiser(), _image(3, 255), _image(4, 255)])
    fractions = [r.fraction_changee for r in sortie[1:]]
    assert fractions == [0.0, 1.0, 0.0, 0.0]


def test_config_change_la_zone_sans_effacer_la_reference():
    moitie_droite = np.zeros((480, 640), dtype=np.uint8)
    moitie_droite[:, 320:] = 255
    sortie = _lancer([
        _image(1, 0),                                                # référence noire
        # Zone à gauche, loin de la frontière : le lissage étale le bord du changement d'un pixel.
        ConfigCalcul(roi=(0, 0, 300, 480)),
        Image(id_image=2, horodatage=2.0, pixels=moitie_droite),     # changement hors de la zone
        ConfigCalcul(roi=(0, 0, 640, 480)),                          # retour à l'image complète
        Image(id_image=3, horodatage=3.0, pixels=moitie_droite),
    ])
    assert [type(r) for r in sortie] == [Pret, ResultatMesure, ResultatMesure, ResultatMesure]
    assert sortie[2].fraction_changee == 0.0
    # La référence n'a pas été effacée par Config : la moitié droite est toujours vue comme changée.
    assert sortie[3].fraction_changee > 0.45


def test_image_invalide_donne_une_erreur_et_le_traitement_continue():
    mauvaise_forme = Image(id_image=2, horodatage=2.0, pixels=np.zeros((100, 100), dtype=np.uint8))
    mauvais_type = Image(id_image=3, horodatage=3.0, pixels=np.zeros((480, 640), dtype=np.float32))
    sortie = _lancer([_image(1), mauvaise_forme, mauvais_type, _image(4)])
    assert [type(r) for r in sortie] == [Pret, ResultatMesure, ErreurCalcul, ErreurCalcul, ResultatMesure]
    assert (sortie[2].id_image, sortie[3].id_image) == (2, 3)
    assert "(100, 100)" in sortie[2].description and "float32" in sortie[3].description


def test_zone_vide_donne_une_erreur_et_aucune_mesure():
    zone_vide = ConfigCalcul(roi=(0, 0, 640, 480), masques=[(0, 0, 640, 480)])
    sortie = _lancer([zone_vide, _image(1)])
    assert [type(r) for r in sortie] == [Pret, ErreurCalcul, ErreurCalcul]
    assert sortie[1].id_image is None and "aucun pixel" in sortie[1].description
    assert sortie[2].id_image == 1


def test_message_inconnu_est_signale_et_ignore():
    sortie = _lancer(["bonjour", _image(1)])
    assert [type(r) for r in sortie] == [Pret, ErreurCalcul, ResultatMesure]
    assert "str" in sortie[1].description


class _MoteurDefaillant(MoteurCalcul):
    """Simule un moteur numba qui tombe en panne après la chauffe."""

    nom = "numba"

    def __init__(self) -> None:
        self.appels = 0

    def compter_changements(self, pixels, etat) -> int:
        self.appels += 1
        if self.appels > 2:                                          # la chauffe (2 appels) réussit
            raise RuntimeError("erreur CUDA simulée")
        return 0


def test_moteur_numba_defaillant_bascule_sur_numpy(monkeypatch):
    monkeypatch.setattr(calcul, "choisir_moteur", lambda demande: (_MoteurDefaillant(), None))
    sortie = _lancer([_image(1, 0), _image(2, 0), _image(3, 255)], moteur="numba")
    assert sortie[0] == Pret(moteur="numba", raison_repli=None)
    assert isinstance(sortie[1], ErreurCalcul) and "repli sur NumPy" in sortie[1].description
    # Nouveau Pret : MAIN affiche le moteur NumPy et la raison du repli.
    assert sortie[2].moteur == "numpy" and "défaillant" in sortie[2].raison_repli
    # Référence réinitialisée : l'image 2 devient la référence (f = 0), l'image 3 est mesurée par NumPy.
    assert [r.fraction_changee for r in sortie[3:]] == [0.0, 1.0]


def test_demarrage_impossible_donne_une_erreur_au_lieu_de_pret(monkeypatch):
    def choix_en_panne(demande):
        raise RuntimeError("panne au démarrage")

    monkeypatch.setattr(calcul, "choisir_moteur", choix_en_panne)
    sortie = _lancer([_image(1)])
    assert len(sortie) == 1 and isinstance(sortie[0], ErreurCalcul)
    assert sortie[0].id_image is None and "panne au démarrage" in sortie[0].description


def test_vrai_processus_spawn():
    """Comme sous Windows : nouveau processus, files multiprocessing, Pret, une mesure, arrêt propre."""
    contexte = multiprocessing.get_context("spawn")
    taches, resultats = contexte.Queue(maxsize=1), contexte.Queue()
    processus = contexte.Process(target=executer, args=(taches, resultats, "numpy", PLEIN_ECRAN), daemon=True)
    processus.start()
    try:
        assert isinstance(resultats.get(timeout=60), Pret)
        taches.put(_image(1))
        mesure = resultats.get(timeout=10)
        assert isinstance(mesure, ResultatMesure) and mesure.id_image == 1
        taches.put(Arret())
        processus.join(timeout=10)
        assert not processus.is_alive() and processus.exitcode == 0
    finally:
        if processus.is_alive():
            processus.terminate()
