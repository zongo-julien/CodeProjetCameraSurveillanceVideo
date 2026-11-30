"""Tests de la GUI avec le faux coordinateur (aucune caméra, aucun MAIN).

Ignorés si aucun affichage n'est disponible (Tkinter ne peut pas créer de fenêtre).
"""
import csv
import queue
import time
import tkinter as tk
from types import SimpleNamespace

import pytest
from PIL import Image

from outils.faux_coordinateur import FauxCoordinateur
from videosurveillance import gui
from videosurveillance.messages import (AlerteEchouee, AlerteEnvoyee, DetectionSansEnvoi, Erreur, ErreurChamp,
                                        Etat, EtatSurveillance, ImageRecue, Mesure)


@pytest.fixture
def fenetre():
    try:
        racine = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"aucun affichage disponible : {exc}")
    racine.withdraw()
    coordinateur = FauxCoordinateur()
    f = gui.FenetrePrincipale(coordinateur, racine)
    yield f
    coordinateur.fermer()
    racine.destroy()


def image(n=1):
    return ImageRecue(time.time(), n, Image.new("RGB", (640, 480)))


def souris(editeur, x, y):
    """Événement souris aux coordonnées de l'image (converties à l'échelle de l'éditeur)."""
    return SimpleNamespace(x=x * editeur.echelle, y=y * editeur.echelle)


def glisser(editeur, depart, arrivee):
    editeur._appui(souris(editeur, *depart))
    editeur._glisser(souris(editeur, *arrivee))
    editeur._relache(souris(editeur, *arrivee))


def test_conversions_de_saisie():
    assert gui.lire_reel("0,5") == 0.5 and gui.lire_entier("12") == 12
    with pytest.raises(ValueError):
        gui.lire_entier("1.5")
    assert gui.nom_champ("masques[2]") == "masques" and gui.nom_champ("roi.x") == "roi"
    assert gui.formater_nombre(1.0) == "1" and gui.formater_nombre(0.05) == "0.05"
    assert gui.hote("http://admin:secret@192.168.0.90/image.jpg") == "192.168.0.90"
    assert gui.rectangle_normalise(300, 200, 100, -20) == [100, 0, 200, 200]   # tracé à l'envers, borné


def test_valeurs_du_formulaire(fenetre):
    page = fenetre.page_reglages
    valeurs, erreurs = page.valeurs()
    assert erreurs == []
    assert valeurs["seuil_fraction"] == pytest.approx(0.02)       # affiché 2 %, transmis 0.02
    assert valeurs["roi"] == [0, 0, 640, 480]
    assert valeurs["canaux"] == ["sms"]
    assert not any(cle in valeurs for cle in gui.CHAMPS_SECRETS)    # secrets vides : non transmis


def test_saisie_non_numerique_signalee_sans_appel(fenetre):
    page = fenetre.page_reglages
    page.vars["intervalle_s"].set("abc")
    erreurs = page.enregistrer()
    assert [e.champ for e in erreurs] == ["intervalle_s"]
    assert page.champs["intervalle_s"].en_erreur


def test_erreurs_de_main_affichees_par_champ(fenetre):
    page = fenetre.page_reglages
    page.afficher_section("alertes")
    page.vars["url_camera"].set("ftp://camera")
    page.vars["alpha"].set("2")
    erreurs = page.enregistrer()
    assert {e.champ for e in erreurs} >= {"url_camera", "alpha"}
    assert page.champs["url_camera"].en_erreur and page.champs["alpha"].en_erreur
    assert page.sections_en_erreur() >= {"camera", "fins"}
    assert page.section_active.get() == "camera"                  # on mène à la première section à revoir
    assert page.marques_erreur["fins"].winfo_manager() == "pack"   # repère rouge sur « Réglages fins »
    assert "Caméra" in page.retour.cget("text")
    page.afficher_erreurs([ErreurChamp("masques[0]", "hors image")])
    assert page.champs["masques"].en_erreur


def test_enregistrement_puis_secret_jamais_reaffiche(fenetre):
    page = fenetre.page_reglages
    page.vars["camera_mot_de_passe"].set("motdepasse")
    page.vars["camera_authentification"].set("Basic")
    page.vars["camera_utilisateur"].set("admin")
    assert page.enregistrer() == []
    assert page.vars["camera_mot_de_passe"].get() == ""
    assert page.mentions["camera_mot_de_passe"].cget("text") == gui.MENTION_SECRET_DEFINI
    page.vars["url_camera"].set("http://autre")
    page.charger()                                       # Annuler
    assert page.vars["url_camera"].get() == "http://exemple/image.jpg"


def test_boutons_selon_l_etat(fenetre):
    page = fenetre.page_surveiller
    assert page.bouton_demarrer.instate(["!disabled"]) and page.bouton_arreter.instate(["disabled"])
    assert page.bouton_demarrer.winfo_manager() == "pack" and not page.bouton_arreter.winfo_manager()
    assert page.bouton_demarrer.cget("style") == page.bouton_arreter.cget("style") == "Grand.Danger.TButton"
    fenetre.distribuer(EtatSurveillance(time.time(), Etat.EN_SURVEILLANCE))
    assert page.bouton_demarrer.instate(["disabled"]) and page.bouton_arreter.instate(["!disabled"])
    assert page.bouton_arreter.winfo_manager() == "pack"
    fenetre.distribuer(EtatSurveillance(time.time(), Etat.ARRETEE))
    assert page.bouton_demarrer.instate(["!disabled"])


def test_lecteur_borne_et_derniere_image_seulement(fenetre):
    file = queue.Queue()
    recus = []
    lecteur = gui.LecteurEvenements(fenetre.racine, file, recus.append)
    for n in range(60):
        file.put(image(n))
    file.put(Mesure(time.time(), 0.1, 50.0))
    assert lecteur.passage() == gui.MAX_PAR_PASSAGE
    assert [e.id_image for e in recus] == [49]
    recus.clear()
    assert lecteur.passage() == 11
    assert isinstance(recus[0], Mesure) and recus[-1].id_image == 59


def test_historique_limite_a_200(fenetre):
    historique = fenetre.page_historique
    for n in range(205):
        fenetre.distribuer(AlerteEnvoyee(time.time(), n, "SMS : +1••••••1234"))
    fenetre.distribuer(AlerteEchouee(time.time(), 999, "service indisponible"))
    fenetre.distribuer(Erreur(time.time(), "camera", "délai dépassé"))     # carte d'état seulement
    enfants = historique.journal.get_children()
    assert len(enfants) == len(historique.entrees) == gui.MAX_ENTREES_JOURNAL
    premiere = historique.journal.item(enfants[0])
    assert "echec" in premiere["tags"] and "999" in premiere["values"][0]
    assert "délai dépassé" in fenetre.page_surveiller.derniere_erreur.cget("text")
    assert len(fenetre.page_surveiller.entrees_fil) == gui.ENTREES_FIL
    assert sum(e["image"] is not None for e in historique.entrees) <= gui.MAX_IMAGES_GARDEES


def test_filtres_et_export_csv(fenetre, tmp_path):
    historique = fenetre.page_historique
    t = time.time()
    fenetre.distribuer(image())
    fenetre.distribuer(AlerteEnvoyee(t, 1, "SMS : +1••••••1234"))
    fenetre.distribuer(DetectionSansEnvoi(t + 1, 0.05))
    fenetre.distribuer(AlerteEchouee(t + 2, 2, "Twilio refuse la clé"))
    historique.filtre.set("alertes")
    historique._remplir_tableau()
    assert len(historique.journal.get_children()) == 1
    assert historique.boutons_filtre["tout"].cget("text") == "Tout · 3"
    historique.journal.selection_set(historique.journal.get_children()[0])
    historique._afficher_detail()
    assert historique._photo_detail is not None                  # image prise au moment de l'alerte
    historique.filtre.set("tout")
    historique._remplir_tableau()
    chemin = tmp_path / "historique.csv"
    assert historique.exporter_csv(str(chemin)) == 3
    lignes = list(csv.reader(chemin.open(encoding="utf-8-sig"), delimiter=";"))
    assert lignes[0] == ["date", "heure", "quoi", "détail"] and lignes[1][2] == "Alerte n° 1 envoyée"


def test_image_affichee_et_reference_conservee(fenetre):
    fenetre.distribuer(image(3))
    assert fenetre.page_surveiller._photo is not None
    assert fenetre.page_reglages.editeur._photo is not None


def test_bandeau_mode_essai(fenetre):
    assert fenetre.bandeau_factice.winfo_manager() == "pack"


def test_pastille_du_haut_suit_l_etat(fenetre):
    fenetre.distribuer(EtatSurveillance(time.time(), Etat.DEMARRAGE))
    fenetre.distribuer(EtatSurveillance(time.time(), Etat.EN_SURVEILLANCE))
    assert fenetre.texte_entete.cget("text").startswith(Etat.EN_SURVEILLANCE.value + " depuis")
    fenetre.distribuer(EtatSurveillance(time.time(), Etat.CAMERA_INDISPONIBLE, "3 échecs de suite."))
    assert fenetre.texte_entete.cget("text") == Etat.CAMERA_INDISPONIBLE.value
    assert fenetre.page_surveiller.detail_etat.cget("text") == "3 échecs de suite."
    quoi = [e["quoi"] for e in fenetre.page_historique.entrees]
    assert quoi == ["Caméra muette", "Surveillance lancée"]          # la panne est notée une seule fois


def test_carte_d_alerte_puis_retour_au_calme(fenetre):
    page = fenetre.page_surveiller
    fenetre.distribuer(EtatSurveillance(time.time(), Etat.EN_SURVEILLANCE))
    fenetre.distribuer(AlerteEnvoyee(time.time(), 7, "SMS : +1••••••1234"))
    assert page.libelle_etat.cget("text") == "Quelqu'un bouge dans la zone"
    assert "Prochaine alerte possible dans" in page.aide_boutons.cget("text")
    page._alerte = (time.time() - 1000, "")                         # le délai anti-rafale est passé
    page.tic()
    assert page.libelle_etat.cget("text") == gui.TITRE_ETAT[Etat.EN_SURVEILLANCE]


def test_modifications_non_enregistrees_signalees(fenetre):
    page = fenetre.page_reglages
    assert page.bouton_annuler.instate(["disabled"])
    page.vars["seuil_fraction"].set("3")
    fenetre.racine.update()
    assert page.modifie and page.bouton_annuler.instate(["!disabled"])
    assert page.var_curseur.get() == 3                              # le curseur suit la saisie
    assert fenetre.titre_page("reglages") == "Réglages •"
    page.annuler()
    assert not page.modifie and fenetre.titre_page("reglages") == "Réglages"


def test_zone_et_masques_traces_a_la_souris(fenetre):
    page = fenetre.page_reglages
    editeur = page.editeur
    glisser(editeur, (400, 360), (120, 80))                           # tracé à l'envers
    assert [v.get() for v in page.vars_roi] == ["120", "80", "280", "280"]
    editeur.outil.set("masque")
    glisser(editeur, (8, 8), (228, 36))
    assert editeur.masques == [[8, 8, 220, 28]] and editeur.selection == 0
    assert [v.get() for v in page.vars_masque] == ["8", "8", "220", "28"]
    page.vars_masque[2].set("200")                                    # valeur exacte tapée au clavier
    assert editeur.masques == [[8, 8, 200, 28]]
    glisser(editeur, (50, 20), (60, 30))                              # glisser dans le masque : déplacement
    assert editeur.masques == [[18, 18, 200, 28]]
    editeur.choisir("roi")
    glisser(editeur, (400, 360), (500, 400))                          # poignée en bas à droite de la zone
    assert editeur.roi == [120, 80, 380, 320]
    fenetre.racine.update()
    valeurs, _ = page.valeurs()
    assert valeurs["roi"] == [120, 80, 380, 320] and valeurs["masques"] == [[18, 18, 200, 28]]
    assert page.modifie
    editeur.choisir(0)
    editeur.supprimer_selection()                                     # touche Suppr
    assert editeur.masques == []
    editeur.outil.set("zone")
    glisser(editeur, (10, 10), (11, 11))                              # trop petit : simple clic
    assert editeur.roi == [120, 80, 380, 320]


def test_erreur_effacee_des_que_le_champ_change(fenetre):
    page = fenetre.page_reglages
    page.vars["intervalle_s"].set("abc")
    page.enregistrer()
    assert page.champs["intervalle_s"].en_erreur
    page.vars["intervalle_s"].set("1")
    assert not page.champs["intervalle_s"].en_erreur
    assert "camera" not in page.sections_en_erreur()


def test_navigation_entre_pages(fenetre):
    fenetre.afficher_page("historique")
    assert fenetre.page_historique.winfo_manager() == "grid" and not fenetre.page_surveiller.winfo_manager()
    fenetre.page_surveiller.lien_reglages.invoke()                    # lien « Ouvrir les réglages »
    assert fenetre.page_active == "reglages"


def test_theme_sombre_et_nombres_a_la_francaise():
    assert gui.pourcent(0.184) == "18,4 %" and gui.nombre_fr(30.0, 0) == "30"
    try:
        racine = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"aucun affichage disponible : {exc}")
    racine.withdraw()
    coordinateur = FauxCoordinateur()
    try:
        f = gui.FenetrePrincipale(coordinateur, racine, mode="sombre")
        assert f.c["app"] == gui.theme.SOMBRE["app"]
        assert set(gui.theme.SOMBRE) == set(gui.theme.CLAIR)
    finally:
        coordinateur.fermer()
        racine.destroy()
