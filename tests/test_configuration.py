"""Tests de GestionnaireConfig : validation, enregistrement et vue affichable (ENF-S1, ENF-S4)."""
import json
import logging
from pathlib import Path

import pytest

from videosurveillance.configuration import (CHAMPS_SECRETS, VALEURS_DEFAUT, ConfigurationInvalide,
                                             GestionnaireConfig)
from videosurveillance.messages import ConfigAffichable

URL = "http://192.168.0.10/image.jpg"
EXEMPLE_SECRETS = Path(__file__).resolve().parent.parent / "secrets.exemple.json"


@pytest.fixture
def gestionnaire(tmp_path):
    return GestionnaireConfig(tmp_path / "config.json", tmp_path / "secrets.json")


def valides(**changements):
    """Configuration complète et valide (mode factice), modifiée par `changements`."""
    return {**VALEURS_DEFAUT, "url_camera": URL, "destinataires_sms": [], "destinataires_courriel": [],
            **changements}


def champs(erreurs):
    return {e.champ for e in erreurs}


def ecrire_secrets(gestionnaire, **secrets):
    gestionnaire.fichier_secrets.write_text(json.dumps(secrets), encoding="utf-8")


# --- valider : cas acceptés --------------------------------------------------------------


def test_configuration_valide_sans_erreur(gestionnaire):
    assert gestionnaire.valider(valides()) == []


def test_bornes_incluses_acceptees(gestionnaire):
    v = valides(intervalle_s=0.5, delai_http_s=0.4, seuil_pixel=255, alpha=1, seuil_fraction=0,
                seuil_global=1, persistance_n=1, roi=[0, 0, 640, 480], masques=[[630, 470, 10, 10]])
    assert gestionnaire.valider(v) == []


def test_valeurs_partielles_completees_par_l_enregistre(gestionnaire):
    gestionnaire.enregistrer(valides())
    assert gestionnaire.valider({"seuil_pixel": 40}) == []


# --- valider : champs obligatoires et types ----------------------------------------------


def test_url_obligatoire(gestionnaire):
    erreurs = gestionnaire.valider(valides(url_camera="  "))
    assert [(e.champ, e.message) for e in erreurs] == [("url_camera", "Ce champ est obligatoire.")]


@pytest.mark.parametrize("url", ["ftp://camera/image.jpg", "camera/image.jpg", "http://", "http://hote:abc/x.jpg",
                                 "http://admin:secret@192.168.0.10/image.jpg", "http://hote/mon image.jpg"])
def test_url_invalide(gestionnaire, url):
    assert champs(gestionnaire.valider(valides(url_camera=url))) == {"url_camera"}


def test_identifiants_jamais_dans_l_url(gestionnaire):
    erreurs = gestionnaire.valider(valides(url_camera="http://admin:secret@192.168.0.10/image.jpg"))
    assert "Utilisateur" in erreurs[0].message


@pytest.mark.parametrize("champ, valeur", [("intervalle_s", "1"), ("seuil_pixel", 25.5), ("seuil_pixel", True),
                                           ("persistance_n", 2.0), ("alpha", float("nan")),
                                           ("anti_rafale_s", float("inf")), ("seuil_fraction", None)])
def test_types_refuses(gestionnaire, champ, valeur):
    assert champ in champs(gestionnaire.valider(valides(**{champ: valeur})))


def test_un_seul_message_par_champ(gestionnaire):
    erreurs = gestionnaire.valider(valides(intervalle_s="abc"))
    assert [e.champ for e in erreurs] == ["intervalle_s"]


def test_parametre_inconnu_refuse(gestionnaire):
    assert champs(gestionnaire.valider(valides(sueil_pixel=10))) == {"sueil_pixel"}


# --- valider : plages ---------------------------------------------------------------------


@pytest.mark.parametrize("champ, valeur", [
    ("intervalle_s", 0.4), ("intervalle_s", 1.5), ("delai_http_s", 0), ("delai_http_s", 1.0),
    ("seuil_pixel", -1), ("seuil_pixel", 256), ("alpha", 0), ("alpha", 1.01), ("seuil_fraction", -0.01),
    ("seuil_fraction", 1.5), ("seuil_global", 1.2), ("persistance_n", 0), ("anti_rafale_s", 0),
    ("camera_authentification", "ntlm"), ("moteur", "cuda"), ("mode_alerte", "pigeon"),
])
def test_hors_plage(gestionnaire, champ, valeur):
    assert champ in champs(gestionnaire.valider(valides(**{champ: valeur})))


def test_delai_inferieur_a_l_intervalle(gestionnaire):
    assert gestionnaire.valider(valides(intervalle_s=0.5, delai_http_s=0.5))[0].champ == "delai_http_s"
    # Si l'intervalle est lui-même faux, seul l'intervalle est signalé.
    assert champs(gestionnaire.valider(valides(intervalle_s=3.0, delai_http_s=2.0))) == {"intervalle_s"}


def test_seuil_global_superieur_au_seuil_de_detection(gestionnaire):
    erreurs = gestionnaire.valider(valides(seuil_fraction=0.3, seuil_global=0.3))
    assert champs(erreurs) == {"seuil_global"}
    assert "seuil de détection" in erreurs[0].message


def test_messages_des_seuils_en_pourcentage(gestionnaire):
    erreurs = gestionnaire.valider(valides(seuil_fraction=2))
    assert "100 %" in erreurs[0].message


# --- valider : zone d'intérêt et masques ---------------------------------------------------


@pytest.mark.parametrize("roi", [[0, 0, 641, 480], [10, 10, 0, 50], [-1, 0, 10, 10], [600, 0, 50, 10],
                                 [0, 0, 640], "0,0,640,480", [0, 0, 64.5, 48]])
def test_roi_invalide(gestionnaire, roi):
    assert champs(gestionnaire.valider(valides(roi=roi))) == {"roi"}


def test_masques_designes_par_indice(gestionnaire):
    erreurs = gestionnaire.valider(valides(masques=[[0, 0, 10, 10], [630, 470, 20, 20], "x"]))
    assert champs(erreurs) == {"masques[1]", "masques[2]"}
    assert "n° 2" in erreurs[0].message


def test_masques_facultatifs(gestionnaire):
    assert gestionnaire.valider(valides(masques=[])) == []


# --- valider : authentification de la caméra -----------------------------------------------


def test_identifiants_camera_obligatoires_hors_aucune(gestionnaire):
    erreurs = gestionnaire.valider(valides(camera_authentification="digest"))
    assert champs(erreurs) == {"camera_utilisateur", "camera_mot_de_passe"}


def test_identifiants_camera_deja_enregistres_suffisent(gestionnaire):
    ecrire_secrets(gestionnaire, camera_utilisateur="admin", camera_mot_de_passe="m0t")
    assert gestionnaire.valider(valides(camera_authentification="basic")) == []


def test_identifiants_camera_saisis_suffisent(gestionnaire):
    v = valides(camera_authentification="basic", camera_utilisateur="admin", camera_mot_de_passe="m0t")
    assert gestionnaire.valider(v) == []


def test_secret_doit_etre_du_texte(gestionnaire):
    assert "camera_mot_de_passe" in champs(gestionnaire.valider(valides(camera_mot_de_passe=1234)))


# --- valider : alertes ------------------------------------------------------------------------


def test_au_moins_un_canal(gestionnaire):
    assert champs(gestionnaire.valider(valides(canaux=[]))) == {"canaux"}
    assert champs(gestionnaire.valider(valides(canaux=["pigeon"]))) == {"canaux"}


def test_mode_factice_sans_identifiants_ni_destinataires(gestionnaire):
    assert gestionnaire.valider(valides(mode_alerte="factice", canaux=["sms", "courriel"])) == []


def test_mode_twilio_sms_exige_identifiants_et_destinataire(gestionnaire):
    erreurs = gestionnaire.valider(valides(mode_alerte="twilio", canaux=["sms"]))
    assert champs(erreurs) == {"destinataires_sms", "twilio_identifiant_compte", "twilio_cle_sid",
                               "twilio_cle_secret", "twilio_numero_expediteur"}


def test_mode_twilio_courriel_exige_cle_expediteur_et_destinataire(gestionnaire):
    erreurs = gestionnaire.valider(valides(mode_alerte="twilio", canaux=["courriel"]))
    assert champs(erreurs) == {"destinataires_courriel", "sendgrid_cle_api", "courriel_expediteur"}


def test_mode_twilio_complet(gestionnaire):
    ecrire_secrets(gestionnaire, twilio_identifiant_compte="AC1", twilio_cle_sid="SK1", twilio_cle_secret="s",
                   sendgrid_cle_api="SG.x", destinataires_sms=["+15145550123"])
    v = valides(mode_alerte="twilio", canaux=["sms", "courriel"], twilio_numero_expediteur="+15145550100",
                courriel_expediteur="alertes@exemple.ca", destinataires_courriel=["garde@exemple.ca"])
    del v["destinataires_sms"]                     # repris de secrets.json
    assert gestionnaire.valider(v) == []


def test_format_des_destinataires(gestionnaire):
    erreurs = gestionnaire.valider(valides(destinataires_sms=["+15145550123", "5145550123", "+0123456789"],
                                           destinataires_courriel=["garde@exemple.ca", "garde@exemple"]))
    assert champs(erreurs) == {"destinataires_sms[1]", "destinataires_sms[2]", "destinataires_courriel[1]"}
    assert "5145550123" in erreurs[0].message


def test_format_des_expediteurs(gestionnaire):
    erreurs = gestionnaire.valider(valides(twilio_numero_expediteur="514-555-0100", courriel_expediteur="moi"))
    assert champs(erreurs) == {"twilio_numero_expediteur", "courriel_expediteur"}


# --- valider : secrets.json copié de l'exemple par setup.bat (espaces réservés <...>) ----------


@pytest.fixture
def secrets_de_l_exemple(gestionnaire):
    """secrets.json tel que setup.bat le crée : une copie de secrets.exemple.json."""
    gestionnaire.fichier_secrets.write_text(EXEMPLE_SECRETS.read_text(encoding="utf-8"), encoding="utf-8")
    return gestionnaire


def test_exemple_accepte_en_mode_factice(secrets_de_l_exemple):
    """Après setup.bat, Démarrer doit fonctionner en mode factice sans toucher secrets.json."""
    v = valides(mode_alerte="factice", canaux=["sms", "courriel"])
    del v["destinataires_sms"], v["destinataires_courriel"]
    assert secrets_de_l_exemple.valider(v) == []


def test_espace_reserve_compte_comme_absent_en_mode_twilio(secrets_de_l_exemple):
    erreurs = secrets_de_l_exemple.valider(valides(mode_alerte="twilio", canaux=["sms", "courriel"],
                                                   destinataires_sms=["+15145550123"],
                                                   destinataires_courriel=["garde@exemple.ca"]))
    attendus = {"twilio_identifiant_compte", "twilio_cle_sid", "twilio_cle_secret",
                "twilio_numero_expediteur", "sendgrid_cle_api", "courriel_expediteur"}
    assert champs(erreurs) == attendus
    assert all("Obligatoire" in e.message for e in erreurs)    # pas « Format international »


def test_espace_reserve_camera_compte_comme_absent(secrets_de_l_exemple):
    erreurs = secrets_de_l_exemple.valider(valides(camera_authentification="basic"))
    assert champs(erreurs) == {"camera_utilisateur", "camera_mot_de_passe"}


def test_vue_affichable_espace_reserve_non_defini(secrets_de_l_exemple):
    assert not any(secrets_de_l_exemple.vue_affichable().secrets_definis.values())


# --- enregistrer ------------------------------------------------------------------------------


def test_enregistrer_separe_parametres_et_secrets(gestionnaire):
    gestionnaire.enregistrer(valides(camera_authentification="basic", camera_utilisateur="admin",
                                     camera_mot_de_passe="m0t", destinataires_sms=["+15145550123"]))
    config = json.loads(gestionnaire.fichier_config.read_text(encoding="utf-8"))
    secrets = json.loads(gestionnaire.fichier_secrets.read_text(encoding="utf-8"))
    assert config["url_camera"] == URL and config["camera_authentification"] == "basic"
    assert set(config) == set(VALEURS_DEFAUT)
    assert "m0t" not in gestionnaire.fichier_config.read_text(encoding="utf-8")
    assert "15145550123" not in gestionnaire.fichier_config.read_text(encoding="utf-8")
    assert secrets["camera_mot_de_passe"] == "m0t"
    assert secrets["destinataires_sms"] == ["+15145550123"]


def test_enregistrer_refuse_une_configuration_invalide(gestionnaire):
    with pytest.raises(ConfigurationInvalide) as exc:
        gestionnaire.enregistrer(valides(seuil_pixel=300))
    assert champs(exc.value.erreurs) == {"seuil_pixel"}
    assert not gestionnaire.fichier_config.exists() and not gestionnaire.fichier_secrets.exists()


def test_secret_vide_conserve_l_ancien(gestionnaire):
    ecrire_secrets(gestionnaire, twilio_cle_secret="ancien", sendgrid_cle_api="SG.a")
    gestionnaire.enregistrer(valides(twilio_cle_secret="", sendgrid_cle_api="SG.nouveau"))
    secrets = json.loads(gestionnaire.fichier_secrets.read_text(encoding="utf-8"))
    assert secrets["twilio_cle_secret"] == "ancien"
    assert secrets["sendgrid_cle_api"] == "SG.nouveau"


def test_enregistrer_puis_charger(gestionnaire):
    gestionnaire.enregistrer(valides(seuil_pixel=40, masques=[[0, 0, 100, 20]]))
    config = gestionnaire.charger()
    assert config["seuil_pixel"] == 40 and config["masques"] == [[0, 0, 100, 20]]


def test_enregistrer_renvoie_les_champs_modifies(gestionnaire):
    assert "url_camera" in gestionnaire.enregistrer(valides())
    assert gestionnaire.enregistrer(valides(seuil_pixel=40, sendgrid_cle_api="SG.x")) == \
        ["sendgrid_cle_api", "seuil_pixel"]
    assert gestionnaire.enregistrer(valides(seuil_pixel=40)) == []


def test_enregistrer_n_ecrit_aucun_fichier_temporaire(gestionnaire, tmp_path):
    gestionnaire.enregistrer(valides())
    assert sorted(f.name for f in tmp_path.iterdir()) == ["config.json", "secrets.json"]


def test_journal_sans_valeur_de_secret(gestionnaire, caplog):
    with caplog.at_level(logging.INFO, logger="videosurveillance.configuration"):
        gestionnaire.enregistrer(valides(camera_mot_de_passe="Tr3sSecret", destinataires_sms=["+15145550123"]))
    assert "camera_mot_de_passe" in caplog.text
    assert "Tr3sSecret" not in caplog.text and "15145550123" not in caplog.text


# --- vue_affichable ---------------------------------------------------------------------------


def test_vue_affichable_sans_valeur_de_secret(gestionnaire):
    gestionnaire.enregistrer(valides(camera_mot_de_passe="Tr3sSecret", sendgrid_cle_api="SG.cle",
                                     destinataires_sms=["+15145550123"],
                                     destinataires_courriel=["garde@exemple.ca"]))
    vue = gestionnaire.vue_affichable()
    assert isinstance(vue, ConfigAffichable)
    assert set(vue.secrets_definis) == set(CHAMPS_SECRETS)
    assert vue.secrets_definis["camera_mot_de_passe"] is True
    assert vue.secrets_definis["sendgrid_cle_api"] is True
    assert vue.secrets_definis["twilio_cle_secret"] is False
    assert vue.destinataires == {"sms": ["+15145550123"], "courriel": ["garde@exemple.ca"]}
    assert "Tr3sSecret" not in repr(vue) and "SG.cle" not in repr(vue)


def test_vue_affichable_ignore_une_cle_etrangere_de_config_json(gestionnaire):
    gestionnaire.fichier_config.write_text(json.dumps({"camera_mot_de_passe": "fuite", "seuil_pixel": 30}),
                                           encoding="utf-8")
    vue = gestionnaire.vue_affichable()
    assert vue.parametres["seuil_pixel"] == 30
    assert set(vue.parametres) == set(VALEURS_DEFAUT)
    assert "fuite" not in repr(vue)


def test_vue_affichable_sans_fichiers(gestionnaire):
    vue = gestionnaire.vue_affichable()
    assert vue.parametres == VALEURS_DEFAUT
    assert vue.destinataires == {"sms": [], "courriel": []}
    assert not any(vue.secrets_definis.values())


def test_vue_affichable_ne_modifie_pas_les_valeurs_par_defaut(gestionnaire):
    gestionnaire.vue_affichable().parametres["roi"][2] = 10
    assert VALEURS_DEFAUT["roi"] == [0, 0, 640, 480]
