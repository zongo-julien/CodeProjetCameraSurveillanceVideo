"""GestionnaireConfig (partie de MAIN) : lecture, validation et enregistrement de la configuration.

config.json contient les paramètres ; secrets.json contient les identifiants et les destinataires.
Les deux fichiers sont exclus du dépôt ; seuls les modèles *.exemple.json sont versionnés.
Responsable : Julien Zongo. Référence : document « 3.0 Composantes » V2.1, section 2.2
(tableau 11), tableau 29 et tableaux 33 à 35 pour les contraintes de chaque champ.
"""
from __future__ import annotations

import copy
import json
import logging
import math
import os
import re
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from videosurveillance.journal import inscrire
from videosurveillance.messages import ConfigAffichable, ErreurChamp

RACINE = Path(__file__).resolve().parent.parent
FICHIER_CONFIG = RACINE / "config.json"
FICHIER_SECRETS = RACINE / "secrets.json"

_JOURNAL = logging.getLogger("videosurveillance.configuration")

LARGEUR_IMAGE, HAUTEUR_IMAGE = 640, 480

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

# Champs de secrets.json. Leur valeur ne sort jamais de GestionnaireConfig vers la GUI :
# vue_affichable() indique seulement s'ils sont définis.
CHAMPS_SECRETS: tuple[str, ...] = (
    "camera_utilisateur",
    "camera_mot_de_passe",
    "twilio_identifiant_compte",
    "twilio_cle_sid",
    "twilio_cle_secret",
    "twilio_numero_expediteur",
    "sendgrid_cle_api",
    "courriel_expediteur",
)
# Destinataires : données personnelles, rangées dans secrets.json mais affichées dans la GUI.
CHAMPS_DESTINATAIRES: dict[str, str] = {"destinataires_sms": "sms", "destinataires_courriel": "courriel"}

AUTHENTIFICATIONS = ("aucune", "basic", "digest")
MOTEURS = ("auto", "numba", "numpy")
MODES_ALERTE = ("twilio", "factice")
CANAUX = ("sms", "courriel")
SECRETS_TWILIO_SMS = ("twilio_identifiant_compte", "twilio_cle_sid", "twilio_cle_secret", "twilio_numero_expediteur")
SECRETS_COURRIEL = ("sendgrid_cle_api", "courriel_expediteur")

# Format international : « + », puis 8 à 15 chiffres, sans 0 en tête (E.164).
_NUMERO = re.compile(r"\+[1-9]\d{7,14}")
_COURRIEL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class ConfigurationInvalide(ValueError):
    """Levée par enregistrer() si les valeurs ne passent pas la validation."""

    def __init__(self, erreurs: list[ErreurChamp]) -> None:
        self.erreurs = erreurs
        super().__init__("; ".join(f"{e.champ} : {e.message}" for e in erreurs))


def lire_json(chemin: Path) -> dict[str, Any]:
    if not chemin.exists():
        return {}
    with chemin.open(encoding="utf-8") as f:
        return json.load(f)


def ecrire_json(chemin: Path, donnees: dict[str, Any]) -> None:
    """Écrit d'abord un fichier temporaire, puis le renomme : une coupure en cours d'écriture
    laisse l'ancien fichier intact plutôt qu'un fichier tronqué."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    temporaire = chemin.with_name(chemin.name + ".tmp")
    with temporaire.open("w", encoding="utf-8") as f:
        json.dump(donnees, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(temporaire, chemin)


# ----------------------------------------------------------------------------------------
# Contrôles élémentaires
# ----------------------------------------------------------------------------------------


def _reel(valeur: Any) -> Optional[float]:
    """Le nombre s'il est fini (int ou float, mais pas bool) ; sinon None."""
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return None
    return float(valeur) if math.isfinite(valeur) else None


def _entier(valeur: Any) -> Optional[int]:
    if isinstance(valeur, bool) or not isinstance(valeur, int):
        return None
    return valeur


def _absent(valeur: Any) -> bool:
    return valeur is None or (isinstance(valeur, str) and not valeur.strip())


def _secret_absent(valeur: Any) -> bool:
    """Vide, ou encore un espace réservé <...> de secrets.exemple.json (copié par setup.bat).

    Même règle que api.etat_champ : une valeur entre chevrons n'est jamais un vrai secret.
    """
    if _absent(valeur):
        return True
    if not isinstance(valeur, str):
        return False
    v = valeur.strip()
    return v.startswith("<") or v.endswith(">")


def _rectangle(valeur: Any) -> Optional[tuple[int, int, int, int]]:
    """(x, y, largeur, hauteur) si ce sont quatre entiers ; sinon None."""
    if not isinstance(valeur, (list, tuple)) or len(valeur) != 4:
        return None
    nombres = [_entier(v) for v in valeur]
    if any(n is None for n in nombres):
        return None
    x, y, l, h = nombres
    return x, y, l, h


def _dans_l_image(r: tuple[int, int, int, int]) -> bool:
    x, y, l, h = r
    return x >= 0 and y >= 0 and l > 0 and h > 0 and x + l <= LARGEUR_IMAGE and y + h <= HAUTEUR_IMAGE


def _url_valide(url: str) -> Optional[str]:
    """Message d'erreur, ou None si l'URL convient."""
    if not url.startswith(("http://", "https://")):
        return "L'adresse doit commencer par http:// ou https://."
    try:
        parties = urlsplit(url)
        hote = parties.hostname
        _ = parties.port                           # ValueError si le port n'est pas un nombre
    except ValueError:
        return "Cette adresse n'est pas valide."
    if not hote:
        return "Il manque le nom ou l'adresse de la caméra après http://."
    if parties.username is not None or parties.password is not None:
        return ("Pas d'identifiants dans l'adresse : saisissez-les dans les champs Utilisateur "
                "et Mot de passe.")
    if any(c.isspace() for c in url):
        return "L'adresse ne doit pas contenir d'espace."
    return None


# ----------------------------------------------------------------------------------------
# Gestionnaire
# ----------------------------------------------------------------------------------------


class GestionnaireConfig:
    """Seul composant qui lit et écrit config.json et secrets.json.

    Les chemins sont paramétrables pour les tests ; par défaut, les fichiers sont à la racine
    du projet.
    """

    def __init__(self, fichier_config: Path = FICHIER_CONFIG, fichier_secrets: Path = FICHIER_SECRETS) -> None:
        self.fichier_config = Path(fichier_config)
        self.fichier_secrets = Path(fichier_secrets)

    # --- lecture --------------------------------------------------------------------------

    def charger(self) -> dict[str, Any]:
        """Paramètres par défaut complétés par config.json (copie : les modifier ne touche pas
        VALEURS_DEFAUT)."""
        return {**copy.deepcopy(VALEURS_DEFAUT), **lire_json(self.fichier_config)}

    def charger_secrets(self) -> dict[str, Any]:
        """Contenu de secrets.json, destinataires compris (listes vides par défaut).

        Réservé à MAIN, pour construire les paramètres de CAMERA et d'API ; ne jamais
        transmettre ce dictionnaire à la GUI ni le journaliser.
        """
        secrets = lire_json(self.fichier_secrets)
        for cle in CHAMPS_DESTINATAIRES:
            secrets.setdefault(cle, [])
        return secrets

    def vue_affichable(self) -> ConfigAffichable:
        """Configuration pour la GUI : paramètres et destinataires, mais jamais la valeur d'un
        secret, seulement s'il est défini ou non."""
        config = self.charger()
        secrets = self.charger_secrets()
        # Seuls les paramètres connus sont renvoyés : une clé ajoutée à la main dans
        # config.json (un mot de passe, par exemple) ne peut pas atteindre la GUI.
        parametres = {cle: config[cle] for cle in VALEURS_DEFAUT}
        destinataires = {canal: [str(d) for d in secrets.get(cle) or []]
                         for cle, canal in CHAMPS_DESTINATAIRES.items()}
        secrets_definis = {cle: not _secret_absent(secrets.get(cle)) for cle in CHAMPS_SECRETS}
        return ConfigAffichable(parametres=parametres, destinataires=destinataires,
                                secrets_definis=secrets_definis)

    # --- validation -----------------------------------------------------------------------

    def valider(self, valeurs: dict[str, Any]) -> list[ErreurChamp]:
        """Erreurs par champ ; liste vide si la configuration est acceptable.

        `valeurs` peut être partiel : les champs absents gardent leur valeur enregistrée.
        Un secret absent ou vide garde aussi sa valeur enregistrée (« laisser vide pour
        conserver »). Les noms de champ des erreurs sont ceux de la GUI ; un élément de liste
        est désigné par son indice, par exemple « masques[1] » ou « destinataires_sms[0] ».
        """
        secrets = self.charger_secrets()
        v = {**self.charger(), **{cle: secrets[cle] for cle in CHAMPS_DESTINATAIRES}, **valeurs}
        erreurs: list[ErreurChamp] = []
        en_erreur: set[str] = set()

        def err(champ: str, message: str) -> None:
            erreurs.append(ErreurChamp(champ, message))
            en_erreur.add(re.split(r"[\[.]", champ, maxsplit=1)[0])

        connus = set(VALEURS_DEFAUT) | set(CHAMPS_SECRETS) | set(CHAMPS_DESTINATAIRES)
        for cle in valeurs:
            if cle not in connus:
                err(str(cle), f"Paramètre inconnu « {cle} » : il ne peut pas être enregistré.")

        # Champs obligatoires (tout paramètre sauf les masques, qui sont facultatifs).
        for cle in VALEURS_DEFAUT:
            if cle != "masques" and _absent(v.get(cle)):
                err(cle, "Ce champ est obligatoire.")

        # Secrets : du texte s'ils sont fournis. Un secret est « défini » s'il est saisi
        # maintenant ou déjà enregistré.
        for cle in CHAMPS_SECRETS:
            if cle in valeurs and valeurs[cle] is not None and not isinstance(valeurs[cle], str):
                err(cle, "Il faut du texte.")

        def secret(cle: str) -> str:
            """Valeur saisie, sinon enregistrée ; "" si vide ou encore un espace réservé <...>."""
            for valeur in (valeurs.get(cle), secrets.get(cle)):
                if isinstance(valeur, str) and not _secret_absent(valeur):
                    return valeur.strip()
            return ""

        self._valider_camera(v, err, en_erreur, secret)
        self._valider_zone(v, err, en_erreur)
        self._valider_detection(v, err, en_erreur)
        self._valider_alertes(v, err, en_erreur, secret)
        return erreurs

    @staticmethod
    def _valider_camera(v, err, en_erreur, secret) -> None:
        url = v.get("url_camera")
        if "url_camera" not in en_erreur:
            if not isinstance(url, str):
                err("url_camera", "Il faut une adresse, par exemple http://192.168.0.10/image.jpg.")
            else:
                message = _url_valide(url.strip())
                if message:
                    err("url_camera", message)

        auth = v.get("camera_authentification")
        if "camera_authentification" not in en_erreur and auth not in AUTHENTIFICATIONS:
            err("camera_authentification", "Choisissez aucune, Basic ou Digest.")
        elif auth in ("basic", "digest"):
            for cle in ("camera_utilisateur", "camera_mot_de_passe"):
                if cle not in en_erreur and not secret(cle):
                    err(cle, "Obligatoire si l'authentification n'est pas « aucune ».")

        intervalle = _reel(v.get("intervalle_s"))
        if "intervalle_s" not in en_erreur:
            if intervalle is None:
                err("intervalle_s", "Il faut un nombre.")
            elif not 0.5 <= intervalle <= 1.0:
                err("intervalle_s", "L'intervalle doit être compris entre 0,5 et 1 s.")

        delai = _reel(v.get("delai_http_s"))
        if "delai_http_s" not in en_erreur:
            if delai is None:
                err("delai_http_s", "Il faut un nombre.")
            elif delai <= 0:
                err("delai_http_s", "Le délai de la requête doit être supérieur à 0 s.")
            elif "intervalle_s" not in en_erreur and delai >= intervalle:
                err("delai_http_s", "Le délai de la requête doit être inférieur à l'intervalle entre deux images.")

    @staticmethod
    def _valider_zone(v, err, en_erreur) -> None:
        if "roi" not in en_erreur:
            roi = _rectangle(v.get("roi"))
            if roi is None:
                err("roi", "Il faut quatre nombres entiers, en pixels.")
            elif not _dans_l_image(roi):
                err("roi", "La zone d'intérêt doit tenir dans l'image de 640 × 480 et ne pas être vide.")

        masques = v.get("masques")
        if masques is None:
            return
        if not isinstance(masques, (list, tuple)):
            err("masques", "Les masques doivent être une liste de rectangles.")
            return
        for i, masque in enumerate(masques):
            r = _rectangle(masque)
            if r is None:
                err(f"masques[{i}]", f"Masque n° {i + 1} : il faut quatre nombres entiers, en pixels.")
            elif not _dans_l_image(r):
                err(f"masques[{i}]",
                    f"Le masque n° {i + 1} doit tenir dans l'image de 640 × 480 et ne pas être vide.")

    @staticmethod
    def _valider_detection(v, err, en_erreur) -> None:
        seuil_pixel = _entier(v.get("seuil_pixel"))
        if "seuil_pixel" not in en_erreur:
            if seuil_pixel is None:
                err("seuil_pixel", "Il faut un nombre entier.")
            elif not 0 <= seuil_pixel <= 255:
                err("seuil_pixel", "Le seuil par pixel doit être un entier de 0 à 255.")

        alpha = _reel(v.get("alpha"))
        if "alpha" not in en_erreur:
            if alpha is None:
                err("alpha", "Il faut un nombre.")
            elif not 0 < alpha <= 1:
                err("alpha", "α doit être supérieur à 0 et au plus 1.")

        # Les seuils sont des fractions de 0 à 1 ; la GUI les affiche en pourcentage.
        seuil = _reel(v.get("seuil_fraction"))
        if "seuil_fraction" not in en_erreur:
            if seuil is None:
                err("seuil_fraction", "Il faut un nombre.")
            elif not 0 <= seuil <= 1:
                err("seuil_fraction", "Le seuil de détection doit être compris entre 0 et 100 %.")

        seuil_global = _reel(v.get("seuil_global"))
        if "seuil_global" not in en_erreur:
            if seuil_global is None:
                err("seuil_global", "Il faut un nombre.")
            elif not 0 <= seuil_global <= 1:
                err("seuil_global", "Le seuil de changement global doit être compris entre 0 et 100 %.")
            elif "seuil_fraction" not in en_erreur and seuil_global <= seuil:
                err("seuil_global", "Le seuil de changement global doit être supérieur au seuil de détection.")

        persistance = _entier(v.get("persistance_n"))
        if "persistance_n" not in en_erreur:
            if persistance is None:
                err("persistance_n", "Il faut un nombre entier.")
            elif persistance < 1:
                err("persistance_n", "La persistance doit être d'au moins 1 image.")

        anti_rafale = _reel(v.get("anti_rafale_s"))
        if "anti_rafale_s" not in en_erreur:
            if anti_rafale is None:
                err("anti_rafale_s", "Il faut un nombre.")
            elif anti_rafale <= 0:
                err("anti_rafale_s", "Le délai entre deux alertes doit être supérieur à 0 s.")

        if "moteur" not in en_erreur and v.get("moteur") not in MOTEURS:
            err("moteur", "Choisissez auto, numba ou numpy.")

    @staticmethod
    def _valider_alertes(v, err, en_erreur, secret) -> None:
        mode = v.get("mode_alerte")
        if "mode_alerte" not in en_erreur and mode not in MODES_ALERTE:
            err("mode_alerte", "Choisissez Twilio ou Factice.")

        canaux = v.get("canaux")
        if "canaux" not in en_erreur:
            if not isinstance(canaux, (list, tuple)):
                err("canaux", "Les canaux doivent être une liste : sms, courriel ou les deux.")
                canaux = []
            elif not canaux:
                err("canaux", "Cochez au moins un canal.")
            elif any(c not in CANAUX for c in canaux):
                err("canaux", "Canal inconnu : seuls sms et courriel existent.")
        if not isinstance(canaux, (list, tuple)):
            canaux = []

        # Format de chaque destinataire, dans tous les modes : une erreur de saisie se
        # corrige mieux tout de suite qu'au passage en mode Twilio.
        formats = {"destinataires_sms": (_NUMERO, "format international attendu, par exemple +15145550123."),
                   "destinataires_courriel": (_COURRIEL, "ce n'est pas une adresse de courriel.")}
        listes: dict[str, list] = {}
        for cle, (motif, message) in formats.items():
            liste = v.get(cle)
            if liste is None:
                liste = []
            if not isinstance(liste, (list, tuple)):
                err(cle, "Il faut une liste de destinataires.")
                liste = []
            for i, d in enumerate(liste):
                if not isinstance(d, str) or not motif.fullmatch(d.strip()):
                    err(f"{cle}[{i}]", f"« {d} » : {message}")
            listes[cle] = list(liste)

        if mode == "twilio":
            if "sms" in canaux:
                if not listes["destinataires_sms"] and "destinataires_sms" not in en_erreur:
                    err("destinataires_sms", "Ajoutez au moins un destinataire SMS.")
                for cle in SECRETS_TWILIO_SMS:
                    if cle not in en_erreur and not secret(cle):
                        err(cle, "Obligatoire si SMS est coché en mode Twilio.")
            if "courriel" in canaux:
                if not listes["destinataires_courriel"] and "destinataires_courriel" not in en_erreur:
                    err("destinataires_courriel", "Ajoutez au moins un destinataire courriel.")
                for cle in SECRETS_COURRIEL:
                    if cle not in en_erreur and not secret(cle):
                        err(cle, "Obligatoire si Courriel est coché en mode Twilio.")

        # Format des secrets qui ne sont pas des clés, s'ils sont définis.
        numero = secret("twilio_numero_expediteur")
        if numero and "twilio_numero_expediteur" not in en_erreur and not _NUMERO.fullmatch(numero):
            err("twilio_numero_expediteur", "Format international attendu, par exemple +15145550123.")
        expediteur = secret("courriel_expediteur")
        if expediteur and "courriel_expediteur" not in en_erreur and not _COURRIEL.fullmatch(expediteur):
            err("courriel_expediteur", "Ce n'est pas une adresse de courriel.")

    # --- enregistrement -------------------------------------------------------------------

    def enregistrer(self, valeurs: dict[str, Any]) -> list[str]:
        """Valide, puis écrit config.json et secrets.json. Renvoie les noms des champs modifiés.

        Lève ConfigurationInvalide si la validation échoue ; rien n'est alors écrit.
        Un secret absent ou vide garde sa valeur enregistrée. Le journal reçoit les noms des
        champs modifiés, jamais leur valeur.
        """
        erreurs = self.valider(valeurs)
        if erreurs:
            raise ConfigurationInvalide(erreurs)

        ancienne_config = lire_json(self.fichier_config)
        anciens_secrets = lire_json(self.fichier_secrets)
        config = self.charger()
        secrets = dict(anciens_secrets)
        for cle, valeur in valeurs.items():
            if cle in VALEURS_DEFAUT:
                config[cle] = valeur.strip() if isinstance(valeur, str) else valeur
            elif cle in CHAMPS_DESTINATAIRES:
                secrets[cle] = [d.strip() for d in valeur]
            elif cle in CHAMPS_SECRETS and isinstance(valeur, str) and valeur.strip():
                secrets[cle] = valeur.strip()
        for cle in CHAMPS_DESTINATAIRES:
            secrets.setdefault(cle, [])

        modifies = sorted(
            [cle for cle in VALEURS_DEFAUT if ancienne_config.get(cle, VALEURS_DEFAUT[cle]) != config[cle]]
            + [cle for cle in (*CHAMPS_SECRETS, *CHAMPS_DESTINATAIRES)
               if anciens_secrets.get(cle, [] if cle in CHAMPS_DESTINATAIRES else None) != secrets.get(cle)])

        ecrire_json(self.fichier_config, config)
        if secrets != anciens_secrets or not self.fichier_secrets.exists():
            ecrire_json(self.fichier_secrets, secrets)
        inscrire(_JOURNAL, logging.INFO, "MAIN", "configuration",
                 f"enregistree, champs_modifies={','.join(modifies) or 'aucun'}")
        return modifies
