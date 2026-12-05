"""Composant MAIN : coordination du système.

Contient l'interface IControle (utilisée par la GUI), le Coordinateur qui la réalise,
le Decideur et le SuperviseurCalcul. MAIN ne doit jamais importer la GUI ni Tkinter.

Responsable : Abdoul Razack Zongo. Référence : document « 3.0 Composantes » V2, section 2.2.
"""
from __future__ import annotations

import copy
import logging
import multiprocessing
import queue
import re
import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

from videosurveillance.api import ParametresAlerte, ServiceAlerte, ServiceAlerteFactice, ServiceAlerteTwilio
from videosurveillance.calcul import executer
from videosurveillance.camera import Camera, ErreurAcquisition, ParametresCamera
from videosurveillance.configuration import (
    CHAMPS_SECRETS, ConfigurationInvalide, GestionnaireConfig, VALEURS_DEFAUT,
)
from videosurveillance.journal import DOSSIER as DOSSIER_JOURNAL
from videosurveillance.journal import configurer as configurer_journal
from videosurveillance.journal import inscrire
from videosurveillance.messages import (
    AlerteEchouee, AlerteEnvoyee, Arret, ConfigAffichable, ConfigCalcul, DemandeAlerte, DetectionSansEnvoi,
    Erreur, ErreurCalcul, ErreurChamp, Etat, EtatSurveillance, Image, ImageRecue, Mesure, MoteurRetenu, Pret,
    RapportEnvoi, Reinitialiser, ResultatMesure,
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


class DelaiPretDepasse(ErreurDemarrageCalcul):
    """Pret n'est pas arrivé dans le délai, alors que le processus CALCUL tourne encore.

    Cas distinct des autres échecs : l'appelant peut attendre par tranches courtes, pour
    rester réactif à une demande d'arrêt pendant le démarrage.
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

        Lève ErreurDemarrageCalcul si CALCUL signale une erreur ou se termine avant Pret, et
        DelaiPretDepasse (sous-classe) s'il ne répond pas dans le délai. La vie du processus
        est vérifiée à chaque pas d'attente, pour ne pas attendre tout le délai quand il est
        déjà terminé.
        """
        resultats = self._file_resultats()
        echeance = time.monotonic() + delai_s
        while True:
            restant = echeance - time.monotonic()
            if restant <= 0:
                raise DelaiPretDepasse(f"CALCUL n'a pas envoyé Pret dans le délai de {delai_s} s")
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




# ----------------------------------------------------------------------------------------
# Coordinateur (A4) : façade IControle et trois threads de travail
# ----------------------------------------------------------------------------------------

TYPE_EVENEMENT_ALERTE = "mouvement détecté"
SOURCE_CAMERA = "camera"
SOURCE_CALCUL = "calcul"
SOURCE_ALERTE = "alerte"
SOURCE_CONFIGURATION = "configuration"

_CAUSES_ECHEC = {
    "temporaire": "Service d'alerte indisponible après les réessais.",
    "definitive": "Envoi refusé par le service d'alerte.",
    "configuration": "Canal d'alerte mal configuré : vérifier les réglages des alertes.",
}
_NOMS_CANAUX = {"sms": "SMS", "courriel": "Courriel"}


def parametres_camera(config: dict[str, Any], secrets: dict[str, Any]) -> ParametresCamera:
    """Paramètres de CAMERA : l'identifiant et le mot de passe ne servent que si l'authentification
    n'est pas « aucune »."""
    authentification = str(config.get("camera_authentification") or "aucune")
    if authentification == "aucune":
        return ParametresCamera()
    return ParametresCamera(authentification, secrets.get("camera_utilisateur"), secrets.get("camera_mot_de_passe"))


def config_calcul(config: dict[str, Any]) -> ConfigCalcul:
    """Paramètres transmis à CALCUL : zone d'intérêt, masques, seuil par pixel, alpha (aucun secret)."""
    return ConfigCalcul(roi=tuple(int(v) for v in config["roi"]),
                        masques=[tuple(int(v) for v in m) for m in config.get("masques") or []],
                        seuil_pixel=int(config["seuil_pixel"]), alpha=float(config["alpha"]))


def service_par_defaut(config: dict[str, Any], secrets: dict[str, Any]) -> ServiceAlerte:
    """Service d'alerte choisi par mode_alerte : factice par défaut, Twilio et SendGrid sinon."""
    if config.get("mode_alerte") == "twilio":
        return ServiceAlerteTwilio(ParametresAlerte.depuis(config, secrets))
    return ServiceAlerteFactice()


def resumer_rapport(rapport: RapportEnvoi) -> str:
    """Résumé d'une alerte envoyée, pour la GUI : canaux et destinataires masqués, aucun secret."""
    if rapport.mode == "factice":
        return "Simulation (mode factice) : aucun SMS ni courriel réel envoyé"
    parties = []
    for canal in dict.fromkeys(r.canal for r in rapport.resultats):
        du_canal = [r for r in rapport.resultats if r.canal == canal]
        reussis = [r.destinataire_masque for r in du_canal if r.succes]
        morceaux = [", ".join(reussis)] if reussis else []
        echecs = len(du_canal) - len(reussis)
        if echecs:
            morceaux.append(f"{echecs} échec" + ("s" if echecs > 1 else ""))
        parties.append(f"{_NOMS_CANAUX.get(canal, canal)} : " + ", ".join(morceaux))
    return " ; ".join(parties)


def cause_echec(rapport: RapportEnvoi) -> str:
    """Cause d'une alerte qui n'a atteint personne, reformulée pour l'opérateur."""
    causes = [r.message or _CAUSES_ECHEC.get(r.categorie_erreur or "", "Envoi impossible.")
              for r in rapport.resultats if not r.succes]
    texte = " ; ".join(dict.fromkeys(causes)) or "Aucun canal d'alerte n'est actif."
    return ("Simulation (mode factice) : " + texte) if rapport.mode == "factice" else texte


def _derniere(file: queue.Queue) -> Any:
    """Vide une file sans attendre et renvoie le dernier élément (None si elle était vide)."""
    dernier = None
    while True:
        try:
            dernier = file.get_nowait()
        except queue.Empty:
            return dernier


@dataclass
class _InfoAcquisition:
    """Ce que le thread d'acquisition transmet au thread de réception pour chaque image."""
    id_image: int
    debut: float                     # time.monotonic() au début du cycle
    acquisition_ms: float
    repetee: bool
    taux_repetees: float             # sur les FENETRE_REPETEES dernières images


@dataclass
class _NouvelleConfig:
    """Configuration enregistrée pendant la surveillance, appliquée au cycle suivant."""
    config: dict[str, Any]
    secrets: dict[str, Any] = field(repr=False)


@dataclass
class _Session:
    """Une session de surveillance, de Démarrer à Arrêter.

    Les threads ne partagent que des files et deux Event : arret (commande l'arrêt) et
    calcul_pret (CALCUL a envoyé Pret ; l'acquisition peut lui transmettre des images).
    Chaque autre donnée appartient à un seul thread.
    """
    config: dict[str, Any]
    secrets: dict[str, Any] = field(repr=False)
    arret: threading.Event = field(default_factory=threading.Event)
    calcul_pret: threading.Event = field(default_factory=threading.Event)
    infos: queue.Queue = field(default_factory=queue.Queue)            # acquisition vers réception
    maj_acquisition: queue.Queue = field(default_factory=queue.Queue)  # Coordinateur vers acquisition
    maj_reception: queue.Queue = field(default_factory=queue.Queue)    # Coordinateur vers réception
    thread_reception: Optional[threading.Thread] = None
    moteur: str = "-"                                                  # écrit par le thread de réception

    def active(self) -> bool:
        return self.thread_reception is not None and self.thread_reception.is_alive()


class Coordinateur(IControle):
    """Réalise IControle (façade utilisée par la GUI) et orchestre CAMERA, CALCUL et API (section 2.2).

    Trois threads de travail :
    - réception : lance CALCUL, attend Pret, lance l'acquisition, puis lit les résultats, applique
      le Décideur, publie les événements et relance CALCUL en cas de panne ; c'est lui qui termine
      la session ;
    - acquisition : une image par intervalle, publiée pour la GUI et transmise à CALCUL ;
    - envoi : appelle le service d'alerte. Il vit tant que l'application est ouverte, pour qu'une
      alerte en attente soit envoyée même après Arrêter ; seule la fermeture l'abandonne.

    Les méthodes appelées par la GUI rendent la main aussitôt, sauf fermer(), bornée dans le temps.
    """

    DELAI_PRET_S = 60.0              # lancement de l'interpréteur, import, chauffe (compilation numba)
    DELAI_ARRET_CALCUL_S = 5.0
    PAS_ATTENTE_S = 0.5              # attente sur une file entre deux vérifications (arrêt, vie de CALCUL)
    MAX_RELANCES_CALCUL = 3          # par session ; à la panne suivante, la surveillance s'arrête
    FENETRE_REPETEES = 60            # images prises en compte pour le taux d'images répétées
    DELAI_FIN_ENVOI_S = 5.0
    DELAI_FIN_SURVEILLANCE_S = DELAI_ARRET_CALCUL_S + 2 * SuperviseurCalcul.DELAI_ARRET_FORCE_S + 3.0

    def __init__(self, gestionnaire: Optional[GestionnaireConfig] = None,
                 superviseur: Optional[SuperviseurCalcul] = None,
                 fabrique_camera: Callable[[ParametresCamera], Any] = Camera,
                 fabrique_service: Callable[[dict[str, Any], dict[str, Any]], ServiceAlerte] = service_par_defaut,
                 dossier_journal: Optional[Path] = DOSSIER_JOURNAL) -> None:
        """Les paramètres servent aux tests (fichiers temporaires, fausse caméra) ; l'application
        utilise les valeurs par défaut. dossier_journal=None laisse le journal non configuré."""
        if dossier_journal is not None:
            configurer_journal(dossier_journal)
        self.evenements: queue.Queue = queue.Queue()
        self.arret = threading.Event()               # Event d'arrêt de la session courante
        self._gestionnaire = gestionnaire if gestionnaire is not None else GestionnaireConfig()
        self._superviseur = superviseur if superviseur is not None else SuperviseurCalcul()
        self._fabrique_camera = fabrique_camera
        self._fabrique_service = fabrique_service
        self._verrou = threading.Lock()              # commandes de la GUI
        self._session: Optional[_Session] = None
        self._file_envoi: queue.Queue = queue.Queue()
        self._fin_envoi = threading.Event()
        self._thread_envoi: Optional[threading.Thread] = None
        self._id_alerte = 0                          # écrit par un seul thread de réception à la fois

    # ------------------------------------------------------------------ IControle

    def lire_config(self) -> ConfigAffichable:
        try:
            return self._gestionnaire.vue_affichable()
        except (OSError, ValueError) as exc:
            self._inscrire(logging.ERROR, "MAIN", "erreur", f"type=ConfigurationIllisible, cause={type(exc).__name__}")
            self._publier(Erreur(time.time(), SOURCE_CONFIGURATION,
                                 "Fichier de configuration illisible : valeurs par défaut affichées. "
                                 "Enregistrer les réglages pour le réécrire."))
            return ConfigAffichable(parametres=copy.deepcopy(VALEURS_DEFAUT),
                                    destinataires={"sms": [], "courriel": []},
                                    secrets_definis={cle: False for cle in CHAMPS_SECRETS})

    def appliquer_config(self, valeurs: dict[str, Any]) -> list[ErreurChamp]:
        """Valide et enregistre ; pendant la surveillance, les threads appliquent les nouvelles
        valeurs au cycle suivant (sauf le moteur, qui attend le prochain démarrage)."""
        with self._verrou:
            try:
                modifies = self._gestionnaire.enregistrer(valeurs)
            except ConfigurationInvalide as exc:
                return list(exc.erreurs)
            except (OSError, ValueError) as exc:
                self._inscrire(logging.ERROR, "MAIN", "erreur",
                               f"type=EnregistrementImpossible, cause={type(exc).__name__}")
                return [ErreurChamp(SOURCE_CONFIGURATION,
                                    "Enregistrement impossible : vérifier que config.json et secrets.json "
                                    "sont lisibles et accessibles en écriture.")]
            session = self._session
            if modifies and session is not None and session.active():
                nouvelle = _NouvelleConfig(self._gestionnaire.charger(), self._gestionnaire.charger_secrets())
                session.maj_acquisition.put(nouvelle)
                session.maj_reception.put(nouvelle)
                self._file_envoi.put(nouvelle)
                if "moteur" in modifies:
                    self._inscrire(logging.INFO, "MAIN", "configuration",
                                   "moteur modifie : pris en compte au prochain demarrage")
            return []

    def demarrer(self) -> None:
        """Vérifie la configuration, publie « Démarrage en cours » et lance le thread de réception,
        qui lance CALCUL ; rend la main aussitôt."""
        with self._verrou:
            if self._session is not None and self._session.active():
                self._inscrire(logging.INFO, "MAIN", "demarrage", "ignore=surveillance deja active ou en cours d'arret")
                return
            preparation = self._preparer_configuration()
            if preparation is None:
                return
            session = _Session(*preparation)
            self._session = session
            self.arret = session.arret
            self._demarrer_envoi()
            self._file_envoi.put(_NouvelleConfig(session.config, session.secrets))
            self._publier(EtatSurveillance(time.time(), Etat.DEMARRAGE))
            session.thread_reception = threading.Thread(target=self._boucle_reception, args=(session,),
                                                        name="reception", daemon=True)
            session.thread_reception.start()

    def arreter(self) -> None:
        """Demande l'arrêt ; le thread de réception arrête l'acquisition et CALCUL, puis publie
        « Arrêtée ». Rend la main aussitôt."""
        with self._verrou:
            session = self._session
            if session is not None and session.active():
                session.arret.set()

    def fermer(self) -> None:
        """Arrête la surveillance, CALCUL et le thread d'envoi dans un délai borné (section 2.6).

        Les alertes encore en attente sont abandonnées et inscrites au journal."""
        with self._verrou:
            session = self._session
            if session is not None:
                session.arret.set()
                if session.thread_reception is not None:
                    session.thread_reception.join(self.DELAI_FIN_SURVEILLANCE_S)
            self._fin_envoi.set()
            if self._thread_envoi is not None:
                self._thread_envoi.join(self.DELAI_FIN_ENVOI_S)
            if self._superviseur.est_actif():                # filet de sécurité : jamais de CALCUL orphelin
                self._superviseur.arreter(1.0)
            self._inscrire(logging.INFO, "MAIN", "fermeture", "application fermee")

    # ------------------------------------------------------------------ démarrage

    def _preparer_configuration(self) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
        """Configuration de la session (tableau 13) : une valeur invalide est remplacée par sa valeur
        par défaut, pour cette session seulement, et l'opérateur est averti. Si la configuration reste
        invalide (URL vide, secret manquant...), le démarrage est refusé."""
        try:
            config = self._gestionnaire.charger()
            secrets = self._gestionnaire.charger_secrets()
            erreurs = self._gestionnaire.valider({cle: config[cle] for cle in VALEURS_DEFAUT})
        except (OSError, ValueError) as exc:
            return self._refuser("Fichier de configuration illisible : ouvrir les réglages et les enregistrer "
                                 "de nouveau.", f"type=ConfigurationIllisible, cause={type(exc).__name__}")
        remplaces: list[str] = []
        for erreur in erreurs:
            champ = re.split(r"[\[.]", erreur.champ, maxsplit=1)[0]
            if champ in VALEURS_DEFAUT and champ not in remplaces:
                config[champ] = copy.deepcopy(VALEURS_DEFAUT[champ])
                remplaces.append(champ)
        if remplaces:
            erreurs = self._gestionnaire.valider({cle: config[cle] for cle in VALEURS_DEFAUT})
        if erreurs:
            details = " ; ".join(f"{e.champ} : {e.message}" for e in erreurs[:3])
            if len(erreurs) > 3:
                details += " ; ..."
            champs = ",".join(sorted({e.champ for e in erreurs}))
            return self._refuser(f"Réglages à compléter avant de démarrer : {details}",
                                 f"type=ConfigurationInvalide, champs={champs}")
        for champ in remplaces:
            self._inscrire(logging.ERROR, "MAIN", "erreur",
                           f"type=ConfigurationInvalide, champ={champ}, remplacee_par_defaut=oui")
            self._publier(Erreur(time.time(), SOURCE_CONFIGURATION,
                                 f"Valeur invalide pour « {champ} » dans config.json : valeur par défaut "
                                 f"({VALEURS_DEFAUT[champ]}) utilisée pour cette session. "
                                 "La corriger dans les réglages."))
        return config, secrets

    def _refuser(self, message: str, details: str) -> None:
        self._inscrire(logging.ERROR, "MAIN", "erreur", details)
        self._publier(Erreur(time.time(), SOURCE_CONFIGURATION, message))
        self._publier(EtatSurveillance(time.time(), Etat.ARRETEE, message))
        return None

    # ------------------------------------------------------------------ thread de réception

    def _boucle_reception(self, s: _Session) -> None:
        config = s.config
        acquisition: Optional[threading.Thread] = None
        motif_arret = ""
        try:
            pret, motif_arret = self._lancer_calcul(s, config)
            if pret is None:
                return
            s.calcul_pret.set()
            self._annoncer_moteur(s, pret, config)
            self._publier(EtatSurveillance(time.time(), Etat.EN_SURVEILLANCE))
            acquisition = threading.Thread(target=self._boucle_acquisition, args=(s,), name="acquisition",
                                           daemon=True)
            acquisition.start()
            decideur = Decideur(float(config["seuil_fraction"]), float(config["seuil_global"]),
                                int(config["persistance_n"]), float(config["anti_rafale_s"]),
                                float(config["intervalle_s"]))
            infos: dict[int, _InfoAcquisition] = {}
            pannes = 0
            retirees_avant = 0                       # images retirées par les CALCUL précédents
            while not s.arret.is_set():
                config = self._maj_reception(s, config, decideur)
                message = self._superviseur.recevoir(self.PAS_ATTENTE_S)
                if message is None:
                    if not s.arret.is_set() and not self._superviseur.est_actif():
                        pannes += 1
                        retirees_avant += self._superviseur.images_retirees
                        relance, motif_arret = self._relancer_calcul(s, config, pannes)
                        if not relance:
                            break
                    continue
                try:
                    self._traiter_message(s, message, decideur, infos, retirees_avant)
                except Exception as exc:                 # une mesure mal traitée n'arrête pas la surveillance
                    self._erreur_interne(exc, "reception", SOURCE_CALCUL,
                                         f"Erreur interne pendant le traitement d'une mesure ({type(exc).__name__}) : "
                                         "voir le journal.")
        except Exception as exc:                         # filet de sécurité : la session se termine proprement
            motif_arret = f"Erreur interne de MAIN ({type(exc).__name__}) : surveillance arrêtée. Voir le journal."
            self._erreur_interne(exc, "reception", SOURCE_CALCUL, motif_arret)
        finally:
            self._terminer_session(s, acquisition, motif_arret)

    def _lancer_calcul(self, s: _Session, config: dict[str, Any]) -> tuple[Optional[Pret], str]:
        """Lance CALCUL et attend Pret. Renvoie (Pret, "") ; (None, "") si l'arrêt a été demandé
        pendant l'attente ; (None, motif) en cas d'échec, déjà journalisé et publié."""
        try:
            self._superviseur.lancer(str(config["moteur"]), config_calcul(config))
            return self._attendre_pret(s), ""
        except Exception as exc:                         # ErreurDemarrageCalcul, erreur de lancement
            motif = f"Le calcul n'a pas pu démarrer : {exc}"
            self._inscrire(logging.ERROR, "CALCUL", "erreur", f"type={type(exc).__name__}, message={exc}")
            self._publier(Erreur(time.time(), SOURCE_CALCUL, motif))
            return None, motif

    def _attendre_pret(self, s: _Session) -> Optional[Pret]:
        """Attend Pret par tranches courtes, pour qu'Arrêter prenne effet pendant le démarrage."""
        echeance = time.monotonic() + self.DELAI_PRET_S
        while not s.arret.is_set():
            restant = echeance - time.monotonic()
            if restant <= 0:
                raise DelaiPretDepasse(f"CALCUL n'a pas envoyé Pret dans le délai de {self.DELAI_PRET_S:.0f} s")
            try:
                return self._superviseur.attendre_pret(min(self.PAS_ATTENTE_S, restant))
            except DelaiPretDepasse:
                continue
        return None

    def _annoncer_moteur(self, s: _Session, pret: Pret, config: dict[str, Any], relance: int = 0) -> None:
        s.moteur = pret.moteur
        self._publier(MoteurRetenu(time.time(), pret.moteur, pret.raison_repli))
        self._inscrire(logging.INFO, "MAIN", "demarrage",
                       f"moteur={pret.moteur}, raison_repli={pret.raison_repli or '-'}, "
                       f"intervalle_s={config['intervalle_s']}, mode_alerte={config['mode_alerte']}"
                       + (f", relance={relance}" if relance else ""))
        if pret.raison_repli:
            self._inscrire(logging.WARNING, "CALCUL", "erreur", f"type=RepliMoteur, raison={pret.raison_repli}")

    def _relancer_calcul(self, s: _Session, config: dict[str, Any], pannes: int) -> tuple[bool, str]:
        """CALCUL s'est arrêté de façon anormale (tableau 13) : relance, au plus MAX_RELANCES_CALCUL
        fois par session. Renvoie (relancé, motif d'arrêt)."""
        s.calcul_pret.clear()                            # l'acquisition cesse d'envoyer des images
        self._superviseur.arreter(1.0)                   # libère le processus terminé
        self._inscrire(logging.ERROR, "CALCUL", "erreur",
                       f"type=ArretAnormal, code_sortie={self._superviseur.code_sortie}, pannes={pannes}")
        if pannes > self.MAX_RELANCES_CALCUL:
            motif = (f"Le calcul s'est arrêté de façon anormale {pannes} fois : surveillance arrêtée. "
                     "Voir le journal.")
            self._publier(Erreur(time.time(), SOURCE_CALCUL, motif))
            return False, motif
        self._publier(Erreur(time.time(), SOURCE_CALCUL, f"Le calcul s'est arrêté de façon anormale : relance en "
                                                         f"cours ({pannes} sur {self.MAX_RELANCES_CALCUL})."))
        pret, motif = self._lancer_calcul(s, config)
        if pret is None:
            return False, motif
        s.calcul_pret.set()
        self._annoncer_moteur(s, pret, config, relance=pannes)
        return True, ""

    def _maj_reception(self, s: _Session, config: dict[str, Any], decideur: Decideur) -> dict[str, Any]:
        """Nouveaux paramètres du Décideur, sans effacer son état (compteur, dernière alerte)."""
        nouvelle = _derniere(s.maj_reception)
        if nouvelle is None:
            return config
        c = nouvelle.config
        decideur.seuil_fraction = float(c["seuil_fraction"])
        decideur.seuil_global = float(c["seuil_global"])
        decideur.persistance_n = int(c["persistance_n"])
        decideur.anti_rafale_s = float(c["anti_rafale_s"])
        decideur.intervalle_s = float(c["intervalle_s"])
        return c

    def _traiter_message(self, s: _Session, message: Any, decideur: Decideur,
                         infos: dict[int, _InfoAcquisition], retirees_avant: int) -> None:
        if isinstance(message, ResultatMesure):
            self._traiter_mesure(s, message, decideur, infos, retirees_avant)
        elif isinstance(message, ErreurCalcul):
            self._inscrire(logging.WARNING, "CALCUL", "erreur",
                           f"type=ErreurCalcul, id_image={message.id_image}, description={message.description}")
            self._publier(Erreur(time.time(), SOURCE_CALCUL, message.description))
        elif isinstance(message, Pret):
            # CALCUL a changé de moteur en cours de session (panne de numba, repli sur NumPy) :
            # la GUI affiche le nouveau moteur sans attendre un redémarrage.
            s.moteur = message.moteur
            self._publier(MoteurRetenu(time.time(), message.moteur, message.raison_repli))
            self._inscrire(logging.WARNING, "CALCUL", "erreur",
                           f"type=RepliMoteur, moteur={message.moteur}, raison={message.raison_repli or '-'}")
        else:
            self._inscrire(logging.WARNING, "CALCUL", "erreur",
                           f"type=MessageInattendu, message={type(message).__name__}")

    def _traiter_mesure(self, s: _Session, mesure: ResultatMesure, decideur: Decideur,
                        infos: dict[int, _InfoAcquisition], retirees_avant: int) -> None:
        while True:                                      # informations d'acquisition reçues entre-temps
            try:
                info = s.infos.get_nowait()
            except queue.Empty:
                break
            infos[info.id_image] = info
        info = infos.pop(mesure.id_image, None)
        for id_image in [i for i in infos if i < mesure.id_image]:
            del infos[id_image]                          # images retirées de la file : jamais mesurées

        decision = decideur.traiter(mesure)
        duree_cycle_ms = (time.monotonic() - info.debut) * 1000.0 if info else mesure.duree_calcul_ms
        retirees = retirees_avant + self._superviseur.images_retirees
        self._inscrire(logging.INFO, "MAIN", "cycle",
                       f"id={mesure.id_image}, acquisition_ms={info.acquisition_ms if info else 0:.0f}, "
                       f"calcul_ms={mesure.duree_calcul_ms:.1f}, fraction={mesure.fraction_changee:.3f}, "
                       f"repetee={'oui' if info and info.repetee else 'non'}, images_retirees={retirees}"
                       + (f", noyau_ms={mesure.duree_noyau_ms:.2f}" if mesure.duree_noyau_ms is not None else ""))
        self._publier(Mesure(mesure.horodatage, mesure.fraction_changee, duree_cycle_ms, retirees,
                             info.taux_repetees if info else 0.0))
        if decision is Decision.AUCUNE:
            return
        self._inscrire(logging.INFO, "MAIN", "detection",
                       f"id={mesure.id_image}, fraction={mesure.fraction_changee:.3f}, decision={decision.value}")
        if decision is Decision.CHANGEMENT_GLOBAL:
            self._envoyer_calcul(s, Reinitialiser())     # la prochaine image devient la référence
        elif decision is Decision.DETECTION_SANS_ENVOI:
            self._publier(DetectionSansEnvoi(mesure.horodatage, mesure.fraction_changee))
        elif decision is Decision.ALERTE:
            self._id_alerte += 1
            self._file_envoi.put(DemandeAlerte(self._id_alerte, datetime.fromtimestamp(mesure.horodatage),
                                               TYPE_EVENEMENT_ALERTE, mesure.fraction_changee))

    def _terminer_session(self, s: _Session, acquisition: Optional[threading.Thread], motif: str) -> None:
        """Séquence d'arrêt (section 2.2) : acquisition, puis CALCUL dans un délai borné, puis « Arrêtée »."""
        s.arret.set()
        s.calcul_pret.clear()
        if acquisition is not None:
            acquisition.join(float(s.config.get("delai_http_s") or 1.0) + 2.0)
        try:
            self._superviseur.arreter(self.DELAI_ARRET_CALCUL_S)
        except Exception as exc:
            self._inscrire(logging.ERROR, "CALCUL", "erreur", f"type={type(exc).__name__}, etape=arret, cause={exc!r}")
        self._inscrire(logging.INFO, "MAIN", "arret",
                       f"moteur={s.moteur}, intervalle_s={s.config.get('intervalle_s')}, "
                       f"mode_alerte={s.config.get('mode_alerte')}, motif={'erreur' if motif else 'operateur'}, "
                       f"code_sortie_calcul={self._superviseur.code_sortie}")
        self._publier(EtatSurveillance(time.time(), Etat.ARRETEE, motif))

    # ------------------------------------------------------------------ thread d'acquisition

    def _boucle_acquisition(self, s: _Session) -> None:
        config, secrets = s.config, s.secrets
        camera: Any = None
        cle_camera: Optional[tuple[str, ParametresCamera]] = None
        echecs = 0
        id_image = 0
        repetees: deque[bool] = deque(maxlen=self.FENETRE_REPETEES)
        while not s.arret.is_set():
            debut = time.monotonic()
            try:
                config, secrets = self._maj_acquisition(s, config, secrets)
                url = str(config["url_camera"])
                cle = (url, parametres_camera(config, secrets))
                if cle != cle_camera:
                    if cle_camera is not None and url != cle_camera[0]:
                        self._envoyer_calcul(s, Reinitialiser())     # nouvelle scène (tableau 13)
                    camera = self._fabrique_camera(cle[1])
                    cle_camera = cle
                acquise = camera.acquerir(url, float(config["delai_http_s"]))
            except ErreurAcquisition as exc:
                echecs += 1
                self._signaler_camera(echecs, type(exc).__name__, exc.message_operateur)
            except Exception as exc:                     # la boucle ne s'interrompt jamais (ENF-F1)
                echecs += 1
                self._signaler_camera(echecs, type(exc).__name__,
                                      f"Erreur inattendue pendant l'acquisition ({type(exc).__name__}).")
            else:
                try:
                    if echecs:
                        self._inscrire(logging.INFO, "CAMERA", "retablie", f"echecs_precedents={echecs}")
                        self._publier(EtatSurveillance(time.time(), Etat.EN_SURVEILLANCE))
                        echecs = 0
                    id_image += 1
                    repetees.append(acquise.image_repetee)
                    self._publier(ImageRecue(acquise.horodatage, id_image, acquise.image_couleur))
                    s.infos.put(_InfoAcquisition(id_image, debut, acquise.duree_ms, acquise.image_repetee,
                                                 sum(repetees) / len(repetees)))
                    self._envoyer_calcul(s, Image(id_image, acquise.horodatage, acquise.pixels_gris))
                except Exception as exc:                 # la boucle ne s'interrompt jamais (ENF-F1)
                    self._erreur_interne(exc, "acquisition", SOURCE_CAMERA,
                                         f"Erreur interne après l'acquisition ({type(exc).__name__}) : "
                                         "voir le journal.")
            s.arret.wait(max(0.0, float(config["intervalle_s"]) - (time.monotonic() - debut)))

    def _maj_acquisition(self, s: _Session, config: dict[str, Any],
                         secrets: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """Nouvelle configuration : CALCUL reçoit ConfigCalcul si ses paramètres ont changé ; la caméra
        est recréée par la boucle si l'URL ou l'authentification a changé."""
        nouvelle = _derniere(s.maj_acquisition)
        if nouvelle is None:
            return config, secrets
        if config_calcul(nouvelle.config) != config_calcul(config):
            self._envoyer_calcul(s, config_calcul(nouvelle.config))
        return nouvelle.config, nouvelle.secrets

    def _signaler_camera(self, echecs: int, type_erreur: str, message: str) -> None:
        self._inscrire(logging.WARNING, "CAMERA", "erreur",
                       f"type={type_erreur}, echecs_consecutifs={echecs}, message={message}")
        self._publier(Erreur(time.time(), SOURCE_CAMERA, message))
        pluriel = "s" if echecs > 1 else ""
        self._publier(EtatSurveillance(time.time(), Etat.CAMERA_INDISPONIBLE,
                                       f"{echecs} échec{pluriel} consécutif{pluriel} : {message}"))

    def _envoyer_calcul(self, s: _Session, message: Any) -> None:
        """Dépose un message pour CALCUL, seulement s'il est prêt (pas pendant une relance)."""
        if not s.calcul_pret.is_set():
            return
        try:
            self._superviseur.envoyer(message)
        except (RuntimeError, TimeoutError) as exc:
            self._inscrire(logging.WARNING, "CALCUL", "erreur",
                           f"type=EnvoiImpossible, message={type(message).__name__}, cause={exc}")

    # ------------------------------------------------------------------ thread d'envoi

    def _demarrer_envoi(self) -> None:
        if self._thread_envoi is None or not self._thread_envoi.is_alive():
            self._fin_envoi.clear()
            self._thread_envoi = threading.Thread(target=self._boucle_envoi, name="envoi", daemon=True)
            self._thread_envoi.start()

    def _boucle_envoi(self) -> None:
        service: Optional[ServiceAlerte] = None
        while True:
            try:
                element = self._file_envoi.get(timeout=self.PAS_ATTENTE_S)
            except queue.Empty:
                if self._fin_envoi.is_set():
                    return
                continue
            if self._fin_envoi.is_set():                 # fermeture : les alertes en attente sont abandonnées
                abandonnees = [e for e in [element, *self._vider(self._file_envoi)] if isinstance(e, DemandeAlerte)]
                if abandonnees:
                    self._inscrire(logging.WARNING, "API", "erreur",
                                   f"type=AlertesAbandonnees, nombre={len(abandonnees)}, "
                                   f"alertes={','.join(str(d.id_alerte) for d in abandonnees)}")
                return
            if isinstance(element, _NouvelleConfig):
                try:
                    service = self._fabrique_service(element.config, element.secrets)
                except Exception as exc:
                    service = None
                    self._inscrire(logging.ERROR, "API", "erreur", f"type={type(exc).__name__}, etape=construction")
            elif isinstance(element, DemandeAlerte):
                self._envoyer_alerte(service, element)

    @staticmethod
    def _vider(file: queue.Queue) -> list[Any]:
        elements = []
        while True:
            try:
                elements.append(file.get_nowait())
            except queue.Empty:
                return elements

    def _envoyer_alerte(self, service: Optional[ServiceAlerte], demande: DemandeAlerte) -> None:
        if service is None:
            cause = "Service d'alerte indisponible : vérifier le mode d'alerte dans les réglages."
            self._inscrire(logging.ERROR, "API", "envoi", f"alerte={demande.id_alerte}, succes=non, cause={cause}")
            self._publier(AlerteEchouee(time.time(), demande.id_alerte, cause))
            return
        debut = time.monotonic()
        try:
            rapport = service.envoyer(demande)
        except Exception as exc:                         # le service ne doit pas lever ; filet de sécurité
            cause = f"Erreur inattendue du service d'alerte ({type(exc).__name__})."
            self._inscrire(logging.ERROR, "API", "envoi", f"alerte={demande.id_alerte}, succes=non, cause={cause}")
            self._publier(AlerteEchouee(time.time(), demande.id_alerte, cause))
            return
        reussis = sum(1 for r in rapport.resultats if r.succes)
        details = (f"alerte={demande.id_alerte}, mode={rapport.mode}, reussis={reussis}, "
                   f"echecs={len(rapport.resultats) - reussis}, duree_ms={(time.monotonic() - debut) * 1000:.0f}")
        if rapport.succes_global:
            self._inscrire(logging.INFO, "API", "envoi", details)
            self._publier(AlerteEnvoyee(time.time(), demande.id_alerte, resumer_rapport(rapport)))
        else:
            cause = cause_echec(rapport)
            self._inscrire(logging.ERROR, "API", "envoi", f"{details}, cause={cause}")
            self._publier(AlerteEchouee(time.time(), demande.id_alerte, cause))

    # ------------------------------------------------------------------ outils

    def _publier(self, evenement: Any) -> None:
        self.evenements.put(evenement)

    def _erreur_interne(self, exc: BaseException, etape: str, source: str, message: str) -> None:
        """Erreur de programmation rattrapée : journalisée (ERROR) et signalée à la GUI."""
        self._inscrire(logging.ERROR, "MAIN", "erreur", f"type={type(exc).__name__}, etape={etape}, cause={exc!r}")
        self._publier(Erreur(time.time(), source, message))

    @staticmethod
    def _inscrire(niveau: int, source: str, evenement: str, details: str) -> None:
        inscrire(_JOURNAL, niveau, source, evenement, details)
