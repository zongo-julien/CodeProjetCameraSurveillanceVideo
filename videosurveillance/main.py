"""Composant MAIN : coordination du système.

Contient l'interface IControle (utilisée par la GUI), le Coordinateur qui la réalise,
le Decideur et le SuperviseurCalcul. MAIN ne doit jamais importer la GUI ni Tkinter.

Responsable : Abdoul Razack Zongo. Référence : document « 3.0 Composantes » V2, section 2.2.
"""
from __future__ import annotations

import logging
import multiprocessing
import queue
import threading
import time
from abc import ABC, abstractmethod
from enum import Enum
from typing import Any, Callable, Optional

from videosurveillance.calcul import executer
from videosurveillance.journal import inscrire
from videosurveillance.messages import (
    Arret, ConfigAffichable, ConfigCalcul, ErreurCalcul, ErreurChamp, Image, Pret, ResultatMesure,
)

_JOURNAL = logging.getLogger("videosurveillance.main")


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

    def _anti_rafale_ecoule(self, maintenant: float) -> bool:
        return self.derniere_alerte is None or maintenant - self.derniere_alerte >= self.anti_rafale_s

    def traiter(self, resultat: ResultatMesure) -> Decision:
        """Applique, dans l'ordre : changement global, continuité, seuil, persistance et anti-rafale.

        Les durées se mesurent sur l'horodatage des mesures (heure d'acquisition de l'image).
        Quand la décision est CHANGEMENT_GLOBAL, l'appelant envoie Reinitialiser à CALCUL.
        """
        maintenant = resultat.horodatage
        fraction = resultat.fraction_changee
        precedent, self.dernier_horodatage = self.dernier_horodatage, maintenant

        # ALERTE dure tant que le délai anti-rafale n'est pas écoulé (tableau 10).
        if self.etat == "ALERTE" and self._anti_rafale_ecoule(maintenant):
            self.etat = "REPOS"

        # 1. Changement global : aucune alerte, compteur remis à zéro.
        if fraction > self.seuil_global:
            self._remettre_compteur()
            return Decision.CHANGEMENT_GLOBAL

        # 2. Continuité : un écart de plus de deux intervalles remet le compteur à zéro.
        if precedent is not None and maintenant - precedent > 2 * self.intervalle_s:
            self._remettre_compteur()

        # 3. Seuil de détection.
        if fraction > self.seuil_fraction:
            self.compteur += 1
            if self.etat == "REPOS":
                self.etat = "SUSPECT"
        else:
            self._remettre_compteur()

        # 4. Persistance et anti-rafale.
        if self.compteur >= self.persistance_n:
            self.compteur = 0
            if self._anti_rafale_ecoule(maintenant):
                self.derniere_alerte = maintenant
                self.etat = "ALERTE"
                return Decision.ALERTE
            return Decision.DETECTION_SANS_ENVOI
        return Decision.AUCUNE

    def _remettre_compteur(self) -> None:
        self.compteur = 0
        if self.etat == "SUSPECT":
            self.etat = "REPOS"


class ErreurDemarrageCalcul(Exception):
    """CALCUL n'a pas envoyé Pret : erreur au démarrage, délai dépassé ou processus terminé.

    Le message décrit la cause. Le processus n'est pas arrêté : l'appelant journalise,
    publie l'erreur, puis appelle SuperviseurCalcul.arreter().
    """


class SuperviseurCalcul:
    """Cycle de vie du processus CALCUL et des deux files interprocessus (sections 2.2 et 2.4).

    Le processus est créé à chaque Démarrer avec le contexte « spawn », celui de Windows, et
    l'option daemon=True, qui l'empêche de survivre au processus principal.

    Plusieurs threads du Coordinateur l'utilisent en même temps (acquisition, réception,
    commandes de la GUI) : le dépôt dans la file des tâches, le lancement et l'arrêt sont donc
    protégés par un verrou. La lecture (recevoir) n'a qu'un seul thread lecteur et n'en a pas besoin.
    """

    PAS_ATTENTE_S = 0.2          # pas d'attente de Pret, entre deux vérifications du processus
    ATTENTE_TRANSIT_S = 0.05     # temps laissé à un message déposé pour devenir lisible dans le tube
    DELAI_COMMANDE_S = 5.0       # attente maximale d'une commande quand une autre commande attend déjà
    DELAI_ARRET_FORCE_S = 2.0    # attente après terminate(), puis après kill()

    def __init__(self, cible: Callable[..., None] = executer) -> None:
        """cible : point d'entrée du processus. Seuls les tests en passent un autre (faux CALCUL)."""
        self._contexte = multiprocessing.get_context("spawn")
        self._cible = cible
        self._verrou = threading.RLock()
        self._processus: Optional[multiprocessing.process.BaseProcess] = None
        self._taches: Optional[Any] = None           # multiprocessing.Queue de capacité 1
        self._resultats: Optional[Any] = None        # multiprocessing.Queue
        self._images_retirees = 0
        self._code_sortie: Optional[int] = None

    @property
    def images_retirees(self) -> int:
        """Images retirées de la file des tâches depuis le dernier lancement (indicateur d'ENF-P1)."""
        return self._images_retirees

    @property
    def code_sortie(self) -> Optional[int]:
        """Code de sortie du dernier processus arrêté : 0 après un arrêt normal sur Arret."""
        return self._code_sortie

    # ------------------------------------------------------------------ cycle de vie

    def lancer(self, moteur: str, config: ConfigCalcul) -> None:
        """Crée les deux files et démarre le processus CALCUL ; rend la main sans attendre Pret.

        Le moteur demandé (auto, numba ou numpy) et la configuration initiale sont des arguments
        de lancement : le moteur doit être choisi avant la première image (section 2.4).
        """
        with self._verrou:
            if self.est_actif():
                raise RuntimeError("CALCUL est déjà lancé : appeler arreter() avant de le relancer")
            self._liberer()                          # restes d'une session terminée sans arreter()
            self._taches = self._contexte.Queue(maxsize=1)
            self._resultats = self._contexte.Queue()
            self._images_retirees = 0                # chaque session repart d'une référence neuve
            self._code_sortie = None
            self._processus = self._contexte.Process(
                target=self._cible, args=(self._taches, self._resultats, moteur, config),
                name="CALCUL", daemon=True)
            self._processus.start()

    def attendre_pret(self, delai_s: float) -> Pret:
        """Attend le message Pret, qui indique le moteur retenu.

        Lève ErreurDemarrageCalcul si CALCUL signale une erreur, ne répond pas dans le délai
        ou se termine avant Pret. La vie du processus est vérifiée à chaque pas d'attente,
        pour ne pas attendre tout le délai quand il est déjà terminé.
        """
        resultats = self._file_resultats()
        echeance = time.monotonic() + delai_s
        while True:
            restant = echeance - time.monotonic()
            if restant <= 0:
                raise ErreurDemarrageCalcul(f"CALCUL n'a pas envoyé Pret dans le délai de {delai_s} s")
            try:
                message = resultats.get(timeout=min(self.PAS_ATTENTE_S, restant))
            except queue.Empty:
                if self.est_actif():
                    continue
                # Processus terminé : un dernier message (ErreurCalcul) peut encore être en route.
                try:
                    message = resultats.get(timeout=self.PAS_ATTENTE_S)
                except queue.Empty:
                    code = self._processus.exitcode if self._processus is not None else None
                    raise ErreurDemarrageCalcul(
                        f"le processus CALCUL s'est terminé avant Pret (code de sortie {code})") from None
            if isinstance(message, Pret):
                return message
            if isinstance(message, ErreurCalcul):
                raise ErreurDemarrageCalcul(message.description)
            raise ErreurDemarrageCalcul(f"message inattendu avant Pret : {type(message).__name__}")

    def est_actif(self) -> bool:
        """Vrai si le processus CALCUL est lancé et n'est pas terminé."""
        processus = self._processus
        return processus is not None and processus.is_alive()

    def arreter(self, delai_s: float) -> None:
        """Envoie Arret, attend la fin du processus pendant delai_s, puis force l'arrêt au besoin.

        Sans effet si CALCUL n'est pas lancé. L'arrêt forcé est inscrit au journal.
        """
        with self._verrou:
            processus = self._processus
            if processus is None:
                return
            echeance = time.monotonic() + delai_s
            if processus.is_alive():
                try:
                    self._deposer(Arret(), echeance)
                except TimeoutError:
                    pass                             # CALCUL ne lit plus sa file : arrêt forcé ci-dessous
                processus.join(max(0.0, echeance - time.monotonic()))
            if processus.is_alive():
                processus.terminate()
                processus.join(self.DELAI_ARRET_FORCE_S)
                if processus.is_alive():
                    processus.kill()
                    processus.join(self.DELAI_ARRET_FORCE_S)
                inscrire(_JOURNAL, logging.WARNING, "CALCUL", "erreur",
                         f"type=ArretForce, delai_s={delai_s}, code_sortie={processus.exitcode}")
            self._liberer()

    # ------------------------------------------------------------------ échanges

    def envoyer(self, message: Any) -> None:
        """Dépose un message dans la file des tâches (capacité 1).

        Si la file est pleine, une image peut être retirée, une commande jamais (Reinitialiser,
        ConfigCalcul, Arret) :
        - une image attend : elle est retirée et la nouvelle est déposée ;
        - une commande attend et le nouveau message est une image : la nouvelle image est retirée ;
        - une commande attend et le nouveau message est une commande : il attend que CALCUL prenne
          la première, au plus DELAI_COMMANDE_S, sinon TimeoutError.
        Chaque image retirée est comptée et inscrite au journal.
        """
        with self._verrou:
            self._deposer(message, time.monotonic() + self.DELAI_COMMANDE_S)

    def recevoir(self, delai_s: float) -> Any:
        """Prochain message de CALCUL (ResultatMesure, ErreurCalcul), ou None si le délai passe.

        Le délai permet au thread de réception de vérifier régulièrement que CALCUL est
        actif (tableau 13).
        """
        resultats = self._file_resultats()
        try:
            return resultats.get(timeout=delai_s)
        except queue.Empty:
            return None

    # ------------------------------------------------------------------ outils internes

    def _file_resultats(self) -> Any:
        resultats = self._resultats
        if resultats is None:
            raise RuntimeError("CALCUL n'est pas lancé")
        return resultats

    def _deposer(self, message: Any, echeance: float) -> None:
        """Dépôt selon la règle d'envoyer() ; à appeler sous le verrou (seul producteur de la file)."""
        taches = self._taches
        if taches is None:
            raise RuntimeError("CALCUL n'est pas lancé")
        while True:
            try:
                taches.put_nowait(message)
                return
            except queue.Full:
                pass
            # File pleine : on reprend le message en attente pour décider lequel garder. Le délai
            # couvre le transit dans le tube : put_nowait réserve la place avant que le message
            # soit lisible.
            try:
                en_attente = taches.get(timeout=self.ATTENTE_TRANSIT_S)
            except queue.Empty:
                # CALCUL l'a pris entre-temps : la place se libère, on réessaie.
                if time.monotonic() >= echeance:
                    raise TimeoutError("la file des tâches de CALCUL reste pleine") from None
                continue
            if isinstance(en_attente, Image):
                self._compter_image_retiree(en_attente)
                continue                             # place libre : dépôt au tour suivant
            # Une commande attendait : elle reprend sa place (la file est vide et nous sommes
            # le seul producteur, l'ordre est donc conservé).
            taches.put_nowait(en_attente)
            if isinstance(message, Image):
                self._compter_image_retiree(message)
                return
            try:
                taches.put(message, timeout=max(0.0, echeance - time.monotonic()))
            except queue.Full:
                raise TimeoutError(
                    f"CALCUL n'a pas pris la commande précédente : {type(message).__name__} non envoyé") from None
            return

    def _compter_image_retiree(self, image: Image) -> None:
        self._images_retirees += 1
        inscrire(_JOURNAL, logging.WARNING, "MAIN", "erreur",
                 f"type=ImageRetiree, id_image={image.id_image}, images_retirees={self._images_retirees}")

    def _liberer(self) -> None:
        """Libère le processus terminé et les files. La file des tâches est abandonnée sans
        attendre l'envoi de son contenu, pour qu'un CALCUL arrêté ne bloque pas la fin du programme."""
        if self._processus is not None:
            self._code_sortie = self._processus.exitcode
            if self._code_sortie is not None:        # terminé : ses ressources sont rendues
                self._processus.close()
            self._processus = None
        if self._taches is not None:
            self._taches.cancel_join_thread()
            self._taches.close()
            self._taches = None
        # La file des résultats n'est pas fermée : un thread de réception peut encore attendre
        # dessus ; il recevra None à la fin de son délai.
        self._resultats = None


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
