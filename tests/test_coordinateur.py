"""Tests du Coordinateur (A4) : commandes non bloquantes, threads, événements, erreurs, journal.

Ce sont des tests d'intégration : le Coordinateur est réel, CALCUL tourne dans un vrai processus
« spawn » avec le moteur NumPy, et le service d'alerte est le service factice. Seule la caméra est
remplacée par une doublure, définie ici, dans tests/ (l'application n'utilise jamais de caméra
simulée). Les fichiers de configuration sont écrits dans un dossier temporaire.
"""
import json
import logging
import multiprocessing
import os
import threading
import time

import numpy as np
import pytest
from PIL import Image as ImagePil

from videosurveillance.api import ServiceAlerteFactice
from videosurveillance.camera import DelaiDepasse, ImageAcquise
from videosurveillance.configuration import GestionnaireConfig, VALEURS_DEFAUT
from videosurveillance.journal import FiltreSecrets, Formateur
from videosurveillance.main import (
    Coordinateur, SuperviseurCalcul, cause_echec, config_calcul, parametres_camera, resumer_rapport,
)
from videosurveillance.messages import (
    AlerteEchouee, AlerteEnvoyee, Arret, ConfigCalcul, DetectionSansEnvoi, Erreur, ErreurCalcul, Etat,
    EtatSurveillance, Image, ImageRecue, Mesure, MoteurRetenu, Pret, RapportEnvoi, ResultatCanal, ResultatMesure,
)

DELAI_S = 30.0                       # attente maximale d'un événement (démarrage de CALCUL compris)
CONFIG = {**VALEURS_DEFAUT, "url_camera": "http://camera.test/image.jpg", "intervalle_s": 0.5,
          "delai_http_s": 0.4, "persistance_n": 1, "anti_rafale_s": 60.0, "moteur": "numpy",
          "mode_alerte": "factice", "canaux": ["sms"]}

GRIS = np.full((480, 640), 100, dtype=np.uint8)
BLANC = np.full((480, 640), 250, dtype=np.uint8)


def scene(x: int) -> np.ndarray:
    """Fond gris avec un carré clair de 100 x 100 : environ 3,3 % de l'image, au-dessus du seuil de 2 %."""
    pixels = GRIS.copy()
    pixels[200:300, x:x + 100] = 250
    return pixels


# ------------------------------------------------------------------ doublure de caméra

class Scenario:
    """Suite d'images (tableaux NumPy) ou d'exceptions ; la dernière se répète ensuite."""

    def __init__(self, *elements):
        self.elements = list(elements)
        self.position = 0
        self.urls: list[str] = []
        self.parametres: list = []

    def fabrique(self, parametres):
        self.parametres.append(parametres)
        return _FausseCamera(self)


class _FausseCamera:
    def __init__(self, scenario: Scenario):
        self.scenario = scenario

    def acquerir(self, url: str, delai_s: float) -> ImageAcquise:
        sc = self.scenario
        sc.urls.append(url)
        i = min(sc.position, len(sc.elements) - 1)
        sc.position += 1
        element = sc.elements[i]
        if isinstance(element, Exception):
            raise element
        repetee = i > 0 and sc.elements[i - 1] is element
        return ImageAcquise(image_couleur=ImagePil.fromarray(element).convert("RGB"), pixels_gris=element,
                            horodatage=time.time(), taille_origine=(640, 480), redimensionnee=False,
                            image_repetee=repetee, taille_octets=1000, duree_ms=5.0)


class EspionSuperviseur(SuperviseurCalcul):
    """SuperviseurCalcul réel qui note le type de chaque message envoyé à CALCUL."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.envoyes: list = []

    def envoyer(self, message):
        self.envoyes.append(message)
        super().envoyer(message)

    def types(self) -> list[str]:
        return [type(m).__name__ for m in self.envoyes]


# ------------------------------------------------------------------ faux CALCUL (processus enfants)

def _meurt_apres_pret(taches, resultats, moteur, config):
    resultats.put(Pret(moteur="faux"))
    time.sleep(0.3)
    os._exit(1)                                          # arrêt anormal, sans passer par Arret


def _muet(taches, resultats, moteur, config):
    time.sleep(60)                                       # n'envoie jamais Pret


def _repli_en_session(taches, resultats, moteur, config):
    """Comme CALCUL quand le moteur numba tombe en panne sur la première image (A6)."""
    resultats.put(Pret(moteur="numba"))
    premiere = True
    while True:
        message = taches.get()
        if isinstance(message, Arret):
            return
        if isinstance(message, Image):
            if premiere:
                premiere = False
                resultats.put(ErreurCalcul(message.id_image, "moteur numba défaillant (simulé) : repli sur NumPy"))
                resultats.put(Pret(moteur="numpy", raison_repli="moteur numba défaillant en cours de session"))
            else:
                resultats.put(ResultatMesure(message.id_image, message.horodatage, 0.0, 1.0))


# ------------------------------------------------------------------ outils

class Recepteur:
    """Lit la file d'événements comme la GUI, et garde tout ce qui est arrivé."""

    def __init__(self, coordinateur: Coordinateur):
        self.coordinateur = coordinateur
        self.recus: list = []

    def lire(self, duree_s: float = 0.0) -> list:
        fin = time.monotonic() + duree_s
        while True:
            try:
                self.recus.append(self.coordinateur.evenements.get(timeout=0.05))
            except Exception:
                if time.monotonic() >= fin:
                    return self.recus

    def jusqu_a(self, condition, delai_s: float = DELAI_S) -> list:
        fin = time.monotonic() + delai_s
        while not condition(self.recus):
            if time.monotonic() > fin:
                resume = [_nom(e) for e in self.recus][-40:]
                pytest.fail(f"condition non atteinte en {delai_s} s ; derniers événements : {resume}")
            try:
                self.recus.append(self.coordinateur.evenements.get(timeout=0.05))
            except Exception:
                pass
        return self.recus

    def de_type(self, classe) -> list:
        return [e for e in self.recus if isinstance(e, classe)]

    def etats(self) -> list[Etat]:
        return [e.etat for e in self.de_type(EtatSurveillance)]


def _nom(e) -> str:
    if isinstance(e, EtatSurveillance):
        return f"Etat({e.etat.name})"
    if isinstance(e, Erreur):
        return f"Erreur({e.source})"
    return type(e).__name__


def compte(classe, n: int = 1):
    return lambda recus: sum(isinstance(e, classe) for e in recus) >= n


def etat(etat_attendu: Etat, n: int = 1):
    return lambda recus: sum(isinstance(e, EtatSurveillance) and e.etat == etat_attendu for e in recus) >= n


def calcul_actif() -> bool:
    return any(p.name == "CALCUL" for p in multiprocessing.active_children())


@pytest.fixture
def fabrique(tmp_path):
    """Crée des Coordinateurs sur des fichiers temporaires ; chacun est fermé à la fin du test."""
    crees = []

    def creer(config=None, secrets=None, scenario=None, **kw):
        fichier_config, fichier_secrets = tmp_path / "config.json", tmp_path / "secrets.json"
        fichier_config.write_text(json.dumps(CONFIG if config is None else config), encoding="utf-8")
        fichier_secrets.write_text(json.dumps(secrets or {"destinataires_sms": [], "destinataires_courriel": []}),
                                   encoding="utf-8")
        scenario = scenario or Scenario(GRIS)
        coordinateur = Coordinateur(gestionnaire=GestionnaireConfig(fichier_config, fichier_secrets),
                                    fabrique_camera=scenario.fabrique, dossier_journal=None, **kw)
        crees.append(coordinateur)
        return coordinateur, Recepteur(coordinateur), scenario

    yield creer
    for coordinateur in crees:
        coordinateur.fermer()


# ------------------------------------------------------------------ configuration (sans processus)

def test_lire_config_ne_revele_aucun_secret(fabrique):
    coordinateur, _, _ = fabrique(secrets={"twilio_cle_secret": "valeur-tres-secrete", "destinataires_sms": [],
                                           "destinataires_courriel": []})
    vue = coordinateur.lire_config()
    assert vue.parametres["url_camera"] == CONFIG["url_camera"]
    assert vue.secrets_definis["twilio_cle_secret"] is True
    assert "valeur-tres-secrete" not in repr(vue)


def test_appliquer_config_valide_puis_invalide(fabrique, tmp_path):
    coordinateur, _, _ = fabrique()
    assert coordinateur.appliquer_config({"intervalle_s": 0.7}) == []
    assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))["intervalle_s"] == 0.7
    erreurs = coordinateur.appliquer_config({"intervalle_s": 5})
    assert [e.champ for e in erreurs] == ["intervalle_s"]
    assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))["intervalle_s"] == 0.7


def test_lire_config_fichier_illisible(fabrique, tmp_path):
    coordinateur, recepteur, _ = fabrique()
    (tmp_path / "config.json").write_text("{ pas du json", encoding="utf-8")
    vue = coordinateur.lire_config()
    assert vue.parametres == VALEURS_DEFAUT
    assert [e.source for e in recepteur.lire().__iter__() if isinstance(e, Erreur)] == ["configuration"]


def test_fonctions_de_conversion():
    assert config_calcul(CONFIG) == ConfigCalcul(roi=(0, 0, 640, 480), masques=[], seuil_pixel=25, alpha=0.05)
    assert parametres_camera(CONFIG, {"camera_mot_de_passe": "x"}).mot_de_passe is None   # authentification aucune
    p = parametres_camera({**CONFIG, "camera_authentification": "digest"},
                          {"camera_utilisateur": "u", "camera_mot_de_passe": "m"})
    assert (p.authentification, p.utilisateur, p.mot_de_passe) == ("digest", "u", "m")
    rapport = RapportEnvoi(1, [ResultatCanal("sms", "+1••••••1234", True),
                               ResultatCanal("sms", "+1••••••9876", False, categorie_erreur="temporaire"),
                               ResultatCanal("courriel", "a•••@exemple.com", True)], mode="twilio")
    assert resumer_rapport(rapport) == "SMS : +1••••••1234, 1 échec ; Courriel : a•••@exemple.com"
    echec = RapportEnvoi(2, [ResultatCanal("sms", "-", False, categorie_erreur="configuration",
                                           message="Canal non configuré : aucun destinataire.")], mode="twilio")
    assert cause_echec(echec) == "Canal non configuré : aucun destinataire."


# ------------------------------------------------------------------ démarrage, cycles, arrêt

def test_suite_d_evenements_et_arret_propre(fabrique):
    coordinateur, recepteur, _ = fabrique(scenario=Scenario(GRIS, GRIS, GRIS, GRIS))
    debut = time.monotonic()
    coordinateur.demarrer()
    assert time.monotonic() - debut < 0.2                            # rend la main aussitôt (ENF-P3)
    recepteur.jusqu_a(compte(Mesure, 3))
    noms = [_nom(e) for e in recepteur.recus]
    assert noms[:3] == ["Etat(DEMARRAGE)", "MoteurRetenu", "Etat(EN_SURVEILLANCE)"]
    assert recepteur.de_type(MoteurRetenu)[0].moteur == "numpy"
    ids = [e.id_image for e in recepteur.de_type(ImageRecue)]
    assert ids == list(range(1, len(ids) + 1))                      # une ImageRecue par intervalle
    assert recepteur.de_type(ImageRecue)[0].image.size == (640, 480)
    mesures = recepteur.de_type(Mesure)
    assert all(m.fraction_changee == 0.0 and m.duree_cycle_ms > 0 for m in mesures)
    assert calcul_actif()

    debut = time.monotonic()
    coordinateur.arreter()
    assert time.monotonic() - debut < 0.2
    recepteur.jusqu_a(etat(Etat.ARRETEE), delai_s=10.0)
    assert recepteur.etats()[-1] == Etat.ARRETEE and recepteur.de_type(EtatSurveillance)[-1].detail == ""
    assert not calcul_actif()
    assert not any(t.name in ("acquisition", "reception") and t.is_alive() for t in threading.enumerate())


def test_detection_alerte_puis_anti_rafale(fabrique):
    coordinateur, recepteur, _ = fabrique(scenario=Scenario(GRIS, GRIS, scene(50), scene(400), scene(50)))
    coordinateur.demarrer()
    recepteur.jusqu_a(compte(DetectionSansEnvoi))
    alertes = recepteur.de_type(AlerteEnvoyee)
    assert len(alertes) == 1 and alertes[0].id_alerte == 1
    assert "factice" in alertes[0].resume
    assert recepteur.de_type(DetectionSansEnvoi)[0].fraction_changee > CONFIG["seuil_fraction"]


def test_changement_global_reinitialise_la_reference(fabrique):
    espion = EspionSuperviseur()
    coordinateur, recepteur, _ = fabrique(scenario=Scenario(GRIS, GRIS, BLANC), superviseur=espion)
    coordinateur.demarrer()
    recepteur.jusqu_a(compte(Mesure, 5))
    fractions = [m.fraction_changee for m in recepteur.de_type(Mesure)]
    i = next(i for i, f in enumerate(fractions) if f > CONFIG["seuil_global"])
    assert fractions[i + 1:] and all(f == 0.0 for f in fractions[i + 1:])   # nouvelle référence
    assert espion.types().count("Reinitialiser") == 1
    assert not recepteur.de_type(AlerteEnvoyee) and not recepteur.de_type(DetectionSansEnvoi)


def test_camera_indisponible_puis_retablie(fabrique):
    panne = DelaiDepasse("La caméra n'a pas répondu à temps.")
    coordinateur, recepteur, _ = fabrique(scenario=Scenario(GRIS, panne, panne, GRIS))
    coordinateur.demarrer()
    recepteur.jusqu_a(etat(Etat.EN_SURVEILLANCE, 2))
    erreurs = [e for e in recepteur.de_type(Erreur) if e.source == "camera"]
    assert [e.message for e in erreurs] == [panne.message_operateur] * 2
    indisponibles = [e for e in recepteur.de_type(EtatSurveillance) if e.etat == Etat.CAMERA_INDISPONIBLE]
    assert [e.detail for e in indisponibles] == [f"1 échec consécutif : {panne.message_operateur}",
                                                 f"2 échecs consécutifs : {panne.message_operateur}"]
    assert recepteur.etats()[-1] == Etat.EN_SURVEILLANCE


def test_valeur_invalide_remplacee_par_sa_valeur_par_defaut(fabrique):
    coordinateur, recepteur, _ = fabrique(config={**CONFIG, "intervalle_s": 3})
    coordinateur.demarrer()
    recepteur.jusqu_a(etat(Etat.EN_SURVEILLANCE))
    erreurs = [e for e in recepteur.de_type(Erreur) if e.source == "configuration"]
    assert len(erreurs) == 1 and "intervalle_s" in erreurs[0].message


def test_configuration_incomplete_refusee(fabrique):
    coordinateur, recepteur, _ = fabrique(config={**CONFIG, "url_camera": ""})
    coordinateur.demarrer()
    recus = recepteur.lire(0.5)
    assert [_nom(e) for e in recus] == ["Erreur(configuration)", "Etat(ARRETEE)"]
    assert "url_camera" in recus[0].message
    assert not calcul_actif()


def test_panne_de_calcul_relance(fabrique):
    coordinateur, recepteur, _ = fabrique()
    coordinateur.demarrer()
    recepteur.jusqu_a(compte(Mesure, 2))
    for p in multiprocessing.active_children():
        if p.name == "CALCUL":
            p.kill()
    recepteur.jusqu_a(compte(MoteurRetenu, 2))
    erreurs = [e for e in recepteur.de_type(Erreur) if e.source == "calcul"]
    assert len(erreurs) == 1 and "relance" in erreurs[0].message
    n = len(recepteur.de_type(Mesure))
    recepteur.jusqu_a(compte(Mesure, n + 2))                         # la surveillance reprend
    assert Etat.ARRETEE not in recepteur.etats()


def test_trop_de_pannes_arrete_la_surveillance(fabrique):
    coordinateur, recepteur, _ = fabrique(superviseur=SuperviseurCalcul(cible=_meurt_apres_pret))
    coordinateur.demarrer()
    recepteur.jusqu_a(etat(Etat.ARRETEE), delai_s=60.0)
    erreurs = [e.message for e in recepteur.de_type(Erreur) if e.source == "calcul"]
    assert len(erreurs) == 4 and "surveillance arrêtée" in erreurs[-1]
    assert len(recepteur.de_type(MoteurRetenu)) == 4                 # démarrage + 3 relances
    assert "surveillance arrêtée" in recepteur.de_type(EtatSurveillance)[-1].detail
    assert not calcul_actif()


def test_repli_du_moteur_en_session_mis_a_jour_dans_la_gui(fabrique):
    coordinateur, recepteur, _ = fabrique(superviseur=SuperviseurCalcul(cible=_repli_en_session))
    coordinateur.demarrer()
    recepteur.jusqu_a(compte(MoteurRetenu, 2))
    moteurs = recepteur.de_type(MoteurRetenu)
    assert [m.moteur for m in moteurs] == ["numba", "numpy"] and "défaillant" in moteurs[1].raison_repli
    assert [e.source for e in recepteur.de_type(Erreur)] == ["calcul"]
    n = len(recepteur.de_type(Mesure))
    recepteur.jusqu_a(compte(Mesure, n + 2))                         # la surveillance continue
    assert Etat.ARRETEE not in recepteur.etats()


def test_arret_pendant_le_demarrage(fabrique):
    coordinateur, recepteur, _ = fabrique(superviseur=SuperviseurCalcul(cible=_muet))
    coordinateur.demarrer()
    recepteur.jusqu_a(etat(Etat.DEMARRAGE))
    time.sleep(0.3)
    debut = time.monotonic()
    coordinateur.arreter()
    recepteur.jusqu_a(etat(Etat.ARRETEE), delai_s=15.0)
    assert time.monotonic() - debut < 10.0                           # sans attendre le délai de Pret (60 s)
    assert not recepteur.de_type(MoteurRetenu)
    assert not calcul_actif()


# ------------------------------------------------------------------ alertes

def test_envoi_echoue(fabrique):
    coordinateur, recepteur, _ = fabrique(scenario=Scenario(GRIS, GRIS, scene(50)),
                                          fabrique_service=lambda c, s: ServiceAlerteFactice("definitive"))
    coordinateur.demarrer()
    recepteur.jusqu_a(compte(AlerteEchouee))
    assert recepteur.de_type(AlerteEchouee)[0].cause.startswith("Simulation (mode factice)")
    assert not recepteur.de_type(AlerteEnvoyee)


class ServiceLent(ServiceAlerteFactice):
    def envoyer(self, demande):
        time.sleep(1.0)
        return super().envoyer(demande)


def test_alerte_en_attente_envoyee_apres_arreter(fabrique):
    coordinateur, recepteur, _ = fabrique(scenario=Scenario(GRIS, GRIS, scene(50)),
                                          fabrique_service=lambda c, s: ServiceLent())
    coordinateur.demarrer()
    recepteur.jusqu_a(lambda r: any(isinstance(e, Mesure) and e.fraction_changee > 0 for e in r))
    coordinateur.arreter()                                           # l'envoi est en cours
    recepteur.jusqu_a(compte(AlerteEnvoyee), delai_s=10.0)
    recepteur.jusqu_a(etat(Etat.ARRETEE), delai_s=10.0)


# ------------------------------------------------------------------ changements pendant la surveillance

def test_changement_de_configuration_pendant_la_surveillance(fabrique):
    espion = EspionSuperviseur()
    coordinateur, recepteur, scenario = fabrique(superviseur=espion)
    coordinateur.demarrer()
    recepteur.jusqu_a(compte(Mesure, 1))
    assert coordinateur.appliquer_config({"roi": [0, 0, 320, 240]}) == []
    n = len(recepteur.de_type(Mesure))
    recepteur.jusqu_a(compte(Mesure, n + 2))
    assert ConfigCalcul(roi=(0, 0, 320, 240)) in espion.envoyes
    assert coordinateur.appliquer_config({"url_camera": "http://autre.test/image.jpg"}) == []
    n = len(recepteur.de_type(Mesure))
    recepteur.jusqu_a(compte(Mesure, n + 2))
    assert "Reinitialiser" in espion.types()
    assert scenario.urls[-1] == "http://autre.test/image.jpg"
    assert len(scenario.parametres) == 2                             # caméra recréée pour la nouvelle URL


# ------------------------------------------------------------------ fermeture et journal

def test_fermer_pendant_la_surveillance(fabrique):
    coordinateur, recepteur, _ = fabrique()
    coordinateur.demarrer()
    recepteur.jusqu_a(compte(Mesure, 1))
    debut = time.monotonic()
    coordinateur.fermer()
    assert time.monotonic() - debut < 10.0
    assert not calcul_actif()
    assert not any(t.name in ("acquisition", "reception", "envoi") and t.is_alive() for t in threading.enumerate())
    assert recepteur.lire(0.2) and recepteur.etats()[-1] == Etat.ARRETEE


def test_journal_complet_et_sans_secret(fabrique, tmp_path):
    fichier = tmp_path / "videosurveillance.log"
    gestionnaire = logging.FileHandler(fichier, encoding="utf-8")
    gestionnaire.setFormatter(Formateur())
    gestionnaire.addFilter(FiltreSecrets())
    journal = logging.getLogger("videosurveillance")
    niveau = journal.level
    journal.addHandler(gestionnaire)
    journal.setLevel(logging.INFO)
    secrets = {"camera_utilisateur": "operateur", "camera_mot_de_passe": "MotDePasse-Tres-Secret-42",
               "destinataires_sms": [], "destinataires_courriel": []}
    try:
        coordinateur, recepteur, scenario = fabrique(config={**CONFIG, "camera_authentification": "basic"},
                                                     secrets=secrets,
                                                     scenario=Scenario(GRIS, GRIS, scene(50), scene(400)))
        coordinateur.demarrer()
        recepteur.jusqu_a(compte(DetectionSansEnvoi))
        coordinateur.arreter()
        recepteur.jusqu_a(etat(Etat.ARRETEE), delai_s=10.0)
    finally:
        journal.removeHandler(gestionnaire)
        journal.setLevel(niveau)
        gestionnaire.close()
    assert scenario.parametres[0].mot_de_passe == "MotDePasse-Tres-Secret-42"   # transmis à CAMERA...
    texte = fichier.read_text(encoding="utf-8")
    assert "MotDePasse-Tres-Secret-42" not in texte                             # ...mais jamais journalisé
    for evenement in ("demarrage", "cycle", "detection", "envoi", "arret"):
        assert f"| {evenement} |" in texte, evenement
    assert "decision=ALERTE" in texte and "decision=DETECTION_SANS_ENVOI" in texte
