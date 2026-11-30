"""Faux coordinateur : réalise IControle et publie des événements simulés.

Sert à développer et tester la GUI sans MAIN, CAMERA ni CALCUL.
Lancement depuis la racine du projet : python -m outils.faux_coordinateur

La validation ci-dessous est une version simplifiée, pour voir les erreurs par champ dans la
GUI ; les règles de référence seront dans GestionnaireConfig.valider (MAIN).
Aucun fichier n'est lu ni écrit : la configuration et les secrets restent en mémoire.
"""
from __future__ import annotations

import queue
import random
import re
import threading
import time
from typing import Any

from PIL import Image, ImageDraw

from videosurveillance.configuration import VALEURS_DEFAUT
from videosurveillance.gui import CHAMPS_SECRETS, FenetrePrincipale
from videosurveillance.main import IControle
from videosurveillance.messages import (AlerteEchouee, AlerteEnvoyee, ConfigAffichable, DetectionSansEnvoi,
                                        ErreurChamp, Erreur, Etat, EtatSurveillance, ImageRecue, Mesure,
                                        MoteurRetenu)

LARGEUR, HAUTEUR = 640, 480


def image_simulee(n: int) -> Image.Image:
    """Image 640 x 480 avec un rectangle qui se déplace, pour simuler un mouvement."""
    img = Image.new("RGB", (LARGEUR, HAUTEUR), (90, 110, 130))
    d = ImageDraw.Draw(img)
    x = 40 + (n * 25) % 520
    d.rectangle([x, 200, x + 60, 320], fill=(220, 200, 60))
    d.text((10, 10), time.strftime("%Y-%m-%d %H:%M:%S"), fill=(255, 255, 255))
    return img


def masquer_numero(numero: str) -> str:
    return numero[:2] + "••••••" + numero[-4:] if len(numero) > 6 else "••••"


def _rectangle_valide(r: Any) -> bool:
    try:
        x, y, l, h = (int(v) for v in r)
    except (TypeError, ValueError):
        return False
    return x >= 0 and y >= 0 and l > 0 and h > 0 and x + l <= LARGEUR and y + h <= HAUTEUR


def valider(v: dict[str, Any], secrets: dict[str, str]) -> list[ErreurChamp]:
    """Validation simplifiée (tableaux 33 à 35), pour la démonstration seulement."""
    e: list[ErreurChamp] = []

    def err(champ: str, message: str) -> None:
        e.append(ErreurChamp(champ, message))

    def defini(cle: str) -> bool:
        return bool(v.get(cle) or secrets.get(cle))

    if not str(v.get("url_camera", "")).startswith(("http://", "https://")):
        err("url_camera", "L'URL doit commencer par http:// ou https://")
    if v.get("camera_authentification") != "aucune":
        for cle in ("camera_utilisateur", "camera_mot_de_passe"):
            if not defini(cle):
                err(cle, "Obligatoire si l'authentification n'est pas « aucune ».")
    intervalle = v.get("intervalle_s", 1.0)
    if not 0.5 <= intervalle <= 1.0:
        err("intervalle_s", "L'intervalle doit être compris entre 0,5 et 1 s.")
    if not 0 <= v.get("seuil_fraction", 0) <= 1:
        err("seuil_fraction", "Le seuil doit être compris entre 0 et 100 %.")
    if not _rectangle_valide(v.get("roi")):
        err("roi", "La zone d'intérêt doit tenir dans l'image de 640 × 480 et ne pas être vide.")
    for i, m in enumerate(v.get("masques", [])):
        if not _rectangle_valide(m):
            err(f"masques[{i}]", f"Le masque n° {i + 1} doit tenir dans l'image de 640 × 480.")
    canaux = v.get("canaux", [])
    if not canaux:
        err("canaux", "Cochez au moins un canal.")
    if v.get("mode_alerte") == "twilio":
        if "sms" in canaux:
            if not v.get("destinataires_sms"):
                err("destinataires_sms", "Ajoutez au moins un destinataire SMS.")
            for cle in ("twilio_identifiant_compte", "twilio_cle_sid", "twilio_cle_secret",
                        "twilio_numero_expediteur"):
                if not defini(cle):
                    err(cle, "Obligatoire si SMS est coché en mode Twilio.")
        if "courriel" in canaux:
            if not v.get("destinataires_courriel"):
                err("destinataires_courriel", "Ajoutez au moins un destinataire courriel.")
            for cle in ("sendgrid_cle_api", "courriel_expediteur"):
                if not defini(cle):
                    err(cle, "Obligatoire si Courriel est coché en mode Twilio.")
    for numero in v.get("destinataires_sms", []):
        if not re.fullmatch(r"\+\d{8,15}", numero):
            err("destinataires_sms", f"« {numero} » : format international attendu, par exemple +15145550123.")
    for adresse in v.get("destinataires_courriel", []):
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", adresse):
            err("destinataires_courriel", f"« {adresse} » n'est pas une adresse de courriel.")
    if not 0 <= v.get("seuil_pixel", 25) <= 255:
        err("seuil_pixel", "Le seuil par pixel doit être un entier de 0 à 255.")
    if not v.get("seuil_fraction", 0) < v.get("seuil_global", 1) <= 1:
        err("seuil_global", "Le seuil global doit être supérieur au seuil de détection et au plus 100 %.")
    if v.get("persistance_n", 1) < 1:
        err("persistance_n", "La persistance doit être d'au moins 1 image.")
    if v.get("anti_rafale_s", 1) <= 0:
        err("anti_rafale_s", "Le délai anti-rafale doit être positif.")
    if not 0 < v.get("alpha", 0.05) <= 1:
        err("alpha", "α doit être supérieur à 0 et au plus 1.")
    if not 0 < v.get("delai_http_s", 0.8) < intervalle:
        err("delai_http_s", "Le délai de la requête doit être inférieur à l'intervalle d'acquisition.")
    return e


class FauxCoordinateur(IControle):
    def __init__(self) -> None:
        self.evenements: queue.Queue = queue.Queue()
        self._arret = threading.Event()
        self._thread: threading.Thread | None = None
        self._config: dict[str, Any] = {**VALEURS_DEFAUT, "url_camera": "http://exemple/image.jpg"}
        self._destinataires: dict[str, list[str]] = {"sms": [], "courriel": []}
        self._secrets: dict[str, str] = {}

    def lire_config(self) -> ConfigAffichable:
        return ConfigAffichable(parametres=dict(self._config), destinataires={k: list(v) for k, v in
                                                                              self._destinataires.items()},
                                secrets_definis={cle: cle in self._secrets for cle in CHAMPS_SECRETS})

    def appliquer_config(self, valeurs: dict[str, Any]) -> list[ErreurChamp]:
        erreurs = valider(valeurs, self._secrets)
        if not erreurs:
            for cle, valeur in valeurs.items():
                if cle in CHAMPS_SECRETS:
                    self._secrets[cle] = valeur          # jamais renvoyé à la GUI
                elif cle == "destinataires_sms":
                    self._destinataires["sms"] = list(valeur)
                elif cle == "destinataires_courriel":
                    self._destinataires["courriel"] = list(valeur)
                else:
                    self._config[cle] = valeur
        return erreurs

    def demarrer(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._arret.clear()
        self._thread = threading.Thread(target=self._boucle, daemon=True)
        self._thread.start()

    def arreter(self) -> None:
        self._arret.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        self.evenements.put(EtatSurveillance(time.time(), Etat.ARRETEE))

    def fermer(self) -> None:
        self._arret.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _resume_alerte(self) -> str:
        canaux = self._config.get("canaux", [])
        parties = []
        if "sms" in canaux:
            numeros = [masquer_numero(n) for n in self._destinataires["sms"]] or ["+1••••••1234"]
            parties.append("SMS : " + ", ".join(numeros))
        if "courriel" in canaux:
            parties.append("Courriel : a•••@domaine")
        mode = " (simulation)" if self._config.get("mode_alerte") == "factice" else ""
        return " ; ".join(parties) + mode

    def _boucle(self) -> None:
        pub = self.evenements.put
        pub(EtatSurveillance(time.time(), Etat.DEMARRAGE))
        if self._arret.wait(1.0):                         # simule la chauffe de CALCUL
            return
        moteur = self._config.get("moteur", "auto")
        if moteur == "numba":
            pub(MoteurRetenu(time.time(), "numpy", "aucun GPU CUDA détecté (simulation)"))
        else:
            pub(MoteurRetenu(time.time(), "numpy", None if moteur == "numpy" else "aucun GPU (simulation)"))
        pub(EtatSurveillance(time.time(), Etat.EN_SURVEILLANCE))
        n = echecs = alertes = 0
        while not self._arret.is_set():
            n += 1
            if 40 <= n % 60 < 43:                          # simule une caméra indisponible 3 cycles
                echecs += 1
                pub(Erreur(time.time(), "camera", "Délai de la requête dépassé"))
                pub(EtatSurveillance(time.time(), Etat.CAMERA_INDISPONIBLE,
                                     f"{echecs} échec(s) consécutif(s)"))
            else:
                if echecs:
                    echecs = 0
                    pub(EtatSurveillance(time.time(), Etat.EN_SURVEILLANCE))
                pub(ImageRecue(time.time(), n, image_simulee(n)))
                fraction = random.uniform(0.0, 0.08)
                pub(Mesure(time.time(), fraction, duree_cycle_ms=random.uniform(40, 120),
                           images_retirees=n // 50, taux_images_repetees=random.uniform(0.0, 0.05)))
                if n % 15 == 0:
                    alertes += 1
                    if alertes % 4 == 0:
                        pub(AlerteEchouee(time.time(), alertes, "Service d'alerte indisponible après 3 essais "
                                                                "(simulation)"))
                    else:
                        pub(AlerteEnvoyee(time.time(), alertes, self._resume_alerte()))
                elif n % 7 == 0:
                    pub(DetectionSansEnvoi(time.time(), fraction))
            self._arret.wait(float(self._config.get("intervalle_s", 1.0)))


if __name__ == "__main__":
    FenetrePrincipale(FauxCoordinateur()).lancer()
