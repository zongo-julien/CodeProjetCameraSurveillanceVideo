"""Composant CALCUL : mesure du changement, exécuté dans un processus séparé (CC4).

Ce module doit rester importable seul (démarrage « spawn » sous Windows) : il n'importe
ni Tkinter, ni requests, ni les autres composants. numba est importé seulement dans le
moteur numba, au moment de la sélection.

Deux moteurs : NumPy sur CPU (référence, repli) et numba sur GPU (CUDA).
Responsable : Abdoul Razack Zongo. Référence : document « 3.0 Composantes » V2, section 2.4.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from videosurveillance.messages import ConfigCalcul, Image, ResultatMesure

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


class MoteurNumpy(MoteurCalcul):
    """Moteur CPU en NumPy : version de référence et repli."""

    nom = "numpy"

    def compter_changements(self, pixels: np.ndarray, etat: EtatDetection) -> int:
        raise NotImplementedError("À réaliser (section 2.4, étapes 1 à 6)")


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
        self.configurer(config)

    def configurer(self, config: ConfigCalcul) -> None:
        self.etat.masque_k = construire_masque(config)
        self.etat.seuil_pixel = config.seuil_pixel
        self.etat.alpha = config.alpha

    def reinitialiser(self) -> None:
        self.etat.initialisee = False

    def traiter(self, image: Image) -> ResultatMesure:
        raise NotImplementedError("À réaliser : f = C / N_K, durée du calcul")


def choisir_moteur(demande: str) -> tuple[MoteurCalcul, Optional[str]]:
    """Renvoie (moteur, raison_repli). 'auto' et 'numba' essaient le GPU, sinon NumPy."""
    if demande == "numpy":
        return MoteurNumpy(), None
    # À réaliser : import de numba.cuda, cuda.is_available(), test sur une petite image
    return MoteurNumpy(), "moteur numba pas encore réalisé"


def executer(taches, resultats, moteur: str, config: ConfigCalcul) -> None:
    """Point d'entrée du processus CALCUL (cible de multiprocessing.Process)."""
    raise NotImplementedError("À réaliser : choix du moteur, chauffe, Pret, boucle jusqu'à Arret")
