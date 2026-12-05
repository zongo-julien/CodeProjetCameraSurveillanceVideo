"""Mesure du gain du moteur numba (GPU) sur le moteur NumPy (CPU) : exigence ENF-P2, section 2.4.

À lancer sur un poste équipé d'une carte NVIDIA, depuis la racine du projet :
    .venv\\Scripts\\python -m outils.mesure_moteurs
    .venv\\Scripts\\python -m outils.mesure_moteurs --images 300 --url http://adresse/image.jpg

Les deux moteurs traitent exactement la même suite d'images de 640 x 480 :
- par défaut, des images synthétiques (fond bruité et carré clair qui se déplace) ;
- avec --url, quelques images téléchargées une seule fois depuis une caméra sans authentification,
  puis répétées dans le même ordre pour les deux moteurs.
La compilation du noyau et la chauffe ont lieu avant la mesure, comme dans l'application. Pour chaque
moteur, le programme affiche la durée par image, transferts compris (duree_calcul_ms) et, pour numba,
la durée du noyau seul sur la carte (duree_noyau_ms). Ces résultats vont dans le document
d'ingénierie détaillée. Responsable : Abdoul Razack Zongo.
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time
from typing import Optional

import numpy as np

from videosurveillance.calcul import (
    HAUTEUR, LARGEUR, CalculDetection, MoteurCalcul, MoteurNumpy, chauffer, choisir_moteur,
)
from videosurveillance.messages import ConfigCalcul, Image


def images_synthetiques(nombre: int) -> list[np.ndarray]:
    """Fond bruité et carré clair de 120 x 120 qui avance de 8 pixels par image."""
    generateur = np.random.default_rng(7)
    fond = generateur.integers(60, 140, (HAUTEUR, LARGEUR)).astype(np.int16)
    images = []
    for i in range(nombre):
        image = fond + generateur.integers(-3, 4, (HAUTEUR, LARGEUR))
        x = (i * 8) % (LARGEUR - 120)
        image[180:300, x:x + 120] = 235
        images.append(np.clip(image, 0, 255).astype(np.uint8))
    return images


def images_camera(url: str, distinctes: int, nombre: int) -> list[np.ndarray]:
    """Télécharge `distinctes` images (une par seconde), puis les répète jusqu'à `nombre`."""
    from videosurveillance.camera import Camera, ParametresCamera

    camera = Camera(ParametresCamera())
    recues = []
    for _ in range(distinctes):
        recues.append(camera.acquerir(url, 5.0).pixels_gris)
        time.sleep(1.0)
    return [recues[i % len(recues)] for i in range(nombre)]


def mesurer(moteur: MoteurCalcul, images: list[np.ndarray]) -> dict[str, list[float]]:
    """Traite la suite d'images avec CalculDetection, comme le processus CALCUL."""
    chauffer(moteur)                                     # compilation et chauffe, hors mesure
    calcul = CalculDetection(moteur, ConfigCalcul(roi=(0, 0, LARGEUR, HAUTEUR)))
    totales, noyau, fractions = [], [], []
    for i, pixels in enumerate(images):
        resultat = calcul.traiter(Image(i, float(i), pixels))
        totales.append(resultat.duree_calcul_ms)
        fractions.append(resultat.fraction_changee)
        if resultat.duree_noyau_ms is not None:
            noyau.append(resultat.duree_noyau_ms)
    return {"totales": totales[1:], "noyau": noyau[1:], "fractions": fractions}   # sans la 1re image


def p95(valeurs: list[float]) -> float:
    return sorted(valeurs)[min(len(valeurs) - 1, int(0.95 * len(valeurs)))]


def ligne(nom: str, valeurs: list[float]) -> str:
    if not valeurs:
        return f"  {nom:<28} -"
    return (f"  {nom:<28} médiane {statistics.median(valeurs):8.3f} ms   moyenne {statistics.mean(valeurs):8.3f} ms"
            f"   95e centile {p95(valeurs):8.3f} ms")


def principal(arguments: Optional[list[str]] = None) -> int:
    analyse = argparse.ArgumentParser(description="Mesure du gain du moteur numba (GPU) sur NumPy (CPU).")
    analyse.add_argument("--images", type=int, default=200, help="nombre d'images mesurées (200 par défaut)")
    analyse.add_argument("--url", help="adresse d'une image JPEG de caméra, sans authentification")
    analyse.add_argument("--distinctes", type=int, default=10, help="images téléchargées avec --url (10)")
    options = analyse.parse_args(arguments)

    print(f"Préparation de {options.images} images de {LARGEUR} x {HAUTEUR}...")
    images = (images_camera(options.url, options.distinctes, options.images) if options.url
              else images_synthetiques(options.images))

    print("Moteur NumPy (CPU)...")
    numpy = mesurer(MoteurNumpy(), images)
    moteur, raison = choisir_moteur("numba")
    if raison is not None:
        print(ligne("NumPy, durée par image", numpy["totales"]))
        print(f"Moteur numba non retenu : {raison}")
        return 1
    print("Moteur numba (GPU)...")
    numba = mesurer(moteur, images)

    ecart = max(abs(a - b) for a, b in zip(numpy["fractions"], numba["fractions"]))
    print()
    print("Résultats (sans la première image, qui initialise la référence) :")
    print(ligne("NumPy, durée par image", numpy["totales"]))
    print(ligne("numba, transferts compris", numba["totales"]))
    print(ligne("numba, noyau seul", numba["noyau"]))
    gain_total = statistics.median(numpy["totales"]) / statistics.median(numba["totales"])
    print(f"  Gain de numba sur NumPy, transferts compris : x {gain_total:.1f}")
    if numba["noyau"]:
        gain_noyau = statistics.median(numpy["totales"]) / statistics.median(numba["noyau"])
        print(f"  Gain de numba sur NumPy, noyau seul         : x {gain_noyau:.1f}")
    print(f"  Écart maximal des fractions mesurées        : {ecart:.6f} (parité des deux moteurs)")
    return 0


if __name__ == "__main__":
    sys.exit(principal())
