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
SOURCE_DEFAUT = "MAIN"
EVENEMENT_DEFAUT = "-"
MASQUE = "***"

# Identifiants dans une URL (http://utilisateur:motdepasse@hote) remplacés par des astérisques.
_URL_IDENTIFIANTS = re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@")
# En-têtes d'authentification : « Authorization: Basic xxx », « Bearer xxx ».
_EN_TETE = re.compile(r"(?i)\b(authorization|proxy-authorization)(\s*[:=]\s*)(?:(basic|bearer|digest)\s+)?"
                      r"[^\s,;'\"}]+")
_JETON = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
# Valeurs dont le nom désigne un secret : mot_de_passe=..., "cle_secret": "...", api_key: ...
_NOMS_SECRETS = (r"[\w-]*(?:mot_de_passe|password|passwd|secret|cle_api|api_key|apikey|cle_sid|token|jeton"
                 r"|identifiant_compte|auth_token)[\w-]*")
_CLE_VALEUR = re.compile(r"(?i)(['\"]?\b" + _NOMS_SECRETS + r"['\"]?\s*[:=]\s*)(['\"]?)([^'\",;\s}\]]+)\2")
# Formes reconnaissables de clés : SendGrid (SG.xxx.yyy), Twilio (AC... / SK... sur 32 hexadécimaux).
_CLES_CONNUES = re.compile(r"\bSG\.[\w-]{10,}\.[\w-]{10,}\b|\b(?:AC|SK)[0-9a-fA-F]{32}\b")


def masquer(texte: str) -> str:
    """Remplace par *** les identifiants, en-têtes d'authentification et valeurs de clés."""
    texte = _URL_IDENTIFIANTS.sub(r"\1***:***@", texte)
    texte = _EN_TETE.sub(lambda m: f"{m[1]}{m[2]}{m[3] + ' ' if m[3] else ''}{MASQUE}", texte)
    texte = _JETON.sub(lambda m: f"{m[1]} {MASQUE}", texte)
    texte = _CLE_VALEUR.sub(lambda m: f"{m[1]}{m[2]}{MASQUE}{m[2]}", texte)
    return _CLES_CONNUES.sub(MASQUE, texte)


class FiltreSecrets(logging.Filter):
    """Masque les secrets du message final, arguments %s compris, et complète source et événement.

    Le message est assemblé ici (msg % args) puis masqué : un secret passé en argument,
    par exemple journal.info("url=%s", url), ne peut donc pas échapper au filtre.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except (TypeError, ValueError):            # arguments qui ne correspondent pas au format
            message = f"{record.msg} {record.args}"
        record.msg = masquer(message)
        record.args = None
        completer(record)
        return True


def completer(record: logging.LogRecord) -> None:
    """Valeurs par défaut pour une entrée écrite sans extra={"source": ..., "evenement": ...}."""
    if not hasattr(record, "source"):
        record.source = SOURCE_DEFAUT
    if not hasattr(record, "evenement"):
        record.evenement = EVENEMENT_DEFAUT


class Formateur(logging.Formatter):
    """Formateur du journal : ne lève jamais d'erreur faute de source ou d'événement.

    Il masque aussi la ligne complète, trace d'exception comprise.
    """

    def __init__(self, fmt: str = FORMAT) -> None:
        super().__init__(fmt)

    def format(self, record: logging.LogRecord) -> str:
        completer(record)
        return masquer(super().format(record))


def configurer(dossier: Path = DOSSIER) -> logging.Logger:
    dossier.mkdir(exist_ok=True)
    journal = logging.getLogger("videosurveillance")
    journal.setLevel(logging.INFO)
    if not journal.handlers:
        gestionnaire = RotatingFileHandler(dossier / "videosurveillance.log", maxBytes=5_000_000,
                                           backupCount=5, encoding="utf-8")
        gestionnaire.setFormatter(Formateur())
        gestionnaire.addFilter(FiltreSecrets())
        journal.addHandler(gestionnaire)
    return journal


def inscrire(journal: logging.Logger, niveau: int, source: str, evenement: str, details: str) -> None:
    journal.log(niveau, details, extra={"source": source, "evenement": evenement})
