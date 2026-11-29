"""Journal (partie de MAIN) : fichier journaux/videosurveillance.log, rotation, masquage des secrets.

Format d'une ligne : date et heure | niveau | source | événement | détails clé=valeur.
Référence : document « 3.0 Composantes » V2, section 2.2, Journal.
"""
from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent.parent / "journaux"
FORMAT = "%(asctime)s | %(levelname)s | %(source)s | %(evenement)s | %(message)s"

# Identifiants dans une URL (http://utilisateur:motdepasse@hote) remplacés par des astérisques.
_URL_IDENTIFIANTS = re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@")


class FiltreSecrets(logging.Filter):
    """Masque les identifiants contenus dans une URL. À compléter (en-têtes, clés)."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _URL_IDENTIFIANTS.sub(r"\1***:***@", str(record.msg))
        return True


def configurer(dossier: Path = DOSSIER) -> logging.Logger:
    dossier.mkdir(exist_ok=True)
    journal = logging.getLogger("videosurveillance")
    journal.setLevel(logging.INFO)
    if not journal.handlers:
        gestionnaire = RotatingFileHandler(dossier / "videosurveillance.log", maxBytes=5_000_000,
                                           backupCount=5, encoding="utf-8")
        gestionnaire.setFormatter(logging.Formatter(FORMAT))
        gestionnaire.addFilter(FiltreSecrets())
        journal.addHandler(gestionnaire)
    return journal


def inscrire(journal: logging.Logger, niveau: int, source: str, evenement: str, details: str) -> None:
    journal.log(niveau, details, extra={"source": source, "evenement": evenement})
