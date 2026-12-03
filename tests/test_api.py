"""Tests du composant API : service factice et service Twilio/SendGrid.

Aucun accès réseau : la session HTTP est remplacée par une fausse session qui renvoie des
réponses préparées, et les attentes entre essais sont enregistrées au lieu d'être dormies.
Les identifiants ci-dessous sont factices.
"""
import logging
from datetime import datetime

import pytest
import requests

from videosurveillance.api import (CanalSMS, ParametresAlerte, PolitiqueReessai,
                                   ServiceAlerteFactice, ServiceAlerteTwilio, lire_retry_after,
                                   masquer_destinataire)
from videosurveillance.journal import Formateur, FiltreSecrets
from videosurveillance.messages import DemandeAlerte

COMPTE = "AC" + "0" * 32
CLE_SID = "SK" + "1" * 32
CLE_SECRET = "secret-de-test-123456"
CLE_SENDGRID = "SG.cleDeTestFactice01.signatureFactice0123"
NUMERO = "+15145551234"
NUMERO_2 = "+15145559876"
COURRIEL = "alice@exemple.com"


def demande(n=1):
    return DemandeAlerte(n, datetime(2026, 11, 28, 14, 5, 12), "mouvement détecté", 0.18)


class FausseReponse:
    def __init__(self, code, corps=None, en_tetes=None):
        self.status_code = code
        self._corps = corps
        self.headers = requests.structures.CaseInsensitiveDict(en_tetes or {})
        self.fermee = False

    def json(self):
        if self._corps is None:
            raise ValueError("pas de JSON")
        return self._corps

    def close(self):
        self.fermee = True


class FausseSession:
    """Renvoie, dans l'ordre, les réponses (ou lève les exceptions) de la liste fournie."""

    def __init__(self, *reponses):
        self.reponses = list(reponses)
        self.appels = []
        self.verify = False

    def post(self, url, **kwargs):
        self.appels.append((url, kwargs))
        suivante = self.reponses.pop(0)
        if isinstance(suivante, BaseException):
            raise suivante
        return suivante


class Dormeur:
    def __init__(self):
        self.attentes = []

    def __call__(self, secondes):
        self.attentes.append(secondes)


def parametres(canaux=("sms",), sms=(NUMERO,), courriel=(COURRIEL,), **retraits):
    secrets = {"twilio_identifiant_compte": COMPTE, "twilio_cle_sid": CLE_SID, "twilio_cle_secret": CLE_SECRET,
               "twilio_numero_expediteur": "+14385550000", "sendgrid_cle_api": CLE_SENDGRID,
               "courriel_expediteur": "alertes@exemple.com",
               "destinataires_sms": list(sms), "destinataires_courriel": list(courriel)}
    for cle in retraits:
        secrets[cle] = ""
    return ParametresAlerte.depuis({"canaux": list(canaux)}, secrets)


def service(session, **kw):
    dormeur = Dormeur()
    return ServiceAlerteTwilio(parametres(**kw), session=session, politique=PolitiqueReessai(dormir=dormeur)), dormeur


def sms_ok(sid="SMabc"):
    return FausseReponse(201, {"sid": sid, "status": "queued"})


# ---------------------------------------------------------------------------------------
# Service factice
# ---------------------------------------------------------------------------------------


def test_factice_enregistre_les_demandes():
    service_factice = ServiceAlerteFactice()
    rapport = service_factice.envoyer(demande(1))
    assert service_factice.demandes_recues == [demande(1)]
    assert rapport.succes_global and rapport.mode == "factice"


@pytest.mark.parametrize("echec", ["temporaire", "definitive"])
def test_factice_simule_un_echec(echec):
    rapport = ServiceAlerteFactice(echec_simule=echec).envoyer(demande())
    assert not rapport.succes_global
    assert rapport.resultats[0].categorie_erreur == echec


# ---------------------------------------------------------------------------------------
# Succès et forme des requêtes
# ---------------------------------------------------------------------------------------


def test_sms_succes_et_forme_de_la_requete():
    session = FausseSession(sms_ok("SM123"))
    svc, dormeur = service(session)
    rapport = svc.envoyer(demande(7))

    assert rapport.mode == "twilio" and rapport.id_alerte == 7 and rapport.succes_global
    r = rapport.resultats[0]
    assert (r.canal, r.succes, r.code_http, r.identifiant_message, r.nombre_essais) == ("sms", True, 201, "SM123", 1)
    assert r.categorie_erreur is None and dormeur.attentes == []

    url, kw = session.appels[0]
    assert url == f"https://api.twilio.com/2010-04-01/Accounts/{COMPTE}/Messages.json"
    assert kw["auth"] == (CLE_SID, CLE_SECRET)
    assert kw["timeout"] == 10 and kw["verify"] is True
    assert kw["data"]["To"] == NUMERO and kw["data"]["From"] == "+14385550000"
    assert kw["data"]["Body"] == ("Alerte videosurveillance : mouvement detecte le 2026-11-28 a 14:05:12 "
                                  "(18 % de la zone surveillee).")
    assert svc.session.verify is True


def test_texte_sms_sans_accents_et_court():
    texte = CanalSMS.rediger(demande())
    assert texte.isascii() and len(texte) <= 160


def test_courriel_succes_et_forme_de_la_requete():
    session = FausseSession(FausseReponse(202, en_tetes={"X-Message-Id": "msg-42"}))
    svc, _ = service(session, canaux=("courriel",))
    r = svc.envoyer(demande()).resultats[0]
    assert (r.canal, r.succes, r.code_http, r.identifiant_message) == ("courriel", True, 202, "msg-42")

    url, kw = session.appels[0]
    assert url == "https://api.sendgrid.com/v3/mail/send"
    assert kw["headers"]["Authorization"] == f"Bearer {CLE_SENDGRID}"
    assert kw["timeout"] == 10 and kw["verify"] is True
    corps = kw["json"]
    assert corps["personalizations"] == [{"to": [{"email": COURRIEL}]}]
    assert corps["from"] == {"email": "alertes@exemple.com"}
    assert corps["subject"] == "Alerte vidéosurveillance : mouvement détecté"
    assert "2026-11-28 à 14:05:12" in corps["content"][0]["value"]


def test_deux_canaux_une_requete_par_destinataire():
    session = FausseSession(sms_ok(), sms_ok(), FausseReponse(202))
    svc, _ = service(session, canaux=("sms", "courriel"), sms=(NUMERO, NUMERO_2))
    rapport = svc.envoyer(demande())
    assert [r.canal for r in rapport.resultats] == ["sms", "sms", "courriel"]
    assert len(session.appels) == 3 and all(r.succes for r in rapport.resultats)


# ---------------------------------------------------------------------------------------
# Erreurs temporaires : réessais
# ---------------------------------------------------------------------------------------


def test_erreur_temporaire_puis_succes():
    session = FausseSession(FausseReponse(503), sms_ok("SM9"))
    svc, dormeur = service(session)
    r = svc.envoyer(demande()).resultats[0]
    assert r.succes and r.nombre_essais == 2 and r.identifiant_message == "SM9"
    assert dormeur.attentes == [2.0]


def test_twilio_reessaie_seulement_les_erreurs_temporaires():
    """5xx répétés : 3 essais au plus, attentes de 2 s puis 5 s."""
    session = FausseSession(FausseReponse(500), FausseReponse(502), FausseReponse(503))
    svc, dormeur = service(session)
    r = svc.envoyer(demande()).resultats[0]
    assert not r.succes and r.nombre_essais == 3 and r.categorie_erreur == "temporaire"
    assert r.code_http == 503 and "indisponible" in r.message
    assert dormeur.attentes == [2.0, 5.0]


@pytest.mark.parametrize("exception", [requests.exceptions.ConnectTimeout("t"), requests.exceptions.ReadTimeout("t"),
                                       requests.exceptions.ConnectionError("c")])
def test_delai_depasse_ou_connexion_impossible_reessayes(exception):
    session = FausseSession(exception, sms_ok())
    svc, dormeur = service(session)
    r = svc.envoyer(demande()).resultats[0]
    assert r.succes and r.nombre_essais == 2 and dormeur.attentes == [2.0]


def test_429_respecte_retry_after_plafonne():
    session = FausseSession(FausseReponse(429, en_tetes={"Retry-After": "12"}),
                            FausseReponse(429, en_tetes={"Retry-After": "3600"}), sms_ok())
    svc, dormeur = service(session)
    r = svc.envoyer(demande()).resultats[0]
    assert r.succes and r.nombre_essais == 3
    assert dormeur.attentes == [12.0, 30.0]


def test_429_sans_retry_after_garde_les_attentes_prevues():
    session = FausseSession(FausseReponse(429), sms_ok())
    svc, dormeur = service(session)
    assert svc.envoyer(demande()).resultats[0].succes and dormeur.attentes == [2.0]


def test_lire_retry_after():
    assert lire_retry_after("7") == 7.0
    assert lire_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0          # date passée
    assert lire_retry_after("n'importe quoi") is None and lire_retry_after(None) is None


# ---------------------------------------------------------------------------------------
# Erreurs définitives : aucun réessai
# ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("code", [400, 401, 403, 404])
def test_erreur_definitive_sans_reessai(code):
    session = FausseSession(FausseReponse(code, {"code": 20003, "message": "Authenticate"}), sms_ok())
    svc, dormeur = service(session)
    r = svc.envoyer(demande()).resultats[0]
    assert not r.succes and r.nombre_essais == 1 and r.categorie_erreur == "definitive"
    assert r.code_http == code and dormeur.attentes == [] and len(session.appels) == 1
    assert r.message


def test_compte_essai_numero_non_verifie():
    session = FausseSession(FausseReponse(400, {"code": 21608, "message": "The number is unverified..."}))
    svc, _ = service(session)
    r = svc.envoyer(demande()).resultats[0]
    assert "vérifié" in r.message and "21608" in r.message and "unverified" not in r.message


def test_sendgrid_expediteur_non_verifie():
    corps = {"errors": [{"message": "The from address does not match a verified Sender Identity", "field": "from"}]}
    session = FausseSession(FausseReponse(403, corps))
    svc, dormeur = service(session, canaux=("courriel",))
    r = svc.envoyer(demande()).resultats[0]
    assert r.categorie_erreur == "definitive" and r.nombre_essais == 1 and dormeur.attentes == []
    assert "Single Sender Verification" in r.message


def test_certificat_refuse_definitif():
    session = FausseSession(requests.exceptions.SSLError("certificat"))
    svc, dormeur = service(session)
    r = svc.envoyer(demande()).resultats[0]
    assert r.categorie_erreur == "definitive" and r.nombre_essais == 1 and dormeur.attentes == []


def test_exception_imprevue_jamais_propagee():
    session = FausseSession(RuntimeError("panne interne"))
    svc, _ = service(session)
    r = svc.envoyer(demande()).resultats[0]
    assert not r.succes and r.categorie_erreur == "definitive" and "panne interne" not in r.message


def test_echec_d_un_destinataire_n_empeche_pas_les_autres():
    session = FausseSession(FausseReponse(400, {"code": 21211}), sms_ok("SM2"))
    svc, _ = service(session, sms=(NUMERO, NUMERO_2))
    rapport = svc.envoyer(demande())
    assert [r.succes for r in rapport.resultats] == [False, True]
    assert rapport.succes_global


# ---------------------------------------------------------------------------------------
# Configuration incomplète
# ---------------------------------------------------------------------------------------


def test_secret_manquant_aucune_requete():
    session = FausseSession()
    svc, _ = service(session, canaux=("sms", "courriel"), twilio_cle_secret=None, sendgrid_cle_api=None)
    rapport = svc.envoyer(demande())
    assert session.appels == [] and not rapport.succes_global
    assert [(r.canal, r.categorie_erreur, r.nombre_essais) for r in rapport.resultats] == \
        [("sms", "configuration", 0), ("courriel", "configuration", 0)]
    assert "twilio_cle_secret" in rapport.resultats[0].message
    assert "sendgrid_cle_api" in rapport.resultats[1].message


def test_aucun_destinataire():
    session = FausseSession()
    svc, _ = service(session, sms=())
    r = svc.envoyer(demande()).resultats[0]
    assert session.appels == [] and r.categorie_erreur == "configuration"


# ---------------------------------------------------------------------------------------
# Masquage
# ---------------------------------------------------------------------------------------


def test_masquage_des_destinataires():
    assert masquer_destinataire("+15145551234") == "+1••••••1234"
    assert masquer_destinataire("alice@exemple.com") == "a•••@exemple.com"
    assert masquer_destinataire("123") == "•••"


def test_destinataires_masques_dans_le_rapport():
    session = FausseSession(sms_ok(), FausseReponse(400, {"code": 21211}))
    svc, _ = service(session, canaux=("sms", "courriel"))
    rapport = svc.envoyer(demande())
    assert [r.destinataire_masque for r in rapport.resultats] == ["+1••••••1234", "a•••@exemple.com"]
    assert NUMERO not in repr(rapport) and COURRIEL not in repr(rapport)
    assert COMPTE not in repr(svc.parametres) and CLE_SECRET not in repr(svc.parametres)


def test_journal_sans_destinataire_complet_ni_secret(caplog):
    session = FausseSession(FausseReponse(401, {"code": 20003, "message": f"bad {CLE_SID}"}),
                            FausseReponse(500, {"errors": [{"message": CLE_SENDGRID}]}),
                            FausseReponse(500), FausseReponse(500))
    svc, _ = service(session, canaux=("sms", "courriel"))
    with caplog.at_level(logging.INFO, logger="videosurveillance.api"):
        svc.envoyer(demande(3))
    # Ce qui serait écrit dans le fichier, après le filtre et le formateur du journal.
    filtre, formateur = FiltreSecrets(), Formateur()
    lignes = []
    for record in caplog.records:
        filtre.filter(record)
        lignes.append(formateur.format(record))
    texte = "\n".join(lignes) + "\n" + caplog.text
    assert len(lignes) == 2 and "| API |" in lignes[0]
    assert "+1••••••1234" in texte and "a•••@exemple.com" in texte
    for interdit in (NUMERO, COURRIEL, COMPTE, CLE_SID, CLE_SECRET, CLE_SENDGRID, "api.twilio.com", "Authorization"):
        assert interdit not in texte


@pytest.mark.parametrize("valeur", ["<IDENTIFIANT_COMPTE>", "<AC" + "0" * 32 + ">", "<>"])
def test_valeur_entre_chevrons_aucune_requete(valeur):
    """Une valeur de secrets.exemple.json (ou une vraie valeur laissée entre < >) n'est jamais envoyée."""
    session = FausseSession()
    svc, _ = service(session)
    svc.parametres.identifiants["twilio_identifiant_compte"] = valeur
    r = svc.envoyer(demande()).resultats[0]
    assert session.appels == [] and r.categorie_erreur == "configuration"
    assert "twilio_identifiant_compte" in r.message and "< >" in r.message


def test_etat_champ():
    from videosurveillance.api import etat_champ
    assert etat_champ("twilio_identifiant_compte", COMPTE) == "defini"
    assert etat_champ("twilio_identifiant_compte", "") == "vide"
    assert etat_champ("twilio_identifiant_compte", "<IDENTIFIANT_COMPTE>") == "modele"
    assert etat_champ("twilio_identifiant_compte", "SK123") == "format"
    assert etat_champ("twilio_cle_sid", COMPTE) == "defini"             # Account SID accepté avec l'Auth Token
    assert etat_champ("sendgrid_cle_api", "abc") == "format"
    assert etat_champ("courriel_expediteur", "pas-une-adresse") == "format"


# ---------------------------------------------------------------------------------------
# Compte d'essai Twilio : modèle prédéfini au lieu du texte libre
# ---------------------------------------------------------------------------------------


def test_modele_essai_envoye_dans_body():
    session = FausseSession(sms_ok("SM7"))
    svc, _ = service(session)
    svc.parametres.modele_essai_sms = "sms_internal_alerts"
    r = svc.envoyer(demande()).resultats[0]
    assert r.succes and "modèle sms_internal_alerts" in r.message
    assert session.appels[0][1]["data"]["Body"] == "sms_internal_alerts"


def test_sans_modele_texte_libre_par_defaut():
    assert ParametresAlerte.depuis({"canaux": ["sms"]}, {}).modele_essai_sms == ""
    secrets = {"twilio_modele_essai": " sms_account_alerts "}
    assert ParametresAlerte.depuis({}, secrets).modele_essai_sms == "sms_account_alerts"


def test_modele_essai_inconnu_aucune_requete():
    session = FausseSession()
    svc, _ = service(session)
    svc.parametres.modele_essai_sms = "mon_modele"
    r = svc.envoyer(demande()).resultats[0]
    assert session.appels == [] and r.categorie_erreur == "configuration" and "sms_internal_alerts" in r.message


def test_572006_texte_libre_refuse_en_essai():
    session = FausseSession(FausseReponse(400, {"code": 572006, "message": "Invalid template name"}))
    svc, dormeur = service(session)
    r = svc.envoyer(demande()).resultats[0]
    assert r.categorie_erreur == "definitive" and r.nombre_essais == 1 and dormeur.attentes == []
    assert "twilio_modele_essai" in r.message and "572006" in r.message


def test_succes_global_si_un_canal_reussit():
    """Tableau 28 : vrai si au moins un destinataire est atteint sur au moins un canal."""
    session = FausseSession(FausseReponse(400, {"code": 572006}), FausseReponse(202))
    svc, _ = service(session, canaux=("sms", "courriel"))
    rapport = svc.envoyer(demande())
    assert [r.succes for r in rapport.resultats] == [False, True] and rapport.succes_global


def test_modele_essai_espace_reserve_ignore():
    assert ParametresAlerte.depuis({}, {"twilio_modele_essai": "<VIDE_OU_MODELE_ESSAI>"}).modele_essai_sms == ""
