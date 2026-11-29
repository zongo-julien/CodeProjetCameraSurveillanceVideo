"""Faux coordinateur : réalise IControle et publie des événements simulés.

Sert à développer et tester la GUI sans MAIN, CAMERA ni CALCUL.
Lancement depuis la racine du projet : python -m outils.faux_coordinateur
"""
from __future__ import annotations

import queue
import random
import threading
import time
from typing import Any

from PIL import Image, ImageDraw

from videosurveillance.gui import FenetrePrincipale
from videosurveillance.main import IControle
from videosurveillance.messages import (AlerteEnvoyee, ConfigAffichable, DetectionSansEnvoi, ErreurChamp,
                                        Etat, EtatSurveillance, ImageRecue, Mesure, MoteurRetenu)

INTERVALLE_S = 1.0


def image_simulee(n: int) -> Image.Image:
    """Image 640 x 480 avec un rectangle qui se déplace, pour simuler un mouvement."""
    img = Image.new("RGB", (640, 480), (90, 110, 130))
    d = ImageDraw.Draw(img)
    x = 40 + (n * 25) % 520
    d.rectangle([x, 200, x + 60, 320], fill=(220, 200, 60))
    d.text((10, 10), time.strftime("%Y-%m-%d %H:%M:%S"), fill=(255, 255, 255))
    return img


class FauxCoordinateur(IControle):
    def __init__(self) -> None:
        self.evenements: queue.Queue = queue.Queue()
        self._arret = threading.Event()
        self._thread: threading.Thread | None = None
        self._config: dict[str, Any] = {"url_camera": "http://exemple/image.jpg", "intervalle_s": INTERVALLE_S}

    def lire_config(self) -> ConfigAffichable:
        return ConfigAffichable(parametres=dict(self._config), destinataires={"sms": [], "courriel": []},
                                secrets_definis={"camera_mot_de_passe": False, "twilio_cle_secret": False})

    def appliquer_config(self, valeurs: dict[str, Any]) -> list[ErreurChamp]:
        erreurs = []
        url = str(valeurs.get("url_camera", ""))
        if not url.startswith(("http://", "https://")):
            erreurs.append(ErreurChamp("url_camera", "L'URL doit commencer par http:// ou https://"))
        if not erreurs:
            self._config.update(valeurs)
        return erreurs

    def demarrer(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._arret.clear()
        self._thread = threading.Thread(target=self._boucle, daemon=True)
        self._thread.start()

    def arreter(self) -> None:
        self._arret.set()
        self.evenements.put(EtatSurveillance(time.time(), Etat.ARRETEE))

    def fermer(self) -> None:
        self._arret.set()

    def _boucle(self) -> None:
        pub = self.evenements.put
        pub(EtatSurveillance(time.time(), Etat.DEMARRAGE))
        time.sleep(1.0)                                   # simule la chauffe de CALCUL
        pub(MoteurRetenu(time.time(), "numpy", "aucun GPU (simulation)"))
        pub(EtatSurveillance(time.time(), Etat.EN_SURVEILLANCE))
        n = 0
        while not self._arret.is_set():
            n += 1
            pub(ImageRecue(time.time(), n, image_simulee(n)))
            fraction = random.uniform(0.0, 0.08)
            pub(Mesure(time.time(), fraction, duree_cycle_ms=random.uniform(40, 120)))
            if n % 15 == 0:
                pub(AlerteEnvoyee(time.time(), n // 15, "SMS : +1••••••1234 (simulation)"))
            elif n % 7 == 0:
                pub(DetectionSansEnvoi(time.time(), fraction))
            self._arret.wait(INTERVALLE_S)


if __name__ == "__main__":
    FenetrePrincipale(FauxCoordinateur()).lancer()
