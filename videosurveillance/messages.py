"""Classes de données partagées entre les composants (module commun).

Ce module ne dépend que de la bibliothèque standard et de NumPy : il est importé à la fois
par le processus principal (GUI, MAIN, CAMERA, API) et par le processus CALCUL.
Toutes les classes doivent rester sérialisables par pickle, car les messages entre MAIN
et CALCUL passent par des files multiprocessing.Queue.

Référence : document « 3.0 Composantes », version 2.0, tableaux des messages et des événements.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Optional

import numpy as np

# ----------------------------------------------------------------------------------------
# Messages MAIN vers CALCUL (file des tâches)
# ----------------------------------------------------------------------------------------


@dataclass
class Image:
    """Image en niveaux de gris à analyser."""
    id_image: int
    horodatage: float            # secondes (time.time())
    pixels: np.ndarray           # uint8, forme (480, 640)


@dataclass
class ConfigCalcul:
    """Paramètres de CALCUL. Ne réinitialise pas la référence."""
    roi: tuple[int, int, int, int]                       # x, y, largeur, hauteur (pixels)
    masques: list[tuple[int, int, int, int]] = field(default_factory=list)
    seuil_pixel: int = 25                                # valeur provisoire, réglée en labo
    alpha: float = 0.05                                  # valeur provisoire, réglée en labo


@dataclass
class Reinitialiser:
    """La prochaine image devient la référence."""


@dataclass
class Arret:
    """CALCUL termine sa boucle et le processus s'arrête."""


# ----------------------------------------------------------------------------------------
# Messages CALCUL vers MAIN (file des résultats)
# ----------------------------------------------------------------------------------------


@dataclass
class Pret:
    """CALCUL est prêt ; indique le moteur retenu."""
    moteur: str                                          # "numpy" ou "numba"
    raison_repli: Optional[str] = None                   # si numba a été écarté


@dataclass
class ResultatMesure:
    """Mesure de changement pour une image."""
    id_image: int
    horodatage: float
    fraction_changee: float                              # 0.0 à 1.0
    duree_calcul_ms: float
    duree_noyau_ms: Optional[float] = None               # moteur numba seulement


@dataclass
class ErreurCalcul:
    id_image: Optional[int]
    description: str


# ----------------------------------------------------------------------------------------
# Alertes (MAIN vers API, API vers MAIN)
# ----------------------------------------------------------------------------------------


@dataclass
class DemandeAlerte:
    """Données de l'événement ; API rédige le texte de chaque canal. Aucun secret."""
    id_alerte: int
    horodatage: datetime
    type_evenement: str                                  # « mouvement détecté »
    fraction_changee: float


@dataclass
class ResultatCanal:
    """Résultat d'un envoi pour un destinataire et un canal."""
    canal: str                                           # "sms" ou "courriel"
    destinataire_masque: str
    succes: bool
    code_http: Optional[int] = None
    identifiant_message: Optional[str] = None
    nombre_essais: int = 1
    categorie_erreur: Optional[str] = None               # "temporaire", "definitive", "configuration"
    duree_ms: float = 0.0
    message: str = ""                                    # pour l'opérateur : quoi corriger (sans secret)


@dataclass
class RapportEnvoi:
    id_alerte: int
    resultats: list[ResultatCanal] = field(default_factory=list)
    mode: str = "factice"                                # "twilio" ou "factice"

    @property
    def succes_global(self) -> bool:
        """Vrai si au moins un destinataire a été atteint sur au moins un canal."""
        return any(r.succes for r in self.resultats)


# ----------------------------------------------------------------------------------------
# Échanges GUI et MAIN (IControle)
# ----------------------------------------------------------------------------------------


@dataclass
class ErreurChamp:
    """Erreur de validation d'un champ de configuration, affichée sous le champ."""
    champ: str
    message: str


@dataclass
class ConfigAffichable:
    """Configuration renvoyée par lire_config() : jamais la valeur d'un secret."""
    parametres: dict[str, Any]
    destinataires: dict[str, list[str]]
    secrets_definis: dict[str, bool]                     # nom du secret -> défini ou non


class Etat(Enum):
    ARRETEE = "Arrêtée"
    DEMARRAGE = "Démarrage en cours"
    EN_SURVEILLANCE = "En surveillance"
    CAMERA_INDISPONIBLE = "Caméra indisponible"


# ----------------------------------------------------------------------------------------
# Événements MAIN vers GUI (file d'événements, queue.Queue)
# ----------------------------------------------------------------------------------------


@dataclass
class Evenement:
    """Classe de base de tous les événements publiés pour la GUI."""
    horodatage: float


@dataclass
class ImageRecue(Evenement):
    id_image: int
    image: Any                                           # PIL.Image.Image, mode RGB, 640 x 480


@dataclass
class EtatSurveillance(Evenement):
    etat: Etat
    detail: str = ""


@dataclass
class MoteurRetenu(Evenement):
    """Moteur de calcul retenu au démarrage de CALCUL."""
    moteur: str
    raison_repli: Optional[str] = None


@dataclass
class Mesure(Evenement):
    fraction_changee: float
    duree_cycle_ms: float
    images_retirees: int = 0
    taux_images_repetees: float = 0.0


@dataclass
class AlerteEnvoyee(Evenement):
    id_alerte: int
    resume: str                                          # canaux et destinataires masqués


@dataclass
class AlerteEchouee(Evenement):
    id_alerte: int
    cause: str


@dataclass
class DetectionSansEnvoi(Evenement):
    fraction_changee: float


@dataclass
class Erreur(Evenement):
    source: str                                          # "camera", "calcul", "alerte", "configuration"
    message: str
