"""Composant MAIN : coordination du système.

Contient l'interface IControle (utilisée par la GUI), le Coordinateur qui la réalise,
le Decideur et le SuperviseurCalcul. MAIN ne doit jamais importer la GUI ni Tkinter.

Responsable : Abdoul Razack Zongo. Référence : document « 3.0 Composantes » V2, section 2.2.
"""
from __future__ import annotations

import queue
import threading
from abc import ABC, abstractmethod
from enum import Enum
from typing import Any, Optional

from videosurveillance.messages import ConfigAffichable, ConfigCalcul, ErreurChamp, Pret, ResultatMesure


class Decision(Enum):
    AUCUNE = "AUCUNE"
    ALERTE = "ALERTE"
    DETECTION_SANS_ENVOI = "DETECTION_SANS_ENVOI"
    CHANGEMENT_GLOBAL = "CHANGEMENT_GLOBAL"


class IControle(ABC):
    """Interface par laquelle la GUI pilote MAIN.

    Toutes les méthodes rendent la main aussitôt ; leurs effets sont signalés par des
    événements déposés dans `evenements`, que la GUI lit toutes les 100 ms.
    """

    evenements: "queue.Queue"

    @abstractmethod
    def lire_config(self) -> ConfigAffichable:
        """Configuration affichable, sans jamais la valeur d'un secret."""

    @abstractmethod
    def appliquer_config(self, valeurs: dict[str, Any]) -> list[ErreurChamp]:
        """Valide et enregistre la configuration ; liste vide si elle est acceptée."""

    @abstractmethod
    def demarrer(self) -> None:
        """Lance CALCUL, attend Pret, puis démarre l'acquisition (sans bloquer l'appelant)."""

    @abstractmethod
    def arreter(self) -> None:
        """Interrompt l'acquisition et arrête le processus CALCUL."""

    @abstractmethod
    def fermer(self) -> None:
        """Arrêt complet avant la fermeture de l'application, dans un délai borné."""


class Decideur:
    """Machine à états REPOS, SUSPECT, ALERTE : seuils, persistance, anti-rafale, continuité."""

    def __init__(self, seuil_fraction: float, seuil_global: float, persistance_n: int,
                 anti_rafale_s: float, intervalle_s: float) -> None:
        self.seuil_fraction = seuil_fraction
        self.seuil_global = seuil_global
        self.persistance_n = persistance_n
        self.anti_rafale_s = anti_rafale_s
        self.intervalle_s = intervalle_s
        self.reinitialiser()

    def reinitialiser(self) -> None:
        self.etat = "REPOS"
        self.compteur = 0
        self.derniere_alerte: Optional[float] = None
        self.dernier_horodatage: Optional[float] = None

    def traiter(self, resultat: ResultatMesure) -> Decision:
        """Applique, dans l'ordre : changement global, continuité, seuil, persistance et anti-rafale."""
        raise NotImplementedError("À réaliser (section 2.2, logique de décision)")


class SuperviseurCalcul:
    """Cycle de vie du processus CALCUL et des deux files interprocessus."""

    def lancer(self, moteur: str, config: ConfigCalcul) -> None:
        raise NotImplementedError("À réaliser : multiprocessing.Process(daemon=True), deux files")

    def attendre_pret(self, delai_s: float) -> Pret:
        raise NotImplementedError

    def envoyer(self, message: Any) -> None:
        """Dépose dans la file des tâches (capacité 1) ; retire la plus ancienne si pleine."""
        raise NotImplementedError

    def recevoir(self, delai_s: float) -> Any:
        raise NotImplementedError

    def est_actif(self) -> bool:
        raise NotImplementedError

    def arreter(self, delai_s: float) -> None:
        raise NotImplementedError


class Coordinateur(IControle):
    """Réalise IControle ; ses trois boucles s'exécutent chacune dans un thread."""

    def __init__(self) -> None:
        self.evenements: queue.Queue = queue.Queue()
        self.arret = threading.Event()

    def lire_config(self) -> ConfigAffichable:
        raise NotImplementedError

    def appliquer_config(self, valeurs: dict[str, Any]) -> list[ErreurChamp]:
        raise NotImplementedError

    def demarrer(self) -> None:
        raise NotImplementedError

    def arreter(self) -> None:
        raise NotImplementedError

    def fermer(self) -> None:
        self.arret.set()

    def _boucle_acquisition(self) -> None:
        raise NotImplementedError

    def _boucle_reception(self) -> None:
        raise NotImplementedError

    def _boucle_envoi(self) -> None:
        raise NotImplementedError
