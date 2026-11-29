"""GestionnaireConfig (partie de MAIN) : lecture, validation et enregistrement de la configuration.

config.json contient les paramètres ; secrets.json contient les identifiants et les destinataires.
Les deux fichiers sont exclus du dépôt ; seuls les modèles *.exemple.json sont versionnés.
Responsable : Abdoul Razack Zongo. Référence : document « 3.0 Composantes » V2, section 2.2.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from videosurveillance.messages import ConfigAffichable, ErreurChamp

RACINE = Path(__file__).resolve().parent.parent
FICHIER_CONFIG = RACINE / "config.json"
FICHIER_SECRETS = RACINE / "secrets.json"

# Valeurs par défaut provisoires : les seuils sont réglés en laboratoire (ingénierie détaillée).
VALEURS_DEFAUT: dict[str, Any] = {
    "url_camera": "",
    "camera_authentification": "aucune",
    "intervalle_s": 1.0,
    "delai_http_s": 0.8,
    "roi": [0, 0, 640, 480],
    "masques": [],
    "seuil_pixel": 25,
    "alpha": 0.05,
    "seuil_fraction": 0.02,
    "seuil_global": 0.6,
    "persistance_n": 3,
    "anti_rafale_s": 30.0,
    "moteur": "auto",
    "mode_alerte": "factice",
    "canaux": ["sms"],
}


def lire_json(chemin: Path) -> dict[str, Any]:
    if not chemin.exists():
        return {}
    with chemin.open(encoding="utf-8") as f:
        return json.load(f)


class GestionnaireConfig:
    def charger(self) -> dict[str, Any]:
        """Paramètres par défaut complétés par config.json."""
        return {**VALEURS_DEFAUT, **lire_json(FICHIER_CONFIG)}

    def valider(self, valeurs: dict[str, Any]) -> list[ErreurChamp]:
        raise NotImplementedError("À réaliser : types, plages, champs obligatoires (tableau des paramètres)")

    def enregistrer(self, valeurs: dict[str, Any]) -> None:
        raise NotImplementedError

    def vue_affichable(self) -> ConfigAffichable:
        raise NotImplementedError("À réaliser : jamais la valeur d'un secret, seulement défini ou non")
