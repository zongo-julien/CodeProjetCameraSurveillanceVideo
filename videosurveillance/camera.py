"""Composant CAMERA : acquisition d'une image JPEG par HTTP.

Responsable : Abdoul Razack Zongo. Référence : document « 3.0 Composantes » V2, section 2.3.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

import numpy as np


@dataclass
class ParametresCamera:
    authentification: str = "aucune"                     # "aucune", "basic" ou "digest"
    utilisateur: Optional[str] = None
    mot_de_passe: Optional[str] = None                   # lu dans secrets.json, jamais journalisé

    def __repr__(self) -> str:                           # évite d'afficher le mot de passe
        return f"ParametresCamera(authentification={self.authentification!r}, utilisateur={self.utilisateur!r})"


@dataclass
class ImageAcquise:
    image_couleur: Any                                   # PIL.Image.Image, RGB, 640 x 480
    pixels_gris: np.ndarray                              # uint8, (480, 640)
    horodatage: float
    taille_origine: tuple[int, int]
    redimensionnee: bool
    image_repetee: bool
    taille_octets: int
    duree_ms: float


class ErreurAcquisition(Exception):
    """Erreur d'acquisition, avec un message destiné à l'opérateur."""

    def __init__(self, message_operateur: str) -> None:
        super().__init__(message_operateur)
        self.message_operateur = message_operateur


class CameraInjoignable(ErreurAcquisition): ...
class DelaiDepasse(ErreurAcquisition): ...
class ErreurHTTP(ErreurAcquisition): ...
class FormatInattendu(ErreurAcquisition): ...
class ImageIllisible(ErreurAcquisition): ...


class Camera:
    def __init__(self, parametres: ParametresCamera) -> None:
        self.parametres = parametres
        self.empreinte_precedente: Optional[bytes] = None

    def acquerir(self, url: str, delai_s: float) -> ImageAcquise:
        """GET en flux, validation (code, type, signature JPEG, décodage), 640 x 480, gris."""
        raise NotImplementedError("À réaliser (section 2.3)")
