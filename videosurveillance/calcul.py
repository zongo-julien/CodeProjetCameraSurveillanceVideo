"""Composant CALCUL : mesure du changement, exécuté dans un processus séparé (CC4).

Ce module doit rester importable seul (démarrage « spawn » sous Windows) : il n'importe
ni Tkinter, ni requests, ni les autres composants. numba est importé seulement dans le
moteur numba, au moment de la sélection.

Deux moteurs : NumPy sur CPU (référence, repli) et numba sur GPU (CUDA).
Responsable : Abdoul Razack Zongo. Référence : document « 3.0 Composantes » V2, section 2.4.
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from videosurveillance.messages import (
    Arret, ConfigCalcul, ErreurCalcul, Image, Pret, Reinitialiser, ResultatMesure,
)

HAUTEUR, LARGEUR = 480, 640


@dataclass
class EtatDetection:
    reference: Optional[np.ndarray] = None               # float32, (480, 640)
    masque_k: Optional[np.ndarray] = None                # bool, (480, 640) : pixels comptés
    seuil_pixel: int = 25
    alpha: float = 0.05
    initialisee: bool = False


class MoteurCalcul(ABC):
    """Interface commune aux moteurs (patron Stratégie)."""

    nom: str = ""

    @abstractmethod
    def compter_changements(self, pixels: np.ndarray, etat: EtatDetection) -> int:
        """Lissage 3 x 3, différence, binarisation, comptage dans K, mise à jour de la référence.

        Renvoie le nombre de pixels changés ; met à jour etat.reference sur place.
        """


def _compte_voisins(hauteur: int, largeur: int) -> np.ndarray:
    """Nombre de voisins disponibles dans la fenêtre 3 x 3 de chaque pixel (9, 6 au bord, 4 au coin)."""
    lignes = np.full(hauteur, 3.0, dtype=np.float32)
    colonnes = np.full(largeur, 3.0, dtype=np.float32)
    lignes[[0, -1]] = 2.0
    colonnes[[0, -1]] = 2.0
    return np.outer(lignes, colonnes)


def lisser_3x3(image: np.ndarray, compte: Optional[np.ndarray] = None) -> np.ndarray:
    """Moyenne 3 x 3 en float32 ; sur le bord, moyenne des voisins disponibles (étape 2).

    Filtre séparable : somme sur trois lignes, puis sur trois colonnes, puis division par le
    nombre de voisins réellement présents.
    """
    x = image.astype(np.float32)
    lignes = x.copy()
    lignes[1:, :] += x[:-1, :]
    lignes[:-1, :] += x[1:, :]
    somme = lignes.copy()
    somme[:, 1:] += lignes[:, :-1]
    somme[:, :-1] += lignes[:, 1:]
    if compte is None:
        compte = _compte_voisins(*x.shape)
    return somme / compte


class MoteurNumpy(MoteurCalcul):
    """Moteur CPU en NumPy : version de référence et repli."""

    nom = "numpy"

    def __init__(self) -> None:
        self._compte = _compte_voisins(HAUTEUR, LARGEUR)

    def compter_changements(self, pixels: np.ndarray, etat: EtatDetection) -> int:
        compte = self._compte if pixels.shape == self._compte.shape else None
        lissee = lisser_3x3(pixels, compte)                                  # étape 2 : L
        if not etat.initialisee or etat.reference is None:                   # étape 1 : B = L, f = 0
            etat.reference = lissee
            etat.initialisee = True
            return 0
        difference = np.abs(lissee - etat.reference)                         # étape 3 : D = |L - B|
        changes = (difference > etat.seuil_pixel) & etat.masque_k            # étape 4
        nombre = int(np.count_nonzero(changes))
        etat.reference *= (1.0 - etat.alpha)                                 # étape 6, sur place
        etat.reference += np.float32(etat.alpha) * lissee
        return nombre


class MoteurNumba(MoteurCalcul):
    """Moteur GPU en numba (cible CUDA, paquet numba-cuda)."""

    nom = "numba"

    def compter_changements(self, pixels: np.ndarray, etat: EtatDetection) -> int:
        raise NotImplementedError("À réaliser : noyau CUDA, mesure séparée du temps du noyau")


def construire_masque(config: ConfigCalcul) -> np.ndarray:
    """Masque K : vrai dans la zone d'intérêt, faux dans les masques d'exclusion."""
    k = np.zeros((HAUTEUR, LARGEUR), dtype=bool)
    x, y, l, h = config.roi
    k[y:y + h, x:x + l] = True
    for (mx, my, ml, mh) in config.masques:
        k[my:my + mh, mx:mx + ml] = False
    return k


class CalculDetection:
    """Boucle du processus CALCUL."""

    def __init__(self, moteur: MoteurCalcul, config: ConfigCalcul) -> None:
        self.moteur = moteur
        self.etat = EtatDetection()
        self.n_k: int = 0                                    # nombre de pixels comptés (dans K)
        self.configurer(config)

    def configurer(self, config: ConfigCalcul) -> None:
        self.etat.masque_k = construire_masque(config)
        # N_K ne change qu'avec la configuration : on le compte ici, une fois, et non à chaque image.
        self.n_k = int(np.count_nonzero(self.etat.masque_k))
        self.etat.seuil_pixel = config.seuil_pixel
        self.etat.alpha = config.alpha

    def reinitialiser(self) -> None:
        self.etat.initialisee = False

    def traiter(self, image: Image) -> ResultatMesure:
        """Étapes 1 à 7 : mesure f = C / N_K et durée du calcul (en millisecondes)."""
        debut = time.perf_counter()
        nombre = self.moteur.compter_changements(image.pixels, self.etat)
        fraction = nombre / self.n_k if self.n_k > 0 else 0.0
        duree_ms = (time.perf_counter() - debut) * 1000.0
        return ResultatMesure(
            id_image=image.id_image,
            horodatage=image.horodatage,
            fraction_changee=fraction,
            duree_calcul_ms=duree_ms,
            duree_noyau_ms=getattr(self.moteur, "derniere_duree_noyau_ms", None),
        )


def choisir_moteur(demande: str) -> tuple[MoteurCalcul, Optional[str]]:
    """Renvoie (moteur, raison_repli). 'auto' et 'numba' essaient le GPU, sinon NumPy."""
    if demande == "numpy":
        return MoteurNumpy(), None
    # À réaliser : import de numba.cuda, cuda.is_available(), test sur une petite image
    return MoteurNumpy(), "moteur numba pas encore réalisé"


def chauffer(moteur: MoteurCalcul) -> None:
    """Fait tourner le moteur sur deux images factices, avec un état à part (section 2.4, étape 4).

    Pour numba, le premier appel déclenche la compilation du noyau : on la fait ici, avant Pret,
    pour qu'elle ne compte dans aucun cycle (ENF-P1). Pour NumPy, cela ne coûte que quelques
    millisecondes. L'état réel (référence, masque) n'est pas touché.
    """
    etat = EtatDetection(masque_k=np.ones((HAUTEUR, LARGEUR), dtype=bool))
    image = np.zeros((HAUTEUR, LARGEUR), dtype=np.uint8)
    moteur.compter_changements(image, etat)                  # 1re image : initialisation
    moteur.compter_changements(image, etat)                  # 2e image : chemin complet


def verifier_pixels(pixels: object) -> Optional[str]:
    """Renvoie None si l'image a le format attendu, sinon la description du problème (tableau 23)."""
    if not isinstance(pixels, np.ndarray):
        return f"image ignorée : un tableau NumPy était attendu, reçu {type(pixels).__name__}"
    if pixels.dtype != np.uint8 or pixels.shape != (HAUTEUR, LARGEUR):
        return (f"image ignorée : uint8 de forme ({HAUTEUR}, {LARGEUR}) attendu, "
                f"reçu {pixels.dtype} de forme {pixels.shape}")
    return None


def executer(taches, resultats, moteur: str, config: ConfigCalcul) -> None:
    """Point d'entrée du processus CALCUL (cible de multiprocessing.Process).

    Déroulement (section 2.4) : choix du moteur, chauffe, envoi de Pret, puis traitement des
    messages de la file des tâches, un à la fois, jusqu'au message Arret.

    Aucune exception ne sort de cette fonction : chaque problème est renvoyé à MAIN sous la
    forme d'une ErreurCalcul (tableau 23), car CALCUL ne journalise rien lui-même.
    """
    # 1. Démarrage. Si le démarrage échoue, MAIN reçoit une ErreurCalcul au lieu de Pret.
    try:
        moteur_retenu, raison_repli = choisir_moteur(moteur)
        chauffer(moteur_retenu)
        calcul = CalculDetection(moteur_retenu, config)
    except Exception as erreur:  # tout échec doit être signalé à MAIN
        resultats.put(ErreurCalcul(None, f"démarrage de CALCUL impossible : {erreur!r}"))
        return
    resultats.put(Pret(moteur=moteur_retenu.nom, raison_repli=raison_repli))

    # 2. Boucle : un message à la fois, jusqu'à Arret.
    while True:
        message = taches.get()
        if isinstance(message, Arret):
            return
        if isinstance(message, Image):
            _traiter_image(calcul, message, resultats)
        elif isinstance(message, ConfigCalcul):
            _appliquer_config(calcul, message, resultats)
        elif isinstance(message, Reinitialiser):
            calcul.reinitialiser()
        else:
            resultats.put(ErreurCalcul(None, f"message inconnu ignoré : {type(message).__name__}"))


def _appliquer_config(calcul: CalculDetection, config: ConfigCalcul, resultats) -> None:
    """Config : nouveau masque K et nouveaux paramètres, sans effacer la référence."""
    try:
        calcul.configurer(config)
    except Exception as erreur:
        resultats.put(ErreurCalcul(None, f"configuration refusée : {erreur!r}"))
        return
    if calcul.n_k == 0:
        resultats.put(ErreurCalcul(None, "configuration invalide : la zone d'intérêt ne compte aucun pixel"))


def _traiter_image(calcul: CalculDetection, image: Image, resultats) -> None:
    """Image : une mesure, ou une ErreurCalcul si l'image ou la configuration ne convient pas."""
    probleme = verifier_pixels(image.pixels)
    if probleme is not None:
        resultats.put(ErreurCalcul(image.id_image, probleme))
        return
    if calcul.n_k == 0:                                      # la fraction n'est pas calculée
        resultats.put(ErreurCalcul(image.id_image, "zone d'intérêt vide : aucune mesure"))
        return
    try:
        resultats.put(calcul.traiter(image))
    except Exception as erreur:
        if calcul.moteur.nom == MoteurNumpy.nom:
            resultats.put(ErreurCalcul(image.id_image, f"calcul impossible : {erreur!r}"))
            return
        # Moteur numba défaillant en cours de session : repli sur NumPy pour le reste de la
        # session. La référence était dans la mémoire du GPU : on repart de l'image suivante.
        calcul.moteur = MoteurNumpy()
        calcul.reinitialiser()
        resultats.put(ErreurCalcul(
            image.id_image, f"moteur numba défaillant ({erreur!r}) : repli sur NumPy, référence réinitialisée"))
