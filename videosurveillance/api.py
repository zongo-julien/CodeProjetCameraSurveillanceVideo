"""Composant API : envoi des alertes (SMS par Twilio Messaging, courriel par SendGrid).

Responsable : Abdoul Razack Zongo. Référence : document « 3.0 Composantes » V2, section 2.5.

Sécurité (ENF-S2, ENF-S4) : le certificat du serveur est toujours vérifié. Ni l'adresse des
requêtes (elle contient l'identifiant du compte Twilio), ni les en-têtes d'authentification, ni
le corps brut des réponses ne sortent de ce module : le rapport et le journal ne contiennent que
des destinataires masqués et des messages reformulés.
"""
from __future__ import annotations

import email.utils
import logging
import time
import unicodedata
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import requests

from videosurveillance.messages import DemandeAlerte, RapportEnvoi, ResultatCanal

_JOURNAL = logging.getLogger("videosurveillance.api")

TEMPORAIRE = "temporaire"
DEFINITIVE = "definitive"
CONFIGURATION = "configuration"

URL_TWILIO = "https://api.twilio.com/2010-04-01/Accounts/{compte}/Messages.json"
URL_SENDGRID = "https://api.sendgrid.com/v3/mail/send"

# Champs de secrets.json exigés par chaque canal (tableau 29).
SECRETS_SMS = ("twilio_identifiant_compte", "twilio_cle_sid", "twilio_cle_secret", "twilio_numero_expediteur")
SECRETS_COURRIEL = ("sendgrid_cle_api", "courriel_expediteur")
_CHAMPS_IDENTIFIANTS = ("twilio_identifiant_compte", "twilio_cle_sid", "twilio_cle_secret", "sendgrid_cle_api")

POINT = "•"

# Compte d'essai Twilio : le corps libre est refusé (erreur 572006). Body doit être le nom d'un
# de ces modèles prédéfinis ; Twilio envoie alors son propre texte, sans la date ni la proportion.
# Source : https://www.twilio.com/docs/usage/trials/try-out-sms
MODELES_ESSAI_TWILIO = ("sms_2fa", "sms_appointment_reminders", "sms_order_confirmation", "sms_delivery_updates",
                        "sms_customer_support", "sms_marketing_promotions", "sms_event_notifications",
                        "sms_account_alerts", "sms_feedback_surveys", "sms_internal_alerts")

# Format attendu de chaque champ (préfixe), pour un diagnostic qui n'affiche jamais la valeur.
PREFIXES = {"twilio_identifiant_compte": ("AC",), "twilio_cle_sid": ("SK", "AC"), "sendgrid_cle_api": ("SG.",),
            "twilio_numero_expediteur": ("+",)}


def etat_champ(cle: str, valeur: Any) -> str:
    """« defini », « vide », « modele » (encore <...> de secrets.exemple.json) ou « format ».

    Une valeur entre chevrons n'est jamais envoyée : c'est un espace réservé, ou une vraie
    valeur laissée entre < et > par erreur.
    """
    if not isinstance(valeur, str) or not valeur.strip():
        return "vide"
    v = valeur.strip()
    if v.startswith("<") or v.endswith(">"):
        return "modele"
    if cle == "courriel_expediteur" and "@" not in v:
        return "format"
    if cle in PREFIXES and not v.startswith(PREFIXES[cle]):
        return "format"
    return "defini"


class ServiceAlerte(ABC):
    @abstractmethod
    def envoyer(self, demande: DemandeAlerte) -> RapportEnvoi:
        """Envoie l'alerte sur les canaux actifs ; ne lève jamais d'exception réseau."""


@dataclass
class ParametresAlerte:
    canaux: list[str] = field(default_factory=list)                 # "sms", "courriel"
    identifiants: dict[str, str] = field(default_factory=dict, repr=False)
    expediteurs: dict[str, str] = field(default_factory=dict)
    destinataires: dict[str, list[str]] = field(default_factory=dict, repr=False)
    modele_essai_sms: str = ""        # vide : texte libre (compte payant) ; sinon modèle d'essai Twilio

    @classmethod
    def depuis(cls, config: dict[str, Any], secrets: dict[str, Any]) -> "ParametresAlerte":
        """Paramètres construits à partir de config.json et secrets.json (noms du tableau 29)."""
        def texte(cle: str) -> str:
            valeur = secrets.get(cle)
            return valeur.strip() if isinstance(valeur, str) else ""

        def liste(cle: str) -> list[str]:
            return [str(d).strip() for d in (secrets.get(cle) or []) if str(d).strip()]

        return cls(canaux=list(config.get("canaux") or []),
                   identifiants={cle: texte(cle) for cle in _CHAMPS_IDENTIFIANTS},
                   expediteurs={"sms": texte("twilio_numero_expediteur"),
                                "courriel": texte("courriel_expediteur")},
                   destinataires={"sms": liste("destinataires_sms"),
                                  "courriel": liste("destinataires_courriel")},
                   modele_essai_sms="" if texte("twilio_modele_essai").startswith("<")
                   else texte("twilio_modele_essai"))


# ----------------------------------------------------------------------------------------
# Masquage des destinataires
# ----------------------------------------------------------------------------------------


def masquer_destinataire(destinataire: str) -> str:
    """+15145551234 devient +1••••••1234 ; alice@exemple.com devient a•••@exemple.com."""
    d = (destinataire or "").strip()
    if "@" in d:
        local, _, domaine = d.rpartition("@")
        return f"{local[:1]}{POINT * 3}@{domaine}"
    chiffres = "".join(c for c in d if c.isdigit())
    if len(chiffres) < 6:
        return POINT * 3
    prefixe = "+" if d.startswith("+") else ""
    return f"{prefixe}{chiffres[0]}{POINT * (len(chiffres) - 5)}{chiffres[-4:]}"


# ----------------------------------------------------------------------------------------
# Politique de réessai (tableau 30)
# ----------------------------------------------------------------------------------------


@dataclass
class Echec:
    """Échec d'un essai, déjà classé et reformulé pour l'opérateur."""
    categorie: str
    message: str
    code_http: Optional[int] = None
    retry_after_s: Optional[float] = None


class PolitiqueReessai:
    """Classement des erreurs, nombre d'essais et attentes entre les essais.

    Temporaire (connexion impossible, délai dépassé, 429, 5xx) : jusqu'à 2 nouveaux essais,
    après 2 s puis 5 s ; un Retry-After reçu avec un 429 est respecté, plafonné à 30 s.
    Définitive (400, 401, 403, 404, autres 4xx, certificat refusé) : aucun nouvel essai.
    """

    DELAI_REQUETE_S = 10.0
    ATTENTES_S = (2.0, 5.0)
    RETRY_AFTER_MAX_S = 30.0

    def __init__(self, delai_requete_s: float = DELAI_REQUETE_S, attentes_s: tuple[float, ...] = ATTENTES_S,
                 retry_after_max_s: float = RETRY_AFTER_MAX_S,
                 dormir: Callable[[float], None] = time.sleep) -> None:
        self.delai_requete_s = delai_requete_s
        self.attentes_s = tuple(attentes_s)
        self.retry_after_max_s = retry_after_max_s
        self.dormir = dormir

    @property
    def essais_max(self) -> int:
        return len(self.attentes_s) + 1

    @staticmethod
    def classer_code(code: int) -> str:
        return TEMPORAIRE if code == 429 or code >= 500 else DEFINITIVE

    @staticmethod
    def classer_exception(exc: BaseException) -> str:
        if isinstance(exc, requests.exceptions.SSLError):
            return DEFINITIVE                  # certificat refusé : réessayer ne change rien
        if isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)):
            return TEMPORAIRE
        return DEFINITIVE

    def attente(self, numero_essai: int, echec: Echec) -> float:
        """Attente avant l'essai numero_essai + 1 (numero_essai commence à 1)."""
        prevue = self.attentes_s[numero_essai - 1]
        if echec.retry_after_s is not None:
            return max(prevue, min(echec.retry_after_s, self.retry_after_max_s))
        return prevue

    def executer(self, essai: Callable[[], Any]) -> tuple[Any, Optional[Echec], int]:
        """Appelle essai() jusqu'au succès ou à un échec définitif, dans la limite des essais.

        essai() renvoie un résultat (succès) ou un Echec. Renvoie (résultat, dernier échec, essais).
        """
        for numero in range(1, self.essais_max + 1):
            resultat = essai()
            if not isinstance(resultat, Echec):
                return resultat, None, numero
            if resultat.categorie != TEMPORAIRE or numero == self.essais_max:
                return None, resultat, numero
            self.dormir(self.attente(numero, resultat))
        raise AssertionError("inaccessible")


def lire_retry_after(valeur: Optional[str]) -> Optional[float]:
    """En-tête Retry-After : un nombre de secondes ou une date HTTP. None s'il est illisible."""
    if not valeur:
        return None
    valeur = valeur.strip()
    try:
        return max(0.0, float(valeur))
    except ValueError:
        pass
    try:
        date = email.utils.parsedate_to_datetime(valeur)
    except (TypeError, ValueError):
        return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    return max(0.0, (date - datetime.now(timezone.utc)).total_seconds())


def _json(reponse: requests.Response) -> dict:
    try:
        contenu = reponse.json()
    except ValueError:
        return {}
    return contenu if isinstance(contenu, dict) else {}


# ----------------------------------------------------------------------------------------
# Canaux
# ----------------------------------------------------------------------------------------


def _sans_accents(texte: str) -> str:
    return unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode("ascii")


class Canal(ABC):
    nom: str = ""
    service: str = ""
    code_succes: int = 200
    champs_requis: tuple[str, ...] = ()

    def __init__(self, parametres: ParametresAlerte, session: requests.Session, politique: PolitiqueReessai) -> None:
        self.parametres = parametres
        self.session = session
        self.politique = politique

    def valeur(self, cle: str) -> str:
        if cle in self.parametres.identifiants:
            return self.parametres.identifiants[cle] or ""
        if cle == "twilio_numero_expediteur":
            return self.parametres.expediteurs.get("sms") or ""
        if cle == "courriel_expediteur":
            return self.parametres.expediteurs.get("courriel") or ""
        return ""

    def erreur_configuration(self) -> Optional[str]:
        """Autre réglage invalide qui empêche l'envoi (aucune requête) ; None s'il n'y en a pas."""
        return None

    def champs_manquants(self) -> list[str]:
        """Champs vides ou encore entre < > : le canal n'envoie alors aucune requête."""
        return [cle for cle in self.champs_requis if etat_champ(cle, self.valeur(cle)) in ("vide", "modele")]

    def envoyer(self, demande: DemandeAlerte, destinataire: str) -> ResultatCanal:
        """Envoi à un destinataire, réessais compris. Ne lève jamais d'exception."""
        debut = time.monotonic()
        masque = masquer_destinataire(destinataire)
        identifiant, echec, essais = self.politique.executer(lambda: self._essai(demande, destinataire))
        duree_ms = (time.monotonic() - debut) * 1000.0
        if echec is None:
            return ResultatCanal(canal=self.nom, destinataire_masque=masque, succes=True,
                                 code_http=self.code_succes, identifiant_message=identifiant,
                                 nombre_essais=essais, duree_ms=duree_ms,
                                 message=self._message_succes())
        return ResultatCanal(canal=self.nom, destinataire_masque=masque, succes=False, code_http=echec.code_http,
                             nombre_essais=essais, categorie_erreur=echec.categorie, duree_ms=duree_ms,
                             message=echec.message)

    def _message_succes(self) -> str:
        return f"Accepté par {self.service}."

    def _essai(self, demande: DemandeAlerte, destinataire: str) -> Any:
        try:
            reponse = self._requete(demande, destinataire)
        except Exception as exc:                          # noqa: BLE001 : envoyer ne lève jamais
            return Echec(PolitiqueReessai.classer_exception(exc), self._message_exception(exc))
        try:
            code = int(reponse.status_code)
            if code == self.code_succes:
                return self._identifiant(reponse)
            retry_after = lire_retry_after(reponse.headers.get("Retry-After")) if code == 429 else None
            return Echec(PolitiqueReessai.classer_code(code) if code >= 400 else DEFINITIVE,
                         self._message_code(code, reponse), code_http=code, retry_after_s=retry_after)
        finally:
            fermer = getattr(reponse, "close", None)
            if callable(fermer):
                fermer()

    def _message_exception(self, exc: BaseException) -> str:
        if isinstance(exc, requests.exceptions.SSLError):
            return f"Certificat de {self.service} refusé : vérifier la date du poste et le réseau (proxy)."
        if isinstance(exc, requests.exceptions.Timeout):
            return f"{self.service} n'a pas répondu dans le délai de {self.politique.delai_requete_s:g} s."
        if isinstance(exc, requests.exceptions.ConnectionError):
            return f"{self.service} injoignable : vérifier la connexion réseau (HTTPS, port 443)."
        return f"Erreur inattendue lors de l'envoi par {self.service} ({type(exc).__name__})."

    def _message_code(self, code: int, reponse: requests.Response) -> str:
        if code == 429:
            return f"{self.service} limite le nombre de requêtes (code 429)."
        if code >= 500:
            return f"{self.service} est momentanément indisponible (code {code})."
        return self._message_definitif(code, reponse)

    @abstractmethod
    def _requete(self, demande: DemandeAlerte, destinataire: str) -> requests.Response: ...

    @abstractmethod
    def _identifiant(self, reponse: requests.Response) -> Optional[str]: ...

    @abstractmethod
    def _message_definitif(self, code: int, reponse: requests.Response) -> str: ...


class CanalSMS(Canal):
    """SMS par l'API Messaging de Twilio (POST formulaire, authentification Basic par clé d'API)."""
    nom = "sms"
    service = "Twilio"
    code_succes = 201
    champs_requis = SECRETS_SMS

    # Codes d'erreur Twilio fréquents (champ « code » du corps JSON) et correction à apporter.
    CODES_TWILIO = {
        21211: "Numéro du destinataire invalide : format international attendu, par exemple +15145550123.",
        21408: "Envoi vers ce pays non autorisé dans la console Twilio (Geo Permissions).",
        21608: "Compte d'essai Twilio : ce numéro doit d'abord être vérifié dans la console (Verified Caller IDs).",
        21610: "Ce destinataire a refusé les SMS de ce numéro (réponse STOP).",
        21606: "Le numéro expéditeur ne peut pas envoyer de SMS : vérifier twilio_numero_expediteur.",
        21659: "Le numéro expéditeur n'appartient pas au compte Twilio : vérifier twilio_numero_expediteur.",
        21212: "Numéro expéditeur invalide : vérifier twilio_numero_expediteur.",
        572005: "Compte d'essai Twilio : la vérification de ce numéro n'est pas terminée (Verified Caller IDs).",
        572006: ("Compte d'essai Twilio : texte libre refusé. Indiquer un modèle d'essai dans "
                 "twilio_modele_essai (secrets.json), par exemple sms_internal_alerts."),
    }

    @property
    def modele_essai(self) -> str:
        return (self.parametres.modele_essai_sms or "").strip()

    def erreur_configuration(self) -> Optional[str]:
        modele = self.modele_essai
        if modele and modele not in MODELES_ESSAI_TWILIO:
            return (f"Modèle d'essai Twilio inconnu « {modele} » dans twilio_modele_essai : choisir parmi "
                    + ", ".join(MODELES_ESSAI_TWILIO) + ", ou laisser vide pour un compte payant.")
        return None

    def _message_succes(self) -> str:
        if self.modele_essai:
            return (f"Accepté par Twilio (compte d'essai : modèle {self.modele_essai}, "
                    "texte fixé par Twilio, sans la date ni la proportion).")
        return "Accepté par Twilio."

    @staticmethod
    def rediger(demande: DemandeAlerte) -> str:
        """Texte sans accents : un seul segment de 160 caractères (section 2.5)."""
        h = demande.horodatage
        pourcentage = round(demande.fraction_changee * 100)
        texte = (f"Alerte videosurveillance : {demande.type_evenement} le {h:%Y-%m-%d} a {h:%H:%M:%S} "
                 f"({pourcentage} % de la zone surveillee).")
        return _sans_accents(texte)

    def _requete(self, demande: DemandeAlerte, destinataire: str) -> requests.Response:
        url = URL_TWILIO.format(compte=self.valeur("twilio_identifiant_compte"))
        return self.session.post(url,
                                 data={"To": destinataire, "From": self.valeur("twilio_numero_expediteur"),
                                       "Body": self.modele_essai or self.rediger(demande)},
                                 auth=(self.valeur("twilio_cle_sid"), self.valeur("twilio_cle_secret")),
                                 timeout=self.politique.delai_requete_s, verify=True)

    def _identifiant(self, reponse: requests.Response) -> Optional[str]:
        sid = _json(reponse).get("sid")
        return str(sid) if sid else None

    def _message_definitif(self, code: int, reponse: requests.Response) -> str:
        code_twilio = _json(reponse).get("code")
        if isinstance(code_twilio, int) and code_twilio in self.CODES_TWILIO:
            return f"{self.CODES_TWILIO[code_twilio]} (Twilio {code_twilio})"
        if code in (401, 403):
            return ("Identifiants Twilio refusés : vérifier twilio_identifiant_compte, twilio_cle_sid "
                    f"et twilio_cle_secret (code {code}).")
        if code == 404:
            return "Compte Twilio introuvable : vérifier twilio_identifiant_compte (code 404)."
        suffixe = f", Twilio {code_twilio}" if isinstance(code_twilio, int) else ""
        return f"Requête refusée par Twilio : vérifier le numéro du destinataire et l'expéditeur (code {code}{suffixe})."


class CanalCourriel(Canal):
    """Courriel par l'API Mail Send v3 de SendGrid (POST JSON, authentification Bearer)."""
    nom = "courriel"
    service = "SendGrid"
    code_succes = 202
    champs_requis = SECRETS_COURRIEL

    @staticmethod
    def rediger(demande: DemandeAlerte) -> tuple[str, str]:
        """(objet, texte) ; le courriel accepte les accents."""
        h = demande.horodatage
        pourcentage = round(demande.fraction_changee * 100)
        objet = f"Alerte vidéosurveillance : {demande.type_evenement}"
        texte = (f"Alerte n° {demande.id_alerte} : {demande.type_evenement} le {h:%Y-%m-%d} à {h:%H:%M:%S}.\n"
                 f"Proportion de la zone surveillée qui a changé : {pourcentage} %.\n\n"
                 "Message envoyé automatiquement par le système de vidéosurveillance.")
        return objet, texte

    def _requete(self, demande: DemandeAlerte, destinataire: str) -> requests.Response:
        objet, texte = self.rediger(demande)
        corps = {"personalizations": [{"to": [{"email": destinataire}]}],
                 "from": {"email": self.valeur("courriel_expediteur")},
                 "subject": objet,
                 "content": [{"type": "text/plain", "value": texte}]}
        return self.session.post(URL_SENDGRID, json=corps,
                                 headers={"Authorization": f"Bearer {self.valeur('sendgrid_cle_api')}"},
                                 timeout=self.politique.delai_requete_s, verify=True)

    def _identifiant(self, reponse: requests.Response) -> Optional[str]:
        return reponse.headers.get("X-Message-Id") or None

    def _message_definitif(self, code: int, reponse: requests.Response) -> str:
        erreurs = _json(reponse).get("errors")
        champs = {str(e.get("field")) for e in erreurs if isinstance(e, dict)} if isinstance(erreurs, list) else set()
        if code == 401:
            return "Clé d'API SendGrid refusée : vérifier sendgrid_cle_api (code 401)."
        if code == 403 or "from" in champs or "from.email" in champs:
            return ("SendGrid refuse l'envoi : l'adresse courriel_expediteur doit être vérifiée "
                    "(Single Sender Verification) et la clé doit avoir le droit Mail Send "
                    f"(code {code}).")
        if code == 404:
            return "Adresse de l'API SendGrid introuvable (code 404)."
        return f"Requête refusée par SendGrid : vérifier l'adresse du destinataire (code {code})."


# ----------------------------------------------------------------------------------------
# Services
# ----------------------------------------------------------------------------------------


class ServiceAlerteFactice(ServiceAlerte):
    """Réalisation sans réseau : enregistre les demandes, simule un succès ou un échec."""

    def __init__(self, echec_simule: str | None = None) -> None:
        self.demandes_recues: list[DemandeAlerte] = []
        self.echec_simule = echec_simule                  # None, "temporaire" ou "definitive"

    def envoyer(self, demande: DemandeAlerte) -> RapportEnvoi:
        self.demandes_recues.append(demande)
        succes = self.echec_simule is None
        resultat = ResultatCanal(canal="factice", destinataire_masque="(factice)", succes=succes,
                                 categorie_erreur=self.echec_simule)
        return RapportEnvoi(id_alerte=demande.id_alerte, resultats=[resultat], mode="factice")


class ServiceAlerteTwilio(ServiceAlerte):
    """Répartit l'alerte sur les canaux actifs, un destinataire à la fois, et regroupe les résultats."""

    CANAUX: dict[str, type[Canal]] = {"sms": CanalSMS, "courriel": CanalCourriel}

    def __init__(self, parametres: ParametresAlerte, session: Optional[requests.Session] = None,
                 politique: Optional[PolitiqueReessai] = None) -> None:
        self.parametres = parametres
        self.session = session if session is not None else requests.Session()
        self.session.verify = True                        # ENF-S2 : jamais désactivé
        self.politique = politique if politique is not None else PolitiqueReessai()

    def envoyer(self, demande: DemandeAlerte) -> RapportEnvoi:
        rapport = RapportEnvoi(id_alerte=demande.id_alerte, mode="twilio")
        for nom in self.parametres.canaux:
            try:
                rapport.resultats.extend(self._envoyer_canal(nom, demande))
            except Exception as exc:                      # noqa: BLE001 : filet de sécurité
                rapport.resultats.append(ResultatCanal(
                    canal=str(nom), destinataire_masque="-", succes=False, nombre_essais=0,
                    categorie_erreur=DEFINITIVE,
                    message=f"Erreur inattendue du canal {nom} ({type(exc).__name__})."))
        for r in rapport.resultats:
            self._inscrire(demande, r)
        return rapport

    def _envoyer_canal(self, nom: str, demande: DemandeAlerte) -> list[ResultatCanal]:
        classe = self.CANAUX.get(nom)
        if classe is None:
            return [self._non_configure(nom, f"Canal inconnu « {nom} » : seuls sms et courriel existent.")]
        canal = classe(self.parametres, self.session, self.politique)
        manquants = canal.champs_manquants()
        if manquants:
            return [self._non_configure(nom, "Canal non configuré : champ vide ou encore entre < > dans secrets.json : "
                                             + ", ".join(manquants) + ".")]
        erreur = canal.erreur_configuration()
        if erreur:
            return [self._non_configure(nom, erreur)]
        destinataires = self.parametres.destinataires.get(nom) or []
        if not destinataires:
            return [self._non_configure(nom, "Canal non configuré : aucun destinataire.")]
        return [canal.envoyer(demande, d) for d in destinataires]

    @staticmethod
    def _non_configure(nom: str, message: str) -> ResultatCanal:
        return ResultatCanal(canal=nom, destinataire_masque="-", succes=False, nombre_essais=0,
                             categorie_erreur=CONFIGURATION, message=message)

    @staticmethod
    def _inscrire(demande: DemandeAlerte, r: ResultatCanal) -> None:
        details = (f"id_alerte={demande.id_alerte} canal={r.canal} destinataire={r.destinataire_masque} "
                   f"succes={r.succes} code={r.code_http} essais={r.nombre_essais} "
                   f"categorie={r.categorie_erreur or '-'} duree_ms={r.duree_ms:.0f} message={r.message}")
        _JOURNAL.log(logging.INFO if r.succes else logging.WARNING, details,
                     extra={"source": "API", "evenement": "ALERTE_ENVOYEE" if r.succes else "ALERTE_ECHEC"})
