"""Composant CAMERA : acquisition d'une image JPEG par HTTP.

Responsable : Abdoul Razack Zongo. Référence : document « 3.0 Composantes » V2, section 2.3.
"""
from __future__ import annotations

import hashlib
import io
import time
from dataclasses import dataclass
from typing import Any, Optional

import numpy as np
import requests
from PIL import Image
from requests.auth import HTTPBasicAuth, HTTPDigestAuth

LARGEUR, HAUTEUR = 640, 480
TAILLE_MAX_OCTETS = 5 * 1024 * 1024                      # plafond de 5 Mo (section 2.3, respect du délai)
TAILLE_BLOC = 64 * 1024
SIGNATURE_JPEG = b"\xff\xd8"

MSG_INJOIGNABLE = "Caméra injoignable : vérifier l'URL et la connexion réseau."
MSG_DELAI = "La caméra n'a pas répondu à temps."
MSG_ACCES_REFUSE = "Accès refusé par la caméra : vérifier l'authentification de la caméra."
MSG_INTROUVABLE = "Adresse introuvable sur la caméra : vérifier l'URL."
MSG_FLUX_VIDEO = "Cette URL fournit un flux vidéo : indiquer l'adresse d'une image fixe."
MSG_PAGE_WEB = "Cette URL renvoie une page web : indiquer l'adresse directe de l'image."
MSG_PAS_JPEG = "Le contenu reçu n'est pas une image JPEG."
MSG_ILLISIBLE = "Image reçue illisible."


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
        # Session créée une seule fois, réutilisée à chaque cycle (connexion maintenue ouverte).
        self.session = requests.Session()
        self.session.headers["Accept"] = "image/jpeg"
        self.session.auth = self._construire_auth(parametres)

    @staticmethod
    def _construire_auth(p: ParametresCamera):
        if p.authentification == "basic":
            return HTTPBasicAuth(p.utilisateur or "", p.mot_de_passe or "")
        if p.authentification == "digest":
            return HTTPDigestAuth(p.utilisateur or "", p.mot_de_passe or "")
        return None

    def acquerir(self, url: str, delai_s: float) -> ImageAcquise:
        """GET en flux, validation (code, type, signature JPEG, décodage), 640 x 480, gris."""
        debut = time.monotonic()
        echeance = debut + delai_s
        donnees = self._telecharger(url, delai_s, echeance)
        horodatage = time.time()

        # 4. Décodage complet (une seule fois).
        try:
            image = Image.open(io.BytesIO(donnees))
            image.load()
        except Exception as exc:                          # tronquée, corrompue, format inconnu
            raise ImageIllisible(MSG_ILLISIBLE) from exc

        taille_origine = image.size
        image = image.convert("RGB")
        redimensionnee = taille_origine != (LARGEUR, HAUTEUR)
        if redimensionnee:
            image = image.resize((LARGEUR, HAUTEUR), Image.Resampling.BILINEAR)
        pixels_gris = np.ascontiguousarray(np.asarray(image.convert("L"), dtype=np.uint8))

        empreinte = hashlib.blake2b(donnees, digest_size=16).digest()
        image_repetee = empreinte == self.empreinte_precedente
        self.empreinte_precedente = empreinte

        return ImageAcquise(
            image_couleur=image,
            pixels_gris=pixels_gris,
            horodatage=horodatage,
            taille_origine=taille_origine,
            redimensionnee=redimensionnee,
            image_repetee=image_repetee,
            taille_octets=len(donnees),
            duree_ms=(time.monotonic() - debut) * 1000.0,
        )

    def _telecharger(self, url: str, delai_s: float, echeance: float) -> bytes:
        """Envoie le GET en flux et renvoie les octets reçus, après les contrôles 1 à 3."""
        try:
            reponse = self.session.get(url, stream=True, timeout=delai_s)
        except requests.exceptions.Timeout as exc:
            raise DelaiDepasse(MSG_DELAI) from exc
        except requests.exceptions.RequestException as exc:
            raise CameraInjoignable(MSG_INJOIGNABLE) from exc

        try:
            # 1. Code HTTP.
            code = reponse.status_code
            if code != 200:
                if code in (401, 403):
                    raise ErreurHTTP(MSG_ACCES_REFUSE)
                if code == 404:
                    raise ErreurHTTP(MSG_INTROUVABLE)
                raise ErreurHTTP(f"La caméra a répondu par une erreur (code {code}).")

            # 2. Type de contenu : rejet sans lire le corps.
            type_contenu = reponse.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if type_contenu.startswith("multipart/"):
                raise FormatInattendu(MSG_FLUX_VIDEO)
            if type_contenu in ("text/html", "application/xhtml+xml"):
                raise FormatInattendu(MSG_PAGE_WEB)

            # Lecture par blocs, avec contrôle de l'échéance et du plafond de taille.
            tampon = bytearray()
            try:
                for bloc in reponse.iter_content(chunk_size=TAILLE_BLOC):
                    if not bloc:
                        continue
                    tampon += bloc
                    # 3. Signature JPEG, dès les deux premiers octets.
                    if len(tampon) >= 2 and not tampon.startswith(SIGNATURE_JPEG):
                        raise FormatInattendu(MSG_PAS_JPEG)
                    if len(tampon) > TAILLE_MAX_OCTETS:
                        raise FormatInattendu(MSG_PAS_JPEG)
                    if time.monotonic() > echeance:
                        raise DelaiDepasse(MSG_DELAI)
            except requests.exceptions.Timeout as exc:
                raise DelaiDepasse(MSG_DELAI) from exc
            except requests.exceptions.RequestException as exc:
                # Un dépassement du délai de lecture remonte ici sous forme de ConnectionError.
                if "timed out" in str(exc).lower() or time.monotonic() > echeance:
                    raise DelaiDepasse(MSG_DELAI) from exc
                raise CameraInjoignable(MSG_INJOIGNABLE) from exc

            if not tampon.startswith(SIGNATURE_JPEG):     # réponse vide ou d'un seul octet
                raise FormatInattendu(MSG_PAS_JPEG)
            return bytes(tampon)
        finally:
            reponse.close()
