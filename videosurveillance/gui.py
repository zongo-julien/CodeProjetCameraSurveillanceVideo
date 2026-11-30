"""Composant GUI : interface Tkinter « console de garde » (pages Surveiller, Historique, Réglages).

La GUI ne dépend que de IControle et des événements de messages.py. Elle ne contient aucune
règle de validation : elle affiche, champ par champ, les erreurs renvoyées par MAIN.
L'apparence suit la maquette retenue (passe 1, bleus et blanc) ; couleurs et polices viennent
de theme.py. La zone d'intérêt et les masques se tracent à la souris sur l'image.
Pour la développer sans MAIN : python -m outils.faux_coordinateur
Responsable : Julien Zongo. Référence : document « 3.0 Composantes » V2.1, section 2.6.
"""
from __future__ import annotations

import csv
import queue
import re
import time
import tkinter as tk
from collections import deque
from tkinter import filedialog, ttk
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from PIL import Image as ImagePil
from PIL import ImageTk

from videosurveillance import theme
from videosurveillance.main import IControle
from videosurveillance.messages import (AlerteEchouee, AlerteEnvoyee, ConfigAffichable, DetectionSansEnvoi,
                                        ErreurChamp, Erreur, Etat, EtatSurveillance, Evenement, ImageRecue,
                                        Mesure, MoteurRetenu)

PERIODE_MS = 100          # lecture des événements toutes les 100 ms
MAX_PAR_PASSAGE = 50      # borne le temps passé à chaque passage
MAX_ENTREES_JOURNAL = 200
MAX_IMAGES_GARDEES = 50   # images prises au moment d'une alerte, gardées pour l'historique
LARGEUR_IMAGE, HAUTEUR_IMAGE = 640, 480
ECHELLE_EDITEUR = 0.9     # image des réglages : 576 × 432
TAILLE_VIGNETTE = (368, 276)
DUREE_COURBE_S = 60
TAILLE_MIN_RECT = 4       # en pixels de l'image
RAYON_POIGNEE = 7         # en pixels de l'écran
ENTREES_FIL = 4           # événements montrés sur la page Surveiller
LARGEUR_COLONNE = 250     # texte de la colonne de droite des réglages de zone

AUTHENTIFICATIONS = {"aucune": "aucune", "basic": "Basic", "digest": "Digest"}
MOTEURS = ("auto", "numba", "numpy")

# Champs de secrets.json : leur valeur n'est jamais reçue de MAIN, seulement « défini » ou non.
# La valeur booléenne indique si la saisie est masquée.
CHAMPS_SECRETS: dict[str, bool] = {
    "camera_utilisateur": False,
    "camera_mot_de_passe": True,
    "twilio_identifiant_compte": False,
    "twilio_cle_sid": False,
    "twilio_cle_secret": True,
    "twilio_numero_expediteur": False,
    "sendgrid_cle_api": True,
    "courriel_expediteur": False,
}
CHAMPS_AVANCES = ("seuil_pixel", "seuil_global", "persistance_n", "anti_rafale_s", "alpha", "delai_http_s",
                  "moteur")
MENTION_SECRET_DEFINI = "Enregistré ; laisser vide pour conserver."
MENTION_SECRET_ABSENT = "Pas encore saisi."

# Réglages : sections de la colonne de gauche, et section de chaque champ (pour y mener l'utilisateur).
SECTIONS = (("camera", "Caméra"), ("zone", "Zone et masques"), ("alertes", "Alertes"), ("fins", "Réglages fins"))
SECTION_DU_CHAMP: dict[str, str] = {
    **{cle: "camera" for cle in ("url_camera", "camera_authentification", "camera_utilisateur",
                                 "camera_mot_de_passe", "intervalle_s")},
    **{cle: "zone" for cle in ("roi", "masques", "seuil_fraction")},
    **{cle: "alertes" for cle in ("mode_alerte", "canaux", "destinataires_sms", "destinataires_courriel",
                                  "twilio_identifiant_compte", "twilio_cle_sid", "twilio_cle_secret",
                                  "twilio_numero_expediteur", "sendgrid_cle_api", "courriel_expediteur")},
    **{cle: "fins" for cle in CHAMPS_AVANCES},
}

# Textes des états. {debut}, {intervalle} et {anti_rafale} viennent de la configuration.
TITRE_ETAT = {
    Etat.ARRETEE: "Surveillance arrêtée",
    Etat.DEMARRAGE: "Démarrage en cours",
    Etat.EN_SURVEILLANCE: "Tout est calme",
    Etat.CAMERA_INDISPONIBLE: "La caméra ne répond plus",
}
DETAIL_ETAT = {
    Etat.ARRETEE: "Rien n'est analysé pour le moment.",
    Etat.DEMARRAGE: "On contacte la caméra…",
    Etat.EN_SURVEILLANCE: "La caméra est suivie depuis {debut}.",
    Etat.CAMERA_INDISPONIBLE: "La dernière image reçue reste affichée.",
}
AIDE_ETAT = {
    Etat.ARRETEE: "Tout est prêt. La caméra sera interrogée toutes les {intervalle} s.",
    Etat.DEMARRAGE: "On contacte la caméra et on lance le calcul…",
    Etat.EN_SURVEILLANCE: "Après une alerte, on attend {anti_rafale} s avant d'en envoyer une autre.",
    Etat.CAMERA_INDISPONIBLE: "On réessaie à chaque image. Si ça dure, vérifiez que la caméra est allumée "
                              "et que son adresse est la bonne.",
}
AIDE_CONFIG_INVALIDE = "Pour démarrer, il faut d'abord des réglages valides."
# Pastille de la barre du haut : (fond, texte, point).
COULEURS_ETAT = {
    Etat.ARRETEE: ("panneau2", "t2", "neutre"),
    Etat.DEMARRAGE: ("accent_pale", "accent_texte", "accent"),
    Etat.EN_SURVEILLANCE: ("vert_pale", "vert", "vert"),
    Etat.CAMERA_INDISPONIBLE: ("rouge_pale", "rouge", "rouge"),
}
# Icône et couleur de la carte d'état.
ICONE_ETAT = {
    Etat.ARRETEE: ("pause", "neutre"),
    Etat.DEMARRAGE: ("horloge", "accent"),
    Etat.EN_SURVEILLANCE: ("oeil", "vert"),
    Etat.CAMERA_INDISPONIBLE: ("attention", "rouge"),
}

# Historique : genre d'entrée -> couleur du point.
COULEUR_GENRE = {"alerte": "alerte", "echec": "rouge", "erreur": "rouge", "rafale": "neutre", "info": "vert"}
FILTRES = (("tout", "Tout"), ("alertes", "Alertes"), ("problemes", "Problèmes"),
           ("sans_envoi", "Mouvements sans envoi"))
GENRES_DU_FILTRE = {"tout": None, "alertes": {"alerte"}, "problemes": {"echec", "erreur"},
                    "sans_envoi": {"rafale"}}


# ----------------------------------------------------------------------------------------
# Conversions de saisie et d'affichage (présentation seulement ; les règles sont dans MAIN)
# ----------------------------------------------------------------------------------------


def formater_nombre(valeur: Any) -> str:
    if isinstance(valeur, bool):
        return str(valeur)
    if isinstance(valeur, float):
        return f"{valeur:g}"
    return "" if valeur is None else str(valeur)


def lire_reel(texte: str) -> float:
    """Accepte la virgule décimale ; lève ValueError si le texte n'est pas un nombre."""
    return float(texte.strip().replace(",", "."))


def lire_entier(texte: str) -> int:
    valeur = lire_reel(texte)
    if valeur != int(valeur):
        raise ValueError(texte)
    return int(valeur)


def nom_champ(champ: str) -> str:
    """« masques[2] », « roi.x » ou « masques.1 » désignent le champ « masques » ou « roi »."""
    return re.split(r"[\[.]", champ, maxsplit=1)[0]


def nombre_fr(valeur: float, decimales: int = 1) -> str:
    """Nombre à la française : 18,4 ; 0,5 ; 30."""
    texte = f"{valeur:.{decimales}f}".rstrip("0").rstrip(".") if decimales else f"{valeur:.0f}"
    return texte.replace(".", ",")


def pourcent(fraction: float, decimales: int = 1) -> str:
    return f"{nombre_fr(fraction * 100, decimales)} %"


def heure(horodatage: float, avec_date: bool = False) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S" if avec_date else "%H:%M:%S", time.localtime(horodatage))


def hote(url: str) -> str:
    """Hôte de l'URL de la caméra, sans identifiants : http://u:p@192.168.0.90/image.jpg -> 192.168.0.90."""
    try:
        return urlparse(url).hostname or ""
    except ValueError:
        return ""


def rectangle_normalise(x0: float, y0: float, x1: float, y1: float) -> list[int]:
    """Rectangle [x, y, largeur, hauteur] tenu dans l'image, quel que soit le sens du tracé."""
    gauche, droite = sorted((max(0, min(LARGEUR_IMAGE, x0)), max(0, min(LARGEUR_IMAGE, x1))))
    haut, bas = sorted((max(0, min(HAUTEUR_IMAGE, y0)), max(0, min(HAUTEUR_IMAGE, y1))))
    return [round(gauche), round(haut), round(droite - gauche), round(bas - haut)]


def texte_rectangle(r) -> str:
    x, y, l, h = r
    return f"x {x}, y {y} · {l} × {h}"


# ----------------------------------------------------------------------------------------
# Petits éléments dessinés (Tk n'affiche pas le SVG : les icônes sont tracées sur un Canvas)
# ----------------------------------------------------------------------------------------


def dessiner_icone(canevas: tk.Canvas, nom: str, couleur: str, taille: int = 24, x: float = 0, y: float = 0,
                   epaisseur: float = 2) -> None:
    """Icône au trait, sur une grille de 24 × 24 ramenée à `taille`."""
    k = taille / 24

    def p(*points: float) -> list[float]:
        return [v * k + (x if i % 2 == 0 else y) for i, v in enumerate(points)]

    trait = dict(fill=couleur, width=epaisseur, capstyle="round", joinstyle="round", tags="icone")
    contour = dict(outline=couleur, width=epaisseur, tags="icone")
    fond = canevas.cget("background")
    if nom == "camera":
        canevas.create_rectangle(*p(2, 6, 16, 18), **contour)
        canevas.create_polygon(*p(16, 10, 22, 7, 22, 17, 16, 14), fill="", **contour)
    elif nom == "liste":
        for v in (7, 12, 17):
            canevas.create_line(*p(4, v, 20, v), **trait)
    elif nom == "reglages":
        for v, c in ((6, 9), (12, 15), (18, 7)):
            canevas.create_line(*p(4, v, 20, v), **trait)
            canevas.create_oval(*p(c - 2.5, v - 2.5, c + 2.5, v + 2.5), fill=fond, **contour)
    elif nom == "oeil":
        canevas.create_polygon(*p(2, 12, 7, 6.5, 12, 5, 17, 6.5, 22, 12, 17, 17.5, 12, 19, 7, 17.5), smooth=True,
                               fill="", **contour)
        canevas.create_oval(*p(9, 9, 15, 15), fill=couleur, outline="", tags="icone")
    elif nom == "horloge":
        canevas.create_oval(*p(3, 3, 21, 21), **contour)
        canevas.create_line(*p(12, 12, 12, 7), **trait)
        canevas.create_line(*p(12, 12, 16, 14), **trait)
    elif nom == "cloche":
        canevas.create_polygon(*p(6, 17, 6, 11, 7, 7, 12, 4.5, 17, 7, 18, 11, 18, 17, 20, 19, 4, 19), smooth=True,
                               fill="", **contour)
        canevas.create_line(*p(10, 21.5, 14, 21.5), **trait)
    elif nom == "attention":
        canevas.create_polygon(*p(12, 3, 22, 20, 2, 20), fill="", **contour)
        canevas.create_line(*p(12, 9, 12, 14), **trait)
        canevas.create_oval(*p(11, 16.2, 13, 18.2), fill=couleur, outline="", tags="icone")
    elif nom == "pause":
        canevas.create_oval(*p(3, 3, 21, 21), **contour)
        canevas.create_line(*p(10, 9, 10, 15), **trait)
        canevas.create_line(*p(14, 9, 14, 15), **trait)


def icone(parent: tk.Misc, nom: str, couleur: str, fond: str, taille: int = 24) -> tk.Canvas:
    canevas = tk.Canvas(parent, width=taille, height=taille, highlightthickness=0, borderwidth=0, background=fond)
    dessiner_icone(canevas, nom, couleur, taille, epaisseur=1.6 if taille <= 20 else 2)
    return canevas


def point(parent: tk.Misc, fond: str, couleur: str, taille: int = 8) -> tk.Canvas:
    """Pastille ronde colorée."""
    c = tk.Canvas(parent, width=taille, height=taille, highlightthickness=0, borderwidth=0, background=fond)
    c.create_oval(0, 0, taille - 1, taille - 1, outline="", fill=couleur, tags="point")
    return c


def image_point(racine: tk.Misc, couleur: str, taille: int = 18, rayon: float = 4.5) -> tk.PhotoImage:
    """Petit disque coloré sur fond transparent (pour les lignes de l'historique)."""
    img = tk.PhotoImage(master=racine, width=taille, height=taille)
    centre = (taille - 1) / 2
    for y in range(taille):
        xs = [x for x in range(taille) if (x - centre) ** 2 + (y - centre) ** 2 <= rayon ** 2]
        if xs:
            img.put(couleur, to=(xs[0], y, xs[-1] + 1, y + 1))
    return img


def teindre(widget: tk.Misc, fond: str) -> None:
    """Change le fond d'un cadre Tk et de ses enfants Tk (les widgets ttk gardent leur style)."""
    if isinstance(widget, (tk.Frame, tk.Label, tk.Canvas)):
        widget.configure(background=fond)
    for enfant in widget.winfo_children():
        teindre(enfant, fond)


def filet(parent: tk.Misc) -> ttk.Frame:
    """Séparation de 1 px."""
    return ttk.Frame(parent, style="Filet.TFrame", height=1)


def panneau(parent: tk.Misc, titre: str = "", padding: int = 16) -> tk.Frame:
    """Panneau blanc ; un titre en petites capitales s'il y en a un."""
    c = theme.couleurs(parent)
    cadre = tk.Frame(parent, background=c["panneau"], padx=padding, pady=padding)
    if titre:
        ttk.Label(cadre, text=titre.upper(), style="Panneau.Section.TLabel").pack(anchor="w", pady=(0, 8))
    return cadre


class Puce(tk.Frame):
    """Pastille de la barre du haut : point coloré et texte sur fond pâle."""

    def __init__(self, parent: tk.Misc, avec_point: bool = True) -> None:
        super().__init__(parent, padx=12, pady=5)
        self.point = tk.Canvas(self, width=8, height=8, highlightthickness=0, borderwidth=0)
        self.point.create_oval(0, 0, 7, 7, outline="", tags="point")
        if avec_point:
            self.point.pack(side="left", padx=(0, 8))
        self.texte = tk.Label(self, font=theme.police(parent, "PetitGras"))
        self.texte.pack(side="left")

    def regler(self, texte: str, fond: str, couleur_texte: str, couleur_point: str = "") -> None:
        teindre(self, fond)
        self.texte.config(text=texte, foreground=couleur_texte)
        self.point.itemconfigure("point", fill=couleur_point or couleur_texte)


# ----------------------------------------------------------------------------------------
# Éléments de formulaire
# ----------------------------------------------------------------------------------------


class Champ:
    """Élément de saisie entouré d'un cadre qui devient rouge en cas d'erreur.

    Dessous : le message d'erreur (s'il y en a un), puis une phrase d'aide facultative.
    """

    def __init__(self, parent: tk.Misc, indice: str = "", largeur_texte: int = 460) -> None:
        c = theme.couleurs(parent)
        self._fond = c["panneau"]
        self._rouge = c["rouge"]
        self.conteneur = tk.Frame(parent, background=self._fond)
        self.cadre = tk.Frame(self.conteneur, highlightthickness=2, bd=0, background=self._fond,
                              highlightbackground=self._fond, highlightcolor=self._fond)
        self.cadre.pack(anchor="w")
        self.message = ttk.Label(self.conteneur, style="Panneau.Erreur.TLabel", wraplength=largeur_texte,
                                 justify="left")
        self.indice = ttk.Label(self.conteneur, text=indice, style="Panneau.Discret.TLabel",
                                wraplength=largeur_texte, justify="left")
        if indice:
            self.indice.pack(anchor="w", pady=(2, 0))

    def signaler(self, message: str) -> None:
        self.cadre.config(highlightbackground=self._rouge, highlightcolor=self._rouge)
        ancien = self.message.cget("text")
        self.message.config(text=f"{ancien}\n⚠ {message}" if ancien else f"⚠ {message}")
        self.message.pack(anchor="w", pady=(4, 0), before=self.indice if self.indice.winfo_manager() else None)

    def effacer(self) -> None:
        self.cadre.config(highlightbackground=self._fond, highlightcolor=self._fond)
        self.message.config(text="")
        self.message.pack_forget()

    @property
    def en_erreur(self) -> bool:
        return bool(self.message.cget("text"))


class ListeEditable(tk.Frame):
    """Liste de chaînes avec un champ de saisie et les boutons Ajouter et Retirer."""

    def __init__(self, parent: tk.Misc, largeur: int = 32, vide: str = "",
                 sur_modification: Optional[Callable] = None) -> None:
        c = theme.couleurs(parent)
        super().__init__(parent, background=c["panneau"])
        self._sur_modification = sur_modification
        self.saisie = tk.StringVar()
        haut = tk.Frame(self, background=c["panneau"])
        haut.pack(anchor="w")
        entree = ttk.Entry(haut, textvariable=self.saisie, width=largeur)
        entree.pack(side="left")
        entree.bind("<Return>", lambda _e: self.ajouter())
        ttk.Button(haut, text="Ajouter", command=self.ajouter).pack(side="left", padx=(8, 0))
        self.bouton_retirer = ttk.Button(haut, text="Retirer", command=self.retirer)
        self.bouton_retirer.pack(side="left", padx=(8, 0))
        self.liste = tk.Listbox(self, height=3, width=largeur + 20, exportselection=False, relief="flat",
                                borderwidth=0, highlightthickness=1, highlightbackground=c["bord_saisie"],
                                highlightcolor=c["focus"], activestyle="none", font=theme.police(self, "Corps"))
        self.liste.pack(anchor="w", pady=(8, 0), fill="x")
        self.liste.bind("<<ListboxSelect>>", lambda _e: self._etat_retirer())
        self.vide = ttk.Label(self, text=vide, style="Panneau.Discret.TLabel", wraplength=460, justify="left")
        self._etat_retirer()

    def ajouter(self) -> None:
        texte = self.saisie.get().strip()
        if texte:
            self.liste.insert("end", texte)
            self.saisie.set("")
            self._modifie()

    def retirer(self) -> None:
        for indice in reversed(self.liste.curselection()):
            self.liste.delete(indice)
        self._modifie()

    def valeurs(self) -> list[str]:
        return list(self.liste.get(0, "end"))

    def remplir(self, valeurs: list[str]) -> None:
        self.liste.delete(0, "end")
        for v in valeurs:
            self.liste.insert("end", v)
        self.saisie.set("")
        self._etat_retirer()

    def _etat_retirer(self) -> None:
        self.bouton_retirer.state(["!disabled"] if self.liste.curselection() else ["disabled"])
        if self.liste.size() == 0 and self.vide.cget("text"):
            self.vide.pack(anchor="w", pady=(4, 0))
        else:
            self.vide.pack_forget()

    def _modifie(self) -> None:
        self._etat_retirer()
        if self._sur_modification:
            self._sur_modification()


class CadreDefilant(ttk.Frame):
    """Cadre à barre de défilement verticale ; le contenu se place dans self.interieur."""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.canevas = tk.Canvas(self, highlightthickness=0, borderwidth=0,
                                 background=theme.couleurs(parent)["app"])
        barre = ttk.Scrollbar(self, orient="vertical", command=self.canevas.yview)
        self.interieur = ttk.Frame(self.canevas)
        self._fenetre = self.canevas.create_window((0, 0), window=self.interieur, anchor="nw")
        self.canevas.configure(yscrollcommand=barre.set)
        self.canevas.pack(side="left", fill="both", expand=True)
        barre.pack(side="right", fill="y")
        self.interieur.bind("<Configure>",
                            lambda _e: self.canevas.configure(scrollregion=self.canevas.bbox("all")))
        self.canevas.bind("<Configure>", lambda e: self.canevas.itemconfigure(self._fenetre, width=e.width))
        self.canevas.bind("<Enter>", lambda _e: self._lier_molette(True))
        self.canevas.bind("<Leave>", lambda _e: self._lier_molette(False))

    def _lier_molette(self, lier: bool) -> None:
        if lier:
            self.canevas.bind_all("<MouseWheel>", self._molette)
            self.canevas.bind_all("<Button-4>", lambda _e: self.canevas.yview_scroll(-1, "units"))
            self.canevas.bind_all("<Button-5>", lambda _e: self.canevas.yview_scroll(1, "units"))
        else:
            for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.canevas.unbind_all(sequence)

    def _molette(self, evt: tk.Event) -> None:
        self.canevas.yview_scroll(int(-evt.delta / 120) or (-1 if evt.delta > 0 else 1), "units")


# ----------------------------------------------------------------------------------------
# Image de la caméra et superpositions
# ----------------------------------------------------------------------------------------


def dessiner_superpositions(canevas: tk.Canvas, roi, masques, echelle: float, dx: float = 0, dy: float = 0,
                            tag: str = "superposition") -> None:
    """Zone d'intérêt en bleu ciel, masques hachurés en rouge."""
    c = theme.couleurs(canevas)
    if roi:
        x, y, l, h = (v * echelle for v in roi)
        canevas.create_rectangle(dx + x, dy + y, dx + x + l, dy + y + h, outline=c["zone"], width=2, tags=tag)
    for m in masques:
        x, y, l, h = (v * echelle for v in m)
        canevas.create_rectangle(dx + x, dy + y, dx + x + l, dy + y + h, outline=c["masque"], fill=c["masque"],
                                 stipple="gray25", width=2, tags=tag)


def etiquette_image(canevas: tk.Canvas, x: float, y: float, texte: str, ancre: str = "sw", fond: str = "",
                    couleur: str = "", point_couleur: str = "", tag: str = "hud", borne: float = 0) -> None:
    """Étiquette posée sur l'image (fond plein, texte court), comme « EN DIRECT 14:32:07 »."""
    fond = fond or theme.ECRAN["hud"]
    couleur = couleur or theme.ECRAN["texte_fort"]
    police = theme.police(canevas, "LegendeGras")
    decalage = 16 if point_couleur else 0
    largeur = police.measure(texte) + 20 + decalage
    hauteur = 26
    x0 = x if "w" in ancre else x - largeur
    y0 = y - hauteur if "s" in ancre else y
    if borne and x0 + largeur > borne - 4:                 # ne pas sortir de l'image à droite
        x0 = max(4, borne - 4 - largeur)
    canevas.create_rectangle(x0, y0, x0 + largeur, y0 + hauteur, fill=fond, outline="", tags=tag)
    if point_couleur:
        canevas.create_oval(x0 + 10, y0 + 9, x0 + 18, y0 + 17, fill=point_couleur, outline="", tags=tag)
    canevas.create_text(x0 + 10 + decalage, y0 + hauteur / 2, text=texte, anchor="w", fill=couleur, font=police,
                        tags=tag)


def message_vide(canevas: tk.Canvas, largeur: float, hauteur: float, titre: str, detail: str) -> None:
    canevas.create_text(largeur / 2, hauteur / 2 - 14, text=titre, fill=theme.ECRAN["texte_fort"],
                        font=theme.police(canevas, "Titre2"), tags="vide")
    canevas.create_text(largeur / 2, hauteur / 2 + 14, text=detail, fill=theme.ECRAN["texte"],
                        width=max(100, largeur - 48), justify="center", font=theme.police(canevas, "Petit"),
                        tags="vide")


class EditeurZone(tk.Canvas):
    """Image de la caméra sur laquelle on trace la zone d'intérêt et les masques à la souris.

    Glisser : tracer un rectangle (la zone, ou un masque selon l'outil choisi).
    Clic sur un rectangle : le choisir. Poignées aux coins : l'agrandir ou le réduire.
    Glisser dans un masque choisi : le déplacer. Suppr : effacer le masque choisi.
    Flèches : déplacer le rectangle choisi d'un pixel (Maj : 10 pixels).
    Les coordonnées sont toujours celles de l'image 640 × 480, quelle que soit l'échelle d'affichage.
    """

    def __init__(self, parent: tk.Misc, sur_modification: Callable[[], None],
                 sur_selection: Callable[[], None], echelle: float = ECHELLE_EDITEUR) -> None:
        c = self.c = theme.couleurs(parent)
        self.echelle = echelle
        super().__init__(parent, width=int(LARGEUR_IMAGE * echelle), height=int(HAUTEUR_IMAGE * echelle),
                         background=theme.ECRAN["fond"], highlightthickness=2, highlightbackground=c["app"],
                         highlightcolor=c["focus"], borderwidth=0, takefocus=1, cursor="crosshair")
        self.sur_modification = sur_modification
        self.sur_selection = sur_selection
        self.roi: list[int] = [0, 0, LARGEUR_IMAGE, HAUTEUR_IMAGE]
        self.masques: list[list[int]] = []
        self.selection: Any = "roi"                       # "roi", indice d'un masque, ou None
        self.outil = tk.StringVar(value="zone")           # ce que trace un glisser : "zone" ou "masque"
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._geste: Optional[tuple] = None
        self.bind("<ButtonPress-1>", self._appui)
        self.bind("<B1-Motion>", self._glisser)
        self.bind("<ButtonRelease-1>", self._relache)
        self.bind("<Motion>", self._survol)
        for touche in ("<Delete>", "<BackSpace>"):
            self.bind(touche, lambda _e: self.supprimer_selection())
        self.bind("<Escape>", lambda _e: self._annuler_geste())
        for touche, (dx, dy) in (("Left", (-1, 0)), ("Right", (1, 0)), ("Up", (0, -1)), ("Down", (0, 1))):
            self.bind(f"<{touche}>", lambda _e, d=(dx, dy): self.deplacer_selection(*d))
            self.bind(f"<Shift-{touche}>", lambda _e, d=(dx, dy): self.deplacer_selection(d[0] * 10, d[1] * 10))
        self.redessiner()

    # --- données ------------------------------------------------------------------------

    def definir(self, roi, masques) -> None:
        """Valeurs enregistrées (sans prévenir de modification)."""
        self.roi = [int(v) for v in roi] if roi else [0, 0, LARGEUR_IMAGE, HAUTEUR_IMAGE]
        self.masques = [[int(v) for v in m] for m in masques]
        self.selection = "roi"
        self.redessiner()
        self.sur_selection()

    def afficher_image(self, image: ImagePil.Image) -> None:
        taille = (int(LARGEUR_IMAGE * self.echelle), int(HAUTEUR_IMAGE * self.echelle))
        self._photo = ImageTk.PhotoImage(image.resize(taille))
        self.redessiner()

    def rectangle_choisi(self) -> Optional[list[int]]:
        if self.selection == "roi":
            return self.roi
        if isinstance(self.selection, int) and 0 <= self.selection < len(self.masques):
            return self.masques[self.selection]
        return None

    def remplacer_choisi(self, rect: list[int]) -> None:
        """Nouvelles valeurs pour le rectangle choisi (depuis les champs « valeurs exactes »)."""
        if self.selection == "roi":
            self.roi = list(rect)
        elif isinstance(self.selection, int) and 0 <= self.selection < len(self.masques):
            self.masques[self.selection] = list(rect)
        self.redessiner()

    def choisir(self, selection: Any) -> None:
        self.selection = selection
        self.redessiner()
        self.sur_selection()

    def supprimer_masque(self, indice: int) -> None:
        if 0 <= indice < len(self.masques):
            del self.masques[indice]
            self.selection = "roi"
            self.redessiner()
            self.sur_selection()
            self.sur_modification()

    def supprimer_selection(self) -> None:
        """Suppr : efface le masque choisi ; pour la zone, revient à l'image entière."""
        if isinstance(self.selection, int):
            self.supprimer_masque(self.selection)
        elif self.selection == "roi" and self.roi != [0, 0, LARGEUR_IMAGE, HAUTEUR_IMAGE]:
            self.roi = [0, 0, LARGEUR_IMAGE, HAUTEUR_IMAGE]
            self.redessiner()
            self.sur_selection()
            self.sur_modification()

    def tout_effacer(self) -> None:
        self.roi = [0, 0, LARGEUR_IMAGE, HAUTEUR_IMAGE]
        self.masques = []
        self.selection = "roi"
        self.redessiner()
        self.sur_selection()
        self.sur_modification()

    def deplacer_selection(self, dx: int, dy: int) -> str:
        rect = self.rectangle_choisi()
        if rect is not None:
            x, y, l, h = rect
            x = max(0, min(LARGEUR_IMAGE - l, x + dx))
            y = max(0, min(HAUTEUR_IMAGE - h, y + dy))
            self.remplacer_choisi([x, y, l, h])
            self.sur_selection()
            self.sur_modification()
        return "break"

    # --- géométrie ----------------------------------------------------------------------

    def _vers_image(self, evt: tk.Event) -> tuple[float, float]:
        return (max(0.0, min(LARGEUR_IMAGE, evt.x / self.echelle)),
                max(0.0, min(HAUTEUR_IMAGE, evt.y / self.echelle)))

    @staticmethod
    def _coins(rect) -> list[tuple[float, float]]:
        x, y, l, h = rect
        return [(x, y), (x + l, y), (x, y + h), (x + l, y + h)]

    def _poignee_sous(self, evt: tk.Event) -> Optional[int]:
        rect = self.rectangle_choisi()
        if rect is None:
            return None
        for n, (cx, cy) in enumerate(self._coins(rect)):
            if abs(cx * self.echelle - evt.x) <= RAYON_POIGNEE and abs(cy * self.echelle - evt.y) <= RAYON_POIGNEE:
                return n
        return None

    def _rectangle_sous(self, x: float, y: float) -> Any:
        """Masque sous le point (le dernier tracé d'abord), sinon la zone, sinon None."""
        for n in range(len(self.masques) - 1, -1, -1):
            mx, my, ml, mh = self.masques[n]
            if mx <= x <= mx + ml and my <= y <= my + mh:
                return n
        rx, ry, rl, rh = self.roi
        if rx <= x <= rx + rl and ry <= y <= ry + rh:
            return "roi"
        return None

    # --- souris -------------------------------------------------------------------------

    def _appui(self, evt: tk.Event) -> None:
        self.focus_set()
        x, y = self._vers_image(evt)
        coin = self._poignee_sous(evt)
        if coin is not None:
            self._geste = ("poignee", coin, list(self.rectangle_choisi()))       # type: ignore[arg-type]
            return
        sous = self._rectangle_sous(x, y)
        if isinstance(sous, int):
            self.choisir(sous)
            self._geste = ("deplacer", (x, y), list(self.masques[sous]), False)
            return
        self._geste = ("tracer", (x, y), False)

    def _glisser(self, evt: tk.Event) -> None:
        if not self._geste:
            return
        x, y = self._vers_image(evt)
        genre = self._geste[0]
        if genre == "tracer":
            x0, y0 = self._geste[1]
            self._geste = ("tracer", (x0, y0), True)
            self.redessiner()
            couleur = self.c["zone"] if self.outil.get() == "zone" else self.c["masque"]
            e = self.echelle
            self.create_rectangle(x0 * e, y0 * e, x * e, y * e, outline=couleur, width=2, dash=(6, 4), tags="trace")
            l, h = abs(x - x0), abs(y - y0)
            etiquette_image(self, min(x0, x) * e, max(y0, y) * e + 30, f"{round(l)} × {round(h)} px", "sw",
                            tag="trace")
        elif genre == "poignee":
            coin, rect = self._geste[1], self._geste[2]
            ox, oy = self._coins(rect)[3 - coin]                 # le coin opposé reste en place
            nouveau = rectangle_normalise(ox, oy, x, y)
            if nouveau[2] >= TAILLE_MIN_RECT and nouveau[3] >= TAILLE_MIN_RECT:
                self.remplacer_choisi(nouveau)
                self.sur_selection()
        elif genre == "deplacer":
            (x0, y0), rect = self._geste[1], self._geste[2]
            mx = max(0, min(LARGEUR_IMAGE - rect[2], round(rect[0] + x - x0)))
            my = max(0, min(HAUTEUR_IMAGE - rect[3], round(rect[1] + y - y0)))
            if [mx, my] != rect[:2] or self._geste[3]:
                self._geste = ("deplacer", (x0, y0), rect, True)
                self.remplacer_choisi([mx, my, rect[2], rect[3]])
                self.sur_selection()

    def _relache(self, evt: tk.Event) -> None:
        geste, self._geste = self._geste, None
        if not geste:
            return
        x, y = self._vers_image(evt)
        if geste[0] == "tracer":
            x0, y0 = geste[1]
            rect = rectangle_normalise(x0, y0, x, y)
            if geste[2] and rect[2] >= TAILLE_MIN_RECT and rect[3] >= TAILLE_MIN_RECT:
                if self.outil.get() == "zone":
                    self.roi = rect
                    self.selection = "roi"
                else:
                    self.masques.append(rect)
                    self.selection = len(self.masques) - 1
                self.redessiner()
                self.sur_selection()
                self.sur_modification()
            else:                                               # simple clic : choisir ce qui est dessous
                self.choisir(self._rectangle_sous(x, y))
        elif geste[0] == "poignee" or (geste[0] == "deplacer" and geste[3]):
            self.sur_modification()

    def _annuler_geste(self) -> None:
        self._geste = None
        self.redessiner()

    def _survol(self, evt: tk.Event) -> None:
        if self._geste:
            return
        coin = self._poignee_sous(evt)
        if coin is not None:
            self.configure(cursor=("top_left_corner", "top_right_corner", "bottom_left_corner",
                                   "bottom_right_corner")[coin])
        elif isinstance(self._rectangle_sous(*self._vers_image(evt)), int):
            self.configure(cursor="fleur")
        else:
            self.configure(cursor="crosshair")

    # --- dessin -------------------------------------------------------------------------

    def redessiner(self) -> None:
        e = self.echelle
        largeur, hauteur = LARGEUR_IMAGE * e, HAUTEUR_IMAGE * e
        self.delete("all")
        if self._photo is not None:
            self.create_image(0, 0, image=self._photo, anchor="nw", tags="image")
        else:
            message_vide(self, largeur, hauteur, "Pas encore d'image",
                         "Vous pouvez déjà tracer : l'image de la caméra viendra dessous dès que la "
                         "surveillance tourne.")
        dessiner_superpositions(self, None, self.masques, e)
        x, y, l, h = (v * e for v in self.roi)
        choisi = self.selection == "roi"
        self.create_rectangle(x, y, x + l, y + h, outline=self.c["zone"], width=2,
                              dash=(6, 4) if choisi else (), tags="superposition")
        rect = self.rectangle_choisi()
        if rect is not None:
            couleur = self.c["zone"] if choisi else self.c["masque"]
            for cx, cy in self._coins(rect):
                self.create_rectangle(cx * e - 5, cy * e - 5, cx * e + 5, cy * e + 5, fill=theme.ECRAN["poignee"],
                                      outline=couleur, width=2, tags="poignee")
            nom = "Zone" if choisi else f"Masque {self.selection + 1}"
            rx, ry, rl, rh = rect
            bas = min(hauteur - 4, (ry + rh) * e + 30) if (ry + rh) * e + 34 < hauteur else (ry + rh) * e - 8
            etiquette_image(self, max(4, rx * e), bas, f"{nom} : x {rx}, y {ry} · {rl} × {rh} px", "sw",
                            borne=largeur)


def legende_zone(parent: tk.Misc, fond: str) -> tk.Frame:
    """« ▭ Zone surveillée   ▨ Masque (ignoré) »."""
    c = theme.couleurs(parent)
    ligne = tk.Frame(parent, background=fond)
    for texte, couleur, hachure in (("Zone surveillée", c["zone"], False), ("Masque (ignoré)", c["masque"], True)):
        ech = tk.Canvas(ligne, width=18, height=14, highlightthickness=0, borderwidth=0, background=fond)
        ech.create_rectangle(2, 2, 16, 12, outline=couleur, width=2, fill=couleur if hachure else "",
                             stipple="gray50" if hachure else "")
        ech.pack(side="left", padx=(0, 6))
        tk.Label(ligne, text=texte, background=fond, foreground=c["t2"],
                 font=theme.police(parent, "Petit")).pack(side="left", padx=(0, 20))
    return ligne


# ----------------------------------------------------------------------------------------
# Page Réglages (CU1, EF6)
# ----------------------------------------------------------------------------------------


class PageReglages(ttk.Frame):
    """Sections à gauche, contenu au centre, Annuler et Enregistrer en bas à droite."""

    def __init__(self, parent: tk.Misc, coordinateur: IControle,
                 sur_enregistrement: Optional[Callable[[ConfigAffichable], None]] = None,
                 sur_modification: Optional[Callable[[bool], None]] = None) -> None:
        super().__init__(parent)
        self.coordinateur = coordinateur
        self.sur_enregistrement = sur_enregistrement
        self.sur_modification = sur_modification
        self.c = theme.couleurs(parent)
        self.champs: dict[str, Champ] = {}
        self.vars: dict[str, tk.Variable] = {}
        self.saisies: dict[str, ttk.Widget] = {}
        self.mentions: dict[str, ttk.Label] = {}
        self.secrets_definis: dict[str, bool] = {}
        self._erreurs_generales: list[str] = []
        self._instantane: Optional[dict] = None
        self._chargement = False
        self._verif_prevue = False
        self._synchro = False
        self.modifie = False
        self.section_active = tk.StringVar(value="camera")

        # Colonne des sections.
        nav = ttk.Frame(self, padding=(24, 24, 0, 0), width=200)
        nav.grid(row=0, column=0, sticky="nsw")
        self.elements_nav: dict[str, tk.Frame] = {}
        self.marques_erreur: dict[str, tk.Canvas] = {}
        for cle, titre in SECTIONS:
            self._element_nav(nav, cle, titre)

        # Contenu des sections, une seule visible à la fois.
        self.contenu = ttk.Frame(self, padding=(24, 24, 24, 0))
        self.contenu.grid(row=0, column=1, sticky="nsew")
        self.contenu.columnconfigure(0, weight=1)
        self.contenu.rowconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self.sections: dict[str, tk.Misc] = {
            "camera": self._section_camera(),
            "zone": self._section_zone(),
            "alertes": self._section_alertes(),
            "fins": self._section_fins(),
        }

        # Barre du bas.
        filet(self).grid(row=1, column=0, columnspan=2, sticky="we", pady=(12, 0))
        bas = ttk.Frame(self, padding=(24, 12))
        bas.grid(row=2, column=0, columnspan=2, sticky="we")
        self.bouton_enregistrer = ttk.Button(bas, text="Enregistrer", style="Primaire.TButton",
                                             command=self.enregistrer)
        self.bouton_enregistrer.pack(side="right")
        self.bouton_annuler = ttk.Button(bas, text="Annuler", style="Secondaire.TButton", command=self.annuler)
        self.bouton_annuler.pack(side="right", padx=8)
        self.indicateur = ttk.Label(bas, text="", style="Modifie.TLabel")
        self.indicateur.pack(side="right", padx=8)
        self.retour = ttk.Label(bas, wraplength=560, justify="left", style="TLabel")
        self.retour.pack(side="left")

        for var in self._toutes_les_variables():
            var.trace_add("write", lambda *_: self._prevoir_verification())
        self.afficher_section("camera")
        self.charger()

    # --- navigation entre sections ------------------------------------------------------

    def _element_nav(self, parent: tk.Misc, cle: str, titre: str) -> None:
        c = self.c
        el = tk.Frame(parent, background=c["app"], padx=12, pady=10, takefocus=1, cursor="hand2",
                      highlightthickness=2, highlightbackground=c["app"], highlightcolor=c["focus"])
        el.pack(fill="x", pady=(0, 2))
        etiquette = tk.Label(el, text=titre, background=c["app"], foreground=c["t2"], anchor="w", width=15,
                             font=theme.police(self, "Corps"))
        etiquette.pack(side="left")
        marque = icone(el, "attention", c["rouge"], c["app"], 16)
        self.marques_erreur[cle] = marque
        for w in (el, etiquette, marque):
            w.bind("<Button-1>", lambda _e, k=cle: self.afficher_section(k))
        el.bind("<Return>", lambda _e, k=cle: self.afficher_section(k))
        el.bind("<space>", lambda _e, k=cle: self.afficher_section(k))
        el.etiquette = etiquette                         # type: ignore[attr-defined]
        self.elements_nav[cle] = el

    def afficher_section(self, cle: str) -> None:
        c = self.c
        self.section_active.set(cle)
        for k, el in self.elements_nav.items():
            actif = k == cle
            fond = c["sel"] if actif else c["app"]
            teindre(el, fond)
            el.configure(highlightbackground=fond)
            el.etiquette.configure(foreground=c["t1"] if actif else c["t2"],     # type: ignore[attr-defined]
                                   font=theme.police(self, "CorpsGras" if actif else "Corps"))
            self.marques_erreur[k].delete("icone")
            dessiner_icone(self.marques_erreur[k], "attention", c["rouge"], 16, epaisseur=1.6)
        for k, section in self.sections.items():
            if k == cle:
                section.grid(row=0, column=0, sticky="nsew")
            else:
                section.grid_remove()
        self._marquer_erreurs()

    def sections_en_erreur(self) -> set[str]:
        return {SECTION_DU_CHAMP.get(cle, "camera") for cle, champ in self.champs.items() if champ.en_erreur}

    def _marquer_erreurs(self) -> None:
        en_erreur = self.sections_en_erreur()
        for cle, marque in self.marques_erreur.items():
            if cle in en_erreur:
                marque.pack(side="right")
            else:
                marque.pack_forget()

    # --- construction des sections ------------------------------------------------------

    def _page_section(self, titre: str, intro: str, defilante: bool = True) -> tuple[tk.Misc, ttk.Frame]:
        """Titre et phrase d'introduction ; renvoie (cadre de la section, endroit où placer le contenu)."""
        if defilante:
            cadre = CadreDefilant(self.contenu)
            interieur = cadre.interieur
        else:
            cadre = interieur = ttk.Frame(self.contenu)
        tete = ttk.Frame(interieur, padding=(0, 0, 16, 0))
        tete.pack(fill="x")
        ttk.Label(tete, text=titre, style="Titre.TLabel").pack(anchor="w")
        ttk.Label(tete, text=intro, style="Aide.TLabel", wraplength=720, justify="left").pack(anchor="w",
                                                                                            pady=(4, 16))
        return cadre, interieur

    def _formulaire(self, parent: tk.Misc, titre: str = "") -> tk.Frame:
        """Panneau blanc avec une grille étiquette / champ."""
        p = panneau(parent, titre)
        p.pack(fill="x", pady=(0, 16), padx=(0, 16))
        grille = tk.Frame(p, background=self.c["panneau"])
        grille.pack(fill="x")
        grille.columnconfigure(0, minsize=240)
        grille.columnconfigure(1, weight=1)
        return grille

    def _ligne(self, grille: tk.Frame, ligne: int, etiquette: str, cle: str, precision: str = "",
               indice: str = "") -> Champ:
        bloc = tk.Frame(grille, background=self.c["panneau"])
        bloc.grid(row=ligne, column=0, sticky="nw", padx=(0, 16), pady=8)
        ttk.Label(bloc, text=etiquette, style="Panneau.TLabel", wraplength=230, justify="left").pack(anchor="w")
        if precision:
            ttk.Label(bloc, text=precision, style="Panneau.Discret.TLabel", wraplength=230,
                      justify="left").pack(anchor="w")
        champ = Champ(grille, indice)
        champ.conteneur.grid(row=ligne, column=1, sticky="we", pady=8)
        self.champs[cle] = champ
        return champ

    def _texte(self, grille, ligne, etiquette, cle, largeur=40, masque=False, precision="", indice="") -> Champ:
        champ = self._ligne(grille, ligne, etiquette, cle, precision, indice)
        var = self.vars[cle] = tk.StringVar()
        entree = ttk.Entry(champ.cadre, textvariable=var, width=largeur, show="•" if masque else "")
        entree.pack(side="left")
        self.saisies[cle] = entree
        var.trace_add("write", lambda *_: champ.en_erreur and self._effacer_champ(champ))
        return champ

    def _nombre(self, grille, ligne, etiquette, cle, mini, maxi, pas, largeur=8, unite="", precision="",
                indice="") -> Champ:
        champ = self._ligne(grille, ligne, etiquette, cle, precision, indice)
        var = self.vars[cle] = tk.StringVar()
        spin = ttk.Spinbox(champ.cadre, from_=mini, to=maxi, increment=pas, width=largeur, textvariable=var)
        spin.pack(side="left")
        self.saisies[cle] = spin
        if unite:
            ttk.Label(champ.cadre, text=unite, style="Panneau.Aide.TLabel").pack(side="left", padx=(8, 0))
        var.trace_add("write", lambda *_: champ.en_erreur and self._effacer_champ(champ))
        return champ

    def _secret(self, grille, ligne, etiquette, cle, indice="") -> Champ:
        champ = self._texte(grille, ligne, etiquette, cle, largeur=36, masque=CHAMPS_SECRETS[cle], indice=indice)
        mention = ttk.Label(champ.conteneur, style="Panneau.Mention.TLabel")
        mention.pack(anchor="w", pady=(2, 0), after=champ.cadre)
        self.mentions[cle] = mention
        return champ

    def _liste_choix(self, grille, ligne, etiquette, cle, valeurs, largeur=12, indice="") -> Champ:
        champ = self._ligne(grille, ligne, etiquette, cle, indice=indice)
        var = self.vars[cle] = tk.StringVar()
        boite = ttk.Combobox(champ.cadre, textvariable=var, values=list(valeurs), state="readonly", width=largeur)
        boite.pack(side="left")
        self.saisies[cle] = boite
        return champ

    def _effacer_champ(self, champ: Champ) -> None:
        champ.effacer()
        self._marquer_erreurs()

    def _section_camera(self) -> tk.Misc:
        cadre, ici = self._page_section("La caméra", "L'adresse de la photo JPEG, et l'utilisateur et le mot de "
                                                     "passe si la caméra en demande.")
        g = self._formulaire(ici)
        self._texte(g, 0, "URL de la caméra", "url_camera", largeur=52,
                    indice="Par exemple http://192.168.0.90/image.jpg")
        self._liste_choix(g, 1, "Authentification", "camera_authentification", AUTHENTIFICATIONS.values())
        self._secret(g, 2, "Utilisateur", "camera_utilisateur")
        self._secret(g, 3, "Mot de passe", "camera_mot_de_passe")
        self.vars["camera_authentification"].trace_add("write", lambda *_: self._etat_authentification())
        self._nombre(g, 4, "Intervalle entre deux images", "intervalle_s", 0.5, 1.0, 0.1, unite="s",
                     indice="Entre 0,5 et 1 s, donc une ou deux images par seconde.")
        return cadre

    def _section_zone(self) -> tk.Misc:
        c = self.c
        cadre, ici = self._page_section(
            "Où regarder ?", "Glissez sur l'image pour tracer la zone à surveiller. Les masques cachent ce qui "
                             "bouge sans intérêt, comme l'horloge incrustée par la caméra.", defilante=True)
        corps = ttk.Frame(ici)
        corps.pack(fill="x", anchor="w")
        gauche = ttk.Frame(corps)
        gauche.grid(row=0, column=0, sticky="nw")
        droite = ttk.Frame(corps, padding=(16, 0, 16, 0))
        droite.grid(row=0, column=1, sticky="nw")

        self.editeur = EditeurZone(gauche, sur_modification=self._zone_modifiee,
                                   sur_selection=self._selection_changee)
        outils = ttk.Frame(gauche)
        outils.pack(fill="x", pady=(0, 12))
        ttk.Radiobutton(outils, text="Tracer la zone", value="zone", variable=self.editeur.outil,
                        style="Outil.Toolbutton").pack(side="left")
        ttk.Radiobutton(outils, text="Ajouter un masque", value="masque", variable=self.editeur.outil,
                        style="Outil.Toolbutton").pack(side="left", padx=8)
        ttk.Button(outils, text="Tout effacer", style="Discret.TButton",
                   command=self.editeur.tout_effacer).pack(side="right")
        self.editeur.pack(anchor="w")
        legende_zone(gauche, c["app"]).pack(anchor="w", pady=(10, 12))
        aide = tk.Frame(gauche, background=c["panneau"], padx=16, pady=12)
        aide.pack(fill="x")
        for n, (gras, texte) in enumerate((("Glisser", " : tracer un rectangle"),
                                           ("Clic", " sur un rectangle : le choisir"),
                                           ("Poignées", " : l'agrandir ou le réduire"),
                                           ("Suppr", " ou ✕ : effacer le masque choisi"))):
            case = tk.Frame(aide, background=c["panneau"])
            case.grid(row=n // 2, column=n % 2, sticky="w", padx=(0, 32), pady=2)
            tk.Label(case, text=gras, background=c["panneau"], foreground=c["t1"],
                     font=theme.police(self, "PetitGras")).pack(side="left")
            tk.Label(case, text=texte, background=c["panneau"], foreground=c["t2"],
                     font=theme.police(self, "Petit")).pack(side="left")

        # Sensibilité.
        p = panneau(droite, "Sensibilité", padding=14)
        p.pack(fill="x", pady=(0, 12))
        ttk.Label(p, text="Alerte quand une part de la zone plus grande que ceci change :",
                  style="Panneau.TLabel", wraplength=LARGEUR_COLONNE, justify="left").pack(anchor="w", pady=(0, 6))
        champ = Champ(p, largeur_texte=LARGEUR_COLONNE)
        self.champs["seuil_fraction"] = champ
        champ.conteneur.pack(fill="x")
        var = self.vars["seuil_fraction"] = tk.StringVar()
        spin = ttk.Spinbox(champ.cadre, from_=0, to=100, increment=0.5, width=5, textvariable=var)
        spin.pack(side="left")
        self.saisies["seuil_fraction"] = spin
        ttk.Label(champ.cadre, text="%", style="Panneau.Fort.TLabel").pack(side="left", padx=(8, 0))
        var.trace_add("write", lambda *_: champ.en_erreur and self._effacer_champ(champ))
        self.var_curseur = tk.DoubleVar(value=2.0)
        self.curseur = ttk.Scale(p, from_=0.5, to=20, orient="horizontal", variable=self.var_curseur,
                                 command=self._curseur_bouge, length=LARGEUR_COLONNE)
        self.curseur.pack(fill="x", pady=(10, 4))
        bornes = tk.Frame(p, background=c["panneau"])
        bornes.pack(fill="x")
        ttk.Label(bornes, text="Très sensible", style="Panneau.Discret.TLabel").pack(side="left")
        ttk.Label(bornes, text="Peu sensible", style="Panneau.Discret.TLabel").pack(side="right")
        ttk.Label(p, text="Plus le nombre est petit, plus l'alerte part facilement.", style="Panneau.Aide.TLabel",
                  wraplength=LARGEUR_COLONNE, justify="left").pack(anchor="w", pady=(8, 0))
        var.trace_add("write", lambda *_: self._seuil_saisi())

        # Masques.
        p = panneau(droite, "Masques", padding=14)
        p.pack(fill="x", pady=(0, 12))
        champ = Champ(p, largeur_texte=LARGEUR_COLONNE)
        self.champs["masques"] = champ
        champ.conteneur.pack(fill="x")
        self.liste_masques = tk.Frame(champ.cadre, background=c["panneau"])
        self.liste_masques.pack(fill="x")
        self.compte_masques = ttk.Label(p, style="Panneau.Discret.TLabel", wraplength=LARGEUR_COLONNE, justify="left")
        self.compte_masques.pack(anchor="w", pady=(4, 0))

        # Valeurs exactes du rectangle choisi.
        p = panneau(droite, "Valeurs exactes", padding=14)
        p.pack(fill="x")
        self.titre_valeurs = ttk.Label(p, style="Panneau.Fort.TLabel")
        self.titre_valeurs.pack(anchor="w", pady=(0, 6))
        champ = Champ(p, indice="Pour ceux qui préfèrent taper les pixels.", largeur_texte=LARGEUR_COLONNE)
        self.champs["roi"] = champ
        champ.conteneur.pack(fill="x")
        self.vars_roi = [tk.StringVar() for _ in range(4)]
        self.vars_masque = [tk.StringVar() for _ in range(4)]
        self.spins_valeurs: list[ttk.Spinbox] = []
        for n, (nom, maxi) in enumerate(zip(("x", "y", "largeur", "hauteur"),
                                            (LARGEUR_IMAGE, HAUTEUR_IMAGE, LARGEUR_IMAGE, HAUTEUR_IMAGE))):
            ttk.Label(champ.cadre, text=nom, style="Panneau.Discret.TLabel").grid(row=0, column=n, sticky="w",
                                                                                 padx=(0, 8))
            spin = ttk.Spinbox(champ.cadre, from_=0, to=maxi, increment=1, width=5, textvariable=self.vars_roi[n])
            spin.grid(row=1, column=n, sticky="w", padx=(0, 8))
            self.spins_valeurs.append(spin)
        for var in self.vars_roi:
            var.trace_add("write", lambda *_: self._valeurs_saisies("roi"))
            var.trace_add("write", lambda *_, ch=champ: ch.en_erreur and self._effacer_champ(ch))
        for var in self.vars_masque:
            var.trace_add("write", lambda *_: self._valeurs_saisies("masque"))
        return cadre

    def _section_alertes(self) -> tk.Misc:
        cadre, ici = self._page_section("Qui prévenir ?", "Les numéros et adresses à prévenir, et les comptes "
                                                          "qui envoient les messages.")
        g = self._formulaire(ici)
        champ = self._ligne(g, 0, "Mode d'envoi", "mode_alerte",
                            indice="Essai : rien ne part, tout reste dans l'historique. Twilio : les SMS et "
                                   "courriels partent pour de vrai.")
        var = self.vars["mode_alerte"] = tk.StringVar()
        ttk.Radiobutton(champ.cadre, text="Essai", value="factice", variable=var,
                        style="Panneau.TRadiobutton").pack(side="left")
        ttk.Radiobutton(champ.cadre, text="Twilio", value="twilio", variable=var,
                        style="Panneau.TRadiobutton").pack(side="left", padx=24)
        champ = self._ligne(g, 1, "Canaux", "canaux")
        self.var_sms, self.var_courriel = tk.BooleanVar(), tk.BooleanVar()
        ttk.Checkbutton(champ.cadre, text="SMS", variable=self.var_sms,
                        style="Panneau.TCheckbutton").pack(side="left")
        ttk.Checkbutton(champ.cadre, text="Courriel", variable=self.var_courriel,
                        style="Panneau.TCheckbutton").pack(side="left", padx=24)
        champ = self._ligne(g, 2, "Destinataires SMS", "destinataires_sms",
                            precision="avec + et l'indicatif, comme +14185551234")
        self.liste_sms = ListeEditable(champ.cadre, largeur=24, sur_modification=self._prevoir_verification,
                                       vide="Aucun numéro pour l'instant. Tapez-en un, puis cliquez sur Ajouter.")
        self.liste_sms.pack(anchor="w", fill="x")
        champ = self._ligne(g, 3, "Destinataires courriel", "destinataires_courriel")
        self.liste_courriel = ListeEditable(champ.cadre, largeur=32, sur_modification=self._prevoir_verification,
                                            vide="Aucune adresse pour l'instant. Tapez-en une, puis cliquez "
                                                 "sur Ajouter.")
        self.liste_courriel.pack(anchor="w", fill="x")

        g = self._formulaire(ici, "Comptes d'envoi")
        ttk.Label(g, text="Les clés ne sont jamais réaffichées après l'enregistrement.",
                  style="Panneau.Aide.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._secret(g, 1, "Identifiant du compte Twilio", "twilio_identifiant_compte", indice="Commence par AC.")
        self._secret(g, 2, "Identifiant de la clé Twilio", "twilio_cle_sid", indice="Commence par SK.")
        self._secret(g, 3, "Clé secrète Twilio", "twilio_cle_secret")
        self._secret(g, 4, "Numéro expéditeur Twilio", "twilio_numero_expediteur")
        self._secret(g, 5, "Clé d'API SendGrid", "sendgrid_cle_api")
        self._secret(g, 6, "Adresse d'expédition des courriels", "courriel_expediteur")
        return cadre

    def _section_fins(self) -> tk.Misc:
        cadre, ici = self._page_section("Réglages fins", "Réglés pendant les essais en labo. À changer seulement "
                                                         "si vous savez pourquoi.")
        g = self._formulaire(ici)
        self._nombre(g, 0, "Seuil par pixel", "seuil_pixel", 0, 255, 1, precision="de 0 à 255")
        self._nombre(g, 1, "Seuil de changement global", "seuil_global", 0, 100, 1, unite="%",
                     precision="en % de la zone",
                     indice="Au-delà, on considère que toute l'image a changé (lumière, caméra bougée).")
        self._nombre(g, 2, "Persistance", "persistance_n", 1, 100, 1, unite="images",
                     indice="Nombre d'images de suite où le mouvement doit être vu.")
        self._nombre(g, 3, "Délai entre deux alertes", "anti_rafale_s", 0, 3600, 1, unite="s",
                     indice="Évite d'envoyer dix SMS pour la même personne.")
        self._nombre(g, 4, "Coefficient de moyenne glissante α", "alpha", 0, 1, 0.01,
                     indice="Une valeur au-dessus de 0, et 1 au plus.")
        self._nombre(g, 5, "Délai maximal de la requête caméra", "delai_http_s", 0, 10, 0.1, unite="s",
                     indice="Il doit rester sous l'intervalle entre deux images.")
        self._liste_choix(g, 6, "Moteur de calcul", "moteur", MOTEURS,
                          indice="Prend effet au prochain démarrage. Avec « auto », on prend la carte graphique "
                                 "(numba) si elle est là, sinon le processeur (numpy).")
        return cadre

    # --- zone, masques et sensibilité -----------------------------------------------------

    def _curseur_bouge(self, _valeur: str) -> None:
        if self._synchro:
            return
        valeur = round(self.var_curseur.get() * 2) / 2               # pas de 0,5 %
        self._synchro = True
        try:
            self.vars["seuil_fraction"].set(formater_nombre(valeur))
        finally:
            self._synchro = False

    def _seuil_saisi(self) -> None:
        if self._synchro:
            return
        try:
            valeur = lire_reel(self.vars["seuil_fraction"].get())
        except ValueError:
            return
        self._synchro = True
        try:
            self.var_curseur.set(max(0.5, min(20.0, valeur)))
        finally:
            self._synchro = False

    def _zone_modifiee(self) -> None:
        """L'éditeur a changé la zone ou un masque : on recopie dans les champs, puis on vérifie."""
        self._recopier_roi()
        self.champs["masques"].effacer()
        self._marquer_erreurs()
        self._rafraichir_masques()
        self._prevoir_verification()

    def _recopier_roi(self) -> None:
        if [v.get() for v in self.vars_roi] != [str(v) for v in self.editeur.roi]:
            self._synchro = True
            try:
                for var, valeur in zip(self.vars_roi, self.editeur.roi):
                    var.set(str(valeur))
            finally:
                self._synchro = False

    def _selection_changee(self) -> None:
        """Les champs « valeurs exactes » suivent le rectangle choisi sur l'image."""
        if not hasattr(self, "spins_valeurs"):
            return
        e = self.editeur
        if isinstance(e.selection, int) and 0 <= e.selection < len(e.masques):
            variables = self.vars_masque
            self.titre_valeurs.config(text=f"Masque {e.selection + 1}")
            self._synchro = True
            try:
                for var, valeur in zip(self.vars_masque, e.masques[e.selection]):
                    var.set(str(valeur))
            finally:
                self._synchro = False
        else:
            variables = self.vars_roi
            self.titre_valeurs.config(text="Zone surveillée")
            self._recopier_roi()
        for spin, var in zip(self.spins_valeurs, variables):
            spin.configure(textvariable=var)
        self._rafraichir_masques()

    def _valeurs_saisies(self, quoi: str) -> None:
        """Saisie au clavier d'une valeur exacte : on met à jour le rectangle sur l'image."""
        if self._synchro or self._chargement:
            return
        variables = self.vars_roi if quoi == "roi" else self.vars_masque
        try:
            rect = [lire_entier(v.get()) for v in variables]
        except ValueError:
            return
        if quoi == "roi":
            self.editeur.roi = rect
            self.editeur.redessiner()
        elif isinstance(self.editeur.selection, int):
            self.editeur.remplacer_choisi(rect)
            self._rafraichir_masques()
            self._prevoir_verification()

    def _rafraichir_masques(self) -> None:
        c = self.c
        for enfant in self.liste_masques.winfo_children():
            enfant.destroy()
        masques = self.editeur.masques
        for n, m in enumerate(masques):
            choisi = self.editeur.selection == n
            fond = c["panneau"]
            ligne = tk.Frame(self.liste_masques, background=fond, padx=8, pady=4, cursor="hand2")
            ligne.pack(fill="x", pady=(0, 2))
            ech = tk.Canvas(ligne, width=14, height=12, highlightthickness=0, borderwidth=0, background=fond)
            ech.create_rectangle(1, 1, 13, 11, outline=c["masque"], width=2, fill=c["masque"], stipple="gray50")
            ech.pack(side="left", padx=(0, 8))
            texte = tk.Label(ligne, text=f"{n + 1}.  {texte_rectangle(m)}", background=fond,
                             foreground=c["accent_texte"] if choisi else c["t1"],
                             font=theme.police(self, "MonoGras" if choisi else "Mono"))
            texte.pack(side="left")
            ttk.Button(ligne, text="✕", style="Panneau.Lien.TButton", width=2,
                       command=lambda k=n: self.editeur.supprimer_masque(k)).pack(side="right")
            for w in (ligne, ech, texte):
                w.bind("<Button-1>", lambda _e, k=n: self.editeur.choisir(k))
        if masques:
            self.compte_masques.config(text="Cliquez sur un masque pour le choisir.")
        else:
            self.compte_masques.config(text="Aucun masque. Choisissez « Ajouter un masque », puis glissez sur "
                                            "l'image.")

    def _etat_authentification(self) -> None:
        sans = self.vars["camera_authentification"].get() == "aucune"
        for cle in ("camera_utilisateur", "camera_mot_de_passe"):
            self.saisies[cle].state(["disabled"] if sans else ["!disabled"])

    # --- suivi des modifications ------------------------------------------------------------

    def _toutes_les_variables(self) -> list[tk.Variable]:
        return list(self.vars.values()) + list(self.vars_roi) + [self.var_sms, self.var_courriel]

    def _prevoir_verification(self) -> None:
        if not self._chargement and not self._verif_prevue:
            self._verif_prevue = True
            self.after_idle(self._verifier_modifications)

    def _verifier_modifications(self) -> None:
        self._verif_prevue = False
        valeurs, _ = self.valeurs()
        self._signaler_modification(valeurs != self._instantane)

    def _signaler_modification(self, modifie: bool) -> None:
        self.modifie = modifie
        self.bouton_annuler.state(["!disabled"] if modifie else ["disabled"])
        self.indicateur.config(text="Pas encore enregistré" if modifie else "")
        if modifie and self.retour.cget("text").startswith("C'est"):
            self.retour.config(text="")
        if self.sur_modification:
            self.sur_modification(modifie)

    # --- chargement et enregistrement -------------------------------------------------------

    def annuler(self) -> None:
        self.charger()
        self.retour.config(text="C'est annulé : les valeurs enregistrées sont revenues.", style="TLabel")

    def charger(self) -> None:
        """Recharge les valeurs enregistrées (bouton Annuler)."""
        config = self.coordinateur.lire_config()
        p = config.parametres
        self.secrets_definis = dict(config.secrets_definis)
        self._chargement = True
        try:
            self.retour.config(text="")
            self.vars["url_camera"].set(p.get("url_camera", ""))
            auth = str(p.get("camera_authentification", "aucune")).lower()
            self.vars["camera_authentification"].set(AUTHENTIFICATIONS.get(auth, "aucune"))
            self.vars["intervalle_s"].set(formater_nombre(p.get("intervalle_s", "")))
            for cle in ("seuil_fraction", "seuil_global"):
                valeur = p.get(cle)
                self.vars[cle].set(formater_nombre(round(valeur * 100, 4)) if isinstance(valeur, (int, float))
                                   else "")
            for cle in ("seuil_pixel", "persistance_n", "anti_rafale_s", "alpha", "delai_http_s"):
                self.vars[cle].set(formater_nombre(p.get(cle, "")))
            self.vars["moteur"].set(p.get("moteur", "auto"))
            self.vars["mode_alerte"].set(p.get("mode_alerte", "factice"))
            canaux = p.get("canaux", [])
            self.var_sms.set("sms" in canaux)
            self.var_courriel.set("courriel" in canaux)
            self.liste_sms.remplir(config.destinataires.get("sms", []))
            self.liste_courriel.remplir(config.destinataires.get("courriel", []))

            for cle in CHAMPS_SECRETS:
                # Un champ non secret (numéro, adresse d'expédition) peut figurer dans les paramètres.
                self.vars[cle].set("" if CHAMPS_SECRETS[cle] else str(p.get(cle, "")))
                defini = self.secrets_definis.get(cle, False)
                self.mentions[cle].config(text=MENTION_SECRET_DEFINI if defini else MENTION_SECRET_ABSENT)

            roi = p.get("roi") or [0, 0, LARGEUR_IMAGE, HAUTEUR_IMAGE]
            for var, valeur in zip(self.vars_roi, roi):
                var.set(formater_nombre(valeur))
            self.editeur.definir(roi, p.get("masques", []))
        finally:
            self._chargement = False
        self._seuil_saisi()
        self.effacer_erreurs()
        self._etat_authentification()
        self._rafraichir_masques()
        self._instantane = self.valeurs()[0]
        self._signaler_modification(False)

    def valeurs(self) -> tuple[dict[str, Any], list[ErreurChamp]]:
        """Valeurs du formulaire et erreurs de saisie (texte qui n'est pas un nombre).

        Les secrets laissés vides ne sont pas transmis : la valeur enregistrée est conservée.
        """
        valeurs: dict[str, Any] = {}
        erreurs: list[ErreurChamp] = []

        def nombre(cle: str, lecteur: Callable[[str], Any], facteur: float = 1.0) -> None:
            texte = self.vars[cle].get()
            try:
                valeur = lecteur(texte)
            except ValueError:
                message = "Il faut un nombre entier." if lecteur is lire_entier else "Il faut un nombre."
                erreurs.append(ErreurChamp(cle, message))
                return
            valeurs[cle] = round(valeur * facteur, 6) if facteur != 1.0 else valeur

        valeurs["url_camera"] = self.vars["url_camera"].get().strip()
        affiche = self.vars["camera_authentification"].get()
        valeurs["camera_authentification"] = next((k for k, v in AUTHENTIFICATIONS.items() if v == affiche),
                                                  "aucune")
        nombre("intervalle_s", lire_reel)
        nombre("seuil_fraction", lire_reel, 0.01)
        nombre("seuil_global", lire_reel, 0.01)
        nombre("seuil_pixel", lire_entier)
        nombre("persistance_n", lire_entier)
        nombre("anti_rafale_s", lire_reel)
        nombre("alpha", lire_reel)
        nombre("delai_http_s", lire_reel)
        valeurs["moteur"] = self.vars["moteur"].get()
        valeurs["mode_alerte"] = self.vars["mode_alerte"].get()
        valeurs["canaux"] = [c for c, v in (("sms", self.var_sms), ("courriel", self.var_courriel)) if v.get()]
        valeurs["destinataires_sms"] = self.liste_sms.valeurs()
        valeurs["destinataires_courriel"] = self.liste_courriel.valeurs()

        try:
            valeurs["roi"] = [lire_entier(v.get()) for v in self.vars_roi]
        except ValueError:
            erreurs.append(ErreurChamp("roi", "Il faut quatre nombres entiers, en pixels."))
        valeurs["masques"] = [list(r) for r in self.editeur.masques]

        for cle in CHAMPS_SECRETS:
            texte = self.vars[cle].get().strip()
            if texte:
                valeurs[cle] = texte
        return valeurs, erreurs

    def enregistrer(self) -> list[ErreurChamp]:
        """Transmet les valeurs à MAIN ; affiche les erreurs par champ ou la confirmation."""
        self.effacer_erreurs()
        valeurs, erreurs = self.valeurs()
        if not erreurs:
            erreurs = self.coordinateur.appliquer_config(valeurs)
        if erreurs:
            self.afficher_erreurs(erreurs)
            n = len({nom_champ(e.champ) for e in erreurs})
            noms = [titre for cle, titre in SECTIONS if cle in self.sections_en_erreur()]
            ou = " et ".join([", ".join(noms[:-1]), noms[-1]] if len(noms) > 1 else noms)
            resume = ("1 champ à revoir" if n == 1 else f"{n} champs à revoir") + (f", dans {ou}" if ou else "") + \
                ". Rien n'est enregistré pour l'instant."
            self.retour.config(text="\n".join([resume] + self._erreurs_generales), style="Erreur.TLabel")
            return erreurs
        self.charger()
        self.retour.config(text=f"C'est enregistré ({heure(time.time())}).", style="Succes.TLabel")
        if self.sur_enregistrement:
            self.sur_enregistrement(self.coordinateur.lire_config())
        return []

    def effacer_erreurs(self) -> None:
        for champ in self.champs.values():
            champ.effacer()
        self._marquer_erreurs()

    def afficher_erreurs(self, erreurs: list[ErreurChamp]) -> None:
        autres = []
        for erreur in erreurs:
            champ = self.champs.get(erreur.champ) or self.champs.get(nom_champ(erreur.champ))
            if champ:
                champ.signaler(erreur.message)
            else:
                autres.append(erreur.message)
        self._erreurs_generales = autres
        # Une erreur ne reste jamais cachée : on ouvre la première section qui en a une.
        en_erreur = self.sections_en_erreur()
        if en_erreur and self.section_active.get() not in en_erreur:
            self.afficher_section(next(cle for cle, _ in SECTIONS if cle in en_erreur))
        if "roi" in {nom_champ(e.champ) for e in erreurs}:
            self.editeur.choisir("roi")
        self._marquer_erreurs()

    # --- image ----------------------------------------------------------------------------

    def afficher_image(self, image: ImagePil.Image) -> None:
        self.editeur.afficher_image(image)


# ----------------------------------------------------------------------------------------
# Page Surveiller (CU2, CU3, EF7, EF8)
# ----------------------------------------------------------------------------------------


class PageSurveiller(ttk.Frame):
    """Image en grand, courbe d'activité, carte d'état avec Démarrer ou Arrêter, derniers événements."""

    VIDE_IMAGE = ("Pas encore d'image", "Elle s'affichera dès que vous lancerez la surveillance.")

    def __init__(self, parent: tk.Misc, coordinateur: IControle,
                 ouvrir_reglages: Optional[Callable[[], None]] = None,
                 ouvrir_historique: Optional[Callable[[], None]] = None) -> None:
        super().__init__(parent, padding=24)
        self.coordinateur = coordinateur
        self.ouvrir_reglages = ouvrir_reglages
        self.etat = Etat.ARRETEE
        self.config_valide = False
        self.parametres: dict[str, Any] = {}
        self.roi: Optional[list[int]] = None
        self.masques: list = []
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._image: Optional[ImagePil.Image] = None
        self._heure_image: Optional[float] = None
        self._debut_surveillance: Optional[float] = None
        self._echelle = 1.0
        self._alerte: Optional[tuple[float, str]] = None
        self.mesures: deque = deque(maxlen=DUREE_COURBE_S * 10)
        self.derniere_fraction: Optional[float] = None
        c = self.c = theme.couleurs(parent)

        self.columnconfigure(0, weight=1)
        self.columnconfigure(1, minsize=400)
        self.rowconfigure(0, weight=1)
        gauche = ttk.Frame(self)
        gauche.grid(row=0, column=0, sticky="nsew", padx=(0, 24))
        gauche.columnconfigure(0, weight=1)
        gauche.rowconfigure(0, weight=1)
        droite = ttk.Frame(self, width=400)
        droite.grid(row=0, column=1, sticky="nsew")
        droite.columnconfigure(0, weight=1)
        droite.rowconfigure(1, weight=1)

        # Image : elle prend toute la place disponible, en gardant le format 4:3.
        self.canevas = tk.Canvas(gauche, background=theme.ECRAN["fond"], highlightthickness=0, borderwidth=0,
                                 width=LARGEUR_IMAGE, height=HAUTEUR_IMAGE)
        self.canevas.grid(row=0, column=0, sticky="nsew")
        self.canevas.bind("<Configure>", self._taille_canevas)

        # Courbe d'activité.
        p = panneau(gauche)
        p.grid(row=1, column=0, sticky="we", pady=(16, 0))
        tete = tk.Frame(p, background=c["panneau"])
        tete.pack(fill="x")
        ttk.Label(tete, text="ACTIVITÉ DE LA DERNIÈRE MINUTE", style="Panneau.Section.TLabel").pack(side="left")
        ttk.Label(tete, text="% de la zone qui change", style="Panneau.Discret.TLabel").pack(side="right")
        self.courbe = tk.Canvas(p, height=72, background=c["panneau"], highlightthickness=0, borderwidth=0)
        self.courbe.pack(fill="x", pady=(8, 0))
        self.courbe.bind("<Configure>", lambda _e: self._dessiner_courbe())

        # Carte d'état.
        self.carte = tk.Frame(droite, background=c["panneau"], padx=16, pady=16)
        self.carte.grid(row=0, column=0, sticky="new")
        haut = tk.Frame(self.carte, background=c["panneau"])
        haut.pack(fill="x")
        self.icone_etat = tk.Canvas(haut, width=32, height=32, highlightthickness=0, borderwidth=0,
                                    background=c["panneau"])
        self.icone_etat.pack(side="left", anchor="n", padx=(0, 12), pady=(2, 0))
        textes = tk.Frame(haut, background=c["panneau"])
        textes.pack(side="left", fill="x", expand=True)
        self.libelle_etat = tk.Label(textes, background=c["panneau"], foreground=c["t1"], anchor="w",
                                     font=theme.police(self, "Titre1"))
        self.libelle_etat.pack(anchor="w")
        self.detail_etat = tk.Label(textes, background=c["panneau"], foreground=c["t2"], anchor="w", justify="left",
                                    wraplength=320, font=theme.police(self, "Corps"))
        self.detail_etat.pack(anchor="w")
        self.derniere_erreur = tk.Label(self.carte, background=c["panneau"], foreground=c["rouge"], anchor="w",
                                        justify="left", wraplength=360, font=theme.police(self, "LegendeGras"))
        boutons = self._boutons = tk.Frame(self.carte, background=c["panneau"])
        boutons.pack(fill="x", pady=(12, 0))
        self.bouton_demarrer = ttk.Button(boutons, text="▶  Démarrer la surveillance",
                                          style="Grand.Danger.TButton",
                                          command=self._demarrer)
        self.bouton_arreter = ttk.Button(boutons, text="■  Arrêter la surveillance",
                                         style="Grand.Danger.TButton", command=self._arreter)
        aide = tk.Frame(self.carte, background=c["panneau"])
        aide.pack(fill="x", pady=(10, 0))
        self.aide_boutons = tk.Label(aide, background=c["panneau"], foreground=c["t3"], anchor="w", justify="left",
                                     wraplength=360, font=theme.police(self, "Petit"))
        self.aide_boutons.pack(anchor="w")
        self.lien_reglages = ttk.Button(aide, text="Ouvrir les réglages", style="Panneau.Lien.TButton",
                                        command=lambda: self.ouvrir_reglages and self.ouvrir_reglages())

        # Derniers événements.
        fil = panneau(droite)
        fil.grid(row=1, column=0, sticky="nsew", pady=(16, 0))
        tete = tk.Frame(fil, background=c["panneau"])
        tete.pack(fill="x", pady=(0, 4))
        ttk.Label(tete, text="CE QUI S'EST PASSÉ", style="Panneau.Section.TLabel").pack(side="left")
        ttk.Button(tete, text="Tout l'historique", style="Panneau.Lien.TButton",
                   command=lambda: ouvrir_historique and ouvrir_historique()).pack(side="right")
        self.fil = tk.Frame(fil, background=c["panneau"])
        self.fil.pack(fill="both", expand=True)
        self.entrees_fil: list[dict] = []

        # Chiffres de fonctionnement.
        chiffres = ttk.Frame(droite, padding=(4, 12, 0, 0))
        chiffres.grid(row=2, column=0, sticky="we")
        self.stats: dict[str, ttk.Label] = {}
        for n, (cle, texte) in enumerate((("calcul", "Calcul"), ("perdues", "Images perdues"),
                                          ("repetees", "Répétées"), ("moteur", "Moteur"))):
            case = ttk.Frame(chiffres)
            case.grid(row=0, column=n, sticky="w", padx=(0, 24))
            ttk.Label(case, text=texte, style="Discret.TLabel").pack(anchor="w")
            self.stats[cle] = ttk.Label(case, text="—", style="Fort.TLabel")
            self.stats[cle].pack(anchor="w")

        self._remplir_fil()
        self.mettre_a_jour_etat(Etat.ARRETEE)

    # --- commandes ------------------------------------------------------------------------

    def _erreur(self, texte: str) -> None:
        """Dernière erreur sous l'état ; la ligne disparaît quand il n'y en a pas."""
        self.derniere_erreur.config(text=texte)
        if texte:
            self.derniere_erreur.pack(anchor="w", pady=(8, 0), before=self._boutons)
        else:
            self.derniere_erreur.pack_forget()

    def _demarrer(self) -> None:
        self.bouton_demarrer.state(["disabled"])          # évite un double clic avant l'événement d'état
        self._erreur("")
        self.coordinateur.demarrer()

    def _arreter(self) -> None:
        self.bouton_arreter.state(["disabled"])
        self.coordinateur.arreter()

    def appliquer_config(self, config: ConfigAffichable, valide: bool) -> None:
        self.parametres = dict(config.parametres)
        self.roi = config.parametres.get("roi")
        self.masques = list(config.parametres.get("masques", []))
        self.config_valide = valide
        self._redessiner()
        self._dessiner_courbe()
        self._mettre_a_jour_carte()

    def _anti_rafale(self) -> float:
        try:
            return float(self.parametres.get("anti_rafale_s", 30) or 0)
        except (TypeError, ValueError):
            return 30.0

    def _seuil(self) -> Optional[float]:
        seuil = self.parametres.get("seuil_fraction")
        return float(seuil) if isinstance(seuil, (int, float)) else None

    # --- carte d'état -----------------------------------------------------------------------

    def _en_alerte(self) -> bool:
        return (self.etat == Etat.EN_SURVEILLANCE and self._alerte is not None
                and time.time() - self._alerte[0] < self._anti_rafale())

    def _mettre_a_jour_carte(self, detail: str = "") -> None:
        c = self.c
        demarrable = self.etat == Etat.ARRETEE and self.config_valide
        self.bouton_demarrer.state(["!disabled"] if demarrable else ["disabled"])
        actif = self.etat in (Etat.DEMARRAGE, Etat.EN_SURVEILLANCE, Etat.CAMERA_INDISPONIBLE)
        self.bouton_arreter.state(["!disabled"] if actif else ["disabled"])
        if self.etat == Etat.ARRETEE:
            self.bouton_arreter.pack_forget()
            self.bouton_demarrer.pack(fill="x")
        else:
            self.bouton_demarrer.pack_forget()
            self.bouton_arreter.pack(fill="x")

        valeurs = {"intervalle": nombre_fr(float(self.parametres.get("intervalle_s", 1) or 1)),
                   "anti_rafale": nombre_fr(self._anti_rafale(), 0),
                   "debut": heure(self._debut_surveillance or time.time())[:5]}
        en_alerte = self._en_alerte()
        teindre(self.carte, c["alerte_pale"] if en_alerte else c["panneau"])
        self.icone_etat.delete("all")
        if en_alerte:
            assert self._alerte is not None
            moment, resume = self._alerte
            dessiner_icone(self.icone_etat, "cloche", c["alerte_icone"], 32)
            self.libelle_etat.config(text="Quelqu'un bouge dans la zone", foreground=c["t1"])
            self.detail_etat.config(text=f"Alerte envoyée à {heure(moment)}" + (f" : {resume}" if resume else "."))
            reste = max(0, round(self._anti_rafale() - (time.time() - moment)))
            self.aide_boutons.config(text=f"Prochaine alerte possible dans {reste} s : on évite d'envoyer dix "
                                          "messages pour la même personne.")
        else:
            nom, role = ICONE_ETAT[self.etat]
            dessiner_icone(self.icone_etat, nom, c[role], 32)
            self.libelle_etat.config(text=TITRE_ETAT[self.etat],
                                     foreground=c["rouge"] if self.etat == Etat.CAMERA_INDISPONIBLE else c["t1"])
            self.detail_etat.config(text=detail or DETAIL_ETAT[self.etat].format(**valeurs))
            self.aide_boutons.config(text=AIDE_CONFIG_INVALIDE if self.etat == Etat.ARRETEE and not
                                     self.config_valide else AIDE_ETAT[self.etat].format(**valeurs))
        if self.etat == Etat.ARRETEE and not self.config_valide:
            self.lien_reglages.pack(anchor="w", pady=(4, 0))
        else:
            self.lien_reglages.pack_forget()

    def tic(self) -> None:
        """Chaque seconde : compte à rebours de l'alerte, puis retour au calme."""
        if self._alerte is not None and self.etat == Etat.EN_SURVEILLANCE:
            self._mettre_a_jour_carte()
            if not self._en_alerte():
                self._alerte = None

    # --- événements -----------------------------------------------------------------------

    def mettre_a_jour_etat(self, etat: Etat, detail: str = "") -> None:
        if etat == Etat.EN_SURVEILLANCE and self.etat not in (Etat.EN_SURVEILLANCE, Etat.CAMERA_INDISPONIBLE):
            self._debut_surveillance = time.time()
        if etat == Etat.ARRETEE:
            self._debut_surveillance = None
            self._alerte = None
        self.etat = etat
        if etat in (Etat.EN_SURVEILLANCE, Etat.ARRETEE):
            self._erreur("")
        self._mettre_a_jour_carte(detail)
        self._redessiner()

    def signaler_alerte(self, horodatage: float, resume: str) -> None:
        self._alerte = (horodatage, resume)
        self._mettre_a_jour_carte()

    def afficher_image(self, evt: ImageRecue) -> None:
        self._image = evt.image
        self._heure_image = evt.horodatage
        self._redessiner(nouvelle_image=True)

    def _taille_canevas(self, evt: tk.Event) -> None:
        if evt.width > 50 and evt.height > 50:
            self._echelle = min(evt.width / LARGEUR_IMAGE, evt.height / HAUTEUR_IMAGE)
            self._redessiner(nouvelle_image=True)

    def _redessiner(self, nouvelle_image: bool = False) -> None:
        c = self.c
        cv = self.canevas
        e = self._echelle
        largeur, hauteur = round(LARGEUR_IMAGE * e), round(HAUTEUR_IMAGE * e)
        if nouvelle_image and self._image is not None:
            self._photo = ImageTk.PhotoImage(self._image.resize((largeur, hauteur)))   # garder la référence
        dx = max(0, (cv.winfo_width() - largeur) // 2) if cv.winfo_width() > 50 else 0
        dy = 0
        cv.delete("all")
        if self._photo is not None:
            cv.create_image(dx, dy, image=self._photo, anchor="nw", tags="image")
        else:
            message_vide(cv, dx * 2 + largeur, hauteur, *self.VIDE_IMAGE)
        dessiner_superpositions(cv, self.roi, self.masques, e, dx, dy)

        # Étiquettes posées sur l'image.
        fige = self.etat == Etat.CAMERA_INDISPONIBLE and self._photo is not None
        if fige:
            depuis = heure(self._heure_image) if self._heure_image else "—"
            etiquette_image(cv, dx + 12, dy + hauteur - 12, f"IMAGE FIGÉE  depuis {depuis}", "sw",
                            fond=c["rouge_pale"], couleur=c["rouge"], point_couleur=c["rouge"])
        elif self.etat == Etat.EN_SURVEILLANCE and self._heure_image is not None:
            etiquette_image(cv, dx + 12, dy + hauteur - 12, f"EN DIRECT  {heure(self._heure_image)}", "sw",
                            point_couleur=c["masque"])
        elif self._heure_image is not None:
            etiquette_image(cv, dx + 12, dy + hauteur - 12, f"Image de {heure(self._heure_image)}", "sw")
        seuil = self._seuil()
        if (self.etat == Etat.EN_SURVEILLANCE and seuil is not None and self.derniere_fraction is not None
                and self.derniere_fraction > seuil):
            etiquette_image(cv, dx + largeur - 12, dy + 12, f"Mouvement sur {pourcent(self.derniere_fraction)} "
                                                            "de la zone", "ne", fond=c["alerte"],
                            couleur=c["texte_sur_alerte"])

    def _dessiner_courbe(self) -> None:
        c = self.c
        cv = self.courbe
        cv.delete("all")
        largeur, hauteur = max(cv.winfo_width(), 200) - 6, 72
        bas, haut = hauteur - 4, 6
        seuil = self._seuil()
        if not self.mesures:
            cv.create_text(largeur / 2, hauteur / 2, text="La courbe démarre avec la surveillance.",
                           fill=c["t3"], font=theme.police(self, "Petit"))
            return
        fin = self.mesures[-1][0]
        debut = fin - DUREE_COURBE_S
        points = [(t, f) for t, f in self.mesures if t >= debut]
        plafond = max([f for _, f in points] + [(seuil or 0.01) * 2.5, 0.01]) * 1.1

        def xy(t: float, f: float) -> tuple[float, float]:
            return (t - debut) / DUREE_COURBE_S * largeur, bas - min(f, plafond) / plafond * (bas - haut)

        coords = [v for t, f in points for v in xy(t, f)]
        if len(points) >= 2:
            x0, x1 = coords[0], coords[-2]
            cv.create_polygon(x0, bas, *coords, x1, bas, fill=c["graphe_pale"], outline="")
            cv.create_line(*coords, fill=c["graphe"], width=2, smooth=False)
        x, y = xy(*points[-1])
        cv.create_oval(x - 4, y - 4, x + 4, y + 4, fill=c["graphe"], outline="")
        if seuil is not None:
            ys = xy(fin, seuil)[1]
            cv.create_line(0, ys, largeur, ys, fill=c["t2"], dash=(4, 3))
            cv.create_text(largeur - 4, ys - 3, text=f"seuil {pourcent(seuil)}", anchor="se", fill=c["t2"],
                           font=theme.police(self, "Legende"))

    def afficher_moteur(self, evt: MoteurRetenu) -> None:
        self.stats["moteur"].config(text=evt.moteur)

    def afficher_mesure(self, evt: Mesure) -> None:
        self.derniere_fraction = evt.fraction_changee
        self.mesures.append((evt.horodatage, evt.fraction_changee))
        self.stats["calcul"].config(text=f"{evt.duree_cycle_ms:.0f} ms")
        self.stats["perdues"].config(text=str(evt.images_retirees))
        self.stats["repetees"].config(text=pourcent(evt.taux_images_repetees, 0))
        self._dessiner_courbe()
        self._redessiner()

    def afficher_erreur(self, evt: Erreur) -> None:
        self._erreur(f"⚠ Dernière erreur ({evt.source}) : {evt.message}")

    # --- fil des derniers événements ------------------------------------------------------

    def ajouter_au_fil(self, entree: dict) -> None:
        self.entrees_fil.insert(0, entree)
        del self.entrees_fil[ENTREES_FIL:]
        self._remplir_fil()

    def _remplir_fil(self) -> None:
        c = self.c
        for enfant in self.fil.winfo_children():
            enfant.destroy()
        if not self.entrees_fil:
            tk.Label(self.fil, text="Rien pour l'instant.", background=c["panneau"], foreground=c["t1"],
                     font=theme.police(self, "CorpsGras")).pack(anchor="w", pady=(8, 0))
            tk.Label(self.fil, text="Les alertes, les envois ratés et les pannes de caméra s'afficheront ici.",
                     background=c["panneau"], foreground=c["t2"], wraplength=340, justify="left",
                     font=theme.police(self, "Petit")).pack(anchor="w")
            return
        for n, e in enumerate(self.entrees_fil):
            if n:
                filet(self.fil).pack(fill="x")
            ligne = tk.Frame(self.fil, background=c["panneau"], pady=8)
            ligne.pack(fill="x")
            ligne.columnconfigure(1, weight=1)
            point(ligne, c["panneau"], c[COULEUR_GENRE.get(e["genre"], "neutre")]).grid(row=0, column=0,
                                                                                       padx=(0, 12))
            tk.Label(ligne, text=e["quoi"], background=c["panneau"], foreground=c["t1"], anchor="w",
                     font=theme.police(self, "CorpsGras")).grid(row=0, column=1, sticky="w")
            tk.Label(ligne, text=heure(e["horodatage"]), background=c["panneau"], foreground=c["t3"],
                     font=theme.police(self, "Mono")).grid(row=0, column=2, sticky="e")
            if e["detail"]:
                tk.Label(ligne, text=e["detail"], background=c["panneau"], foreground=c["t2"], anchor="w",
                         justify="left", wraplength=330, font=theme.police(self, "Petit")).grid(
                    row=1, column=1, columnspan=2, sticky="w", pady=(2, 0))


# ----------------------------------------------------------------------------------------
# Page Historique
# ----------------------------------------------------------------------------------------


class PageHistorique(ttk.Frame):
    """Tableau des événements (200 au plus), filtres, export CSV, et l'image de chaque alerte."""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, padding=24)
        c = self.c = theme.couleurs(parent)
        self.entrees: list[dict] = []
        self._numero = 0
        self.roi: Optional[list[int]] = None
        self.masques: list = []
        self._photo_detail: Optional[ImageTk.PhotoImage] = None
        self.points = {genre: image_point(self, c[role]) for genre, role in COULEUR_GENRE.items()}
        self.filtre = tk.StringVar(value="tout")

        self.columnconfigure(0, weight=1)
        self.columnconfigure(1, minsize=400)
        self.rowconfigure(1, weight=1)

        barre = ttk.Frame(self)
        barre.grid(row=0, column=0, sticky="we", pady=(0, 16))
        self.boutons_filtre: dict[str, ttk.Radiobutton] = {}
        for cle, titre in FILTRES:
            b = ttk.Radiobutton(barre, text=titre, value=cle, variable=self.filtre, style="Puce.Toolbutton",
                                command=self._remplir_tableau)
            b.pack(side="left", padx=(0, 8))
            self.boutons_filtre[cle] = b
        self.bouton_export = ttk.Button(barre, text="Exporter en CSV", style="Secondaire.TButton",
                                        command=self._demander_export)
        self.bouton_export.pack(side="right")

        cadre = ttk.Frame(self)
        cadre.grid(row=1, column=0, sticky="nsew")
        self.journal = ttk.Treeview(cadre, columns=("quoi", "detail"), show="tree headings", selectmode="browse")
        self.journal.heading("#0", text="Heure", anchor="w")
        self.journal.heading("quoi", text="Quoi", anchor="w")
        self.journal.heading("detail", text="Détail", anchor="w")
        self.journal.column("#0", width=130, minwidth=110, stretch=False, anchor="w")
        self.journal.column("quoi", width=230, minwidth=150, stretch=False, anchor="w")
        self.journal.column("detail", width=360, minwidth=160, stretch=True, anchor="w")
        defile = ttk.Scrollbar(cadre, orient="vertical", command=self.journal.yview)
        self.journal.configure(yscrollcommand=defile.set)
        self.journal.pack(side="left", fill="both", expand=True)
        defile.pack(side="right", fill="y")
        self.journal.bind("<<TreeviewSelect>>", lambda _e: self._afficher_detail())
        self.journal_vide = tk.Frame(cadre, background=c["panneau"], padx=16, pady=12)
        tk.Label(self.journal_vide, text="Rien à signaler pour l'instant.", background=c["panneau"],
                 foreground=c["t1"], font=theme.police(self, "CorpsGras")).pack(anchor="w")
        tk.Label(self.journal_vide, text="Les alertes, les envois ratés et les pannes apparaîtront ici, les plus "
                                         "récents en haut.", background=c["panneau"], foreground=c["t2"],
                 font=theme.police(self, "Petit")).pack(anchor="w")

        ttk.Label(self, text=f"On garde ici les {MAX_ENTREES_JOURNAL} derniers événements. Le journal complet "
                             "reste dans le dossier journaux.", style="Discret.TLabel").grid(
            row=2, column=0, sticky="w", pady=(12, 0))

        # Détail de la ligne choisie.
        self.detail = panneau(self)
        self.detail.grid(row=0, column=1, rowspan=3, sticky="new", padx=(24, 0))
        self.titre_detail = ttk.Label(self.detail, style="Panneau.Section.TLabel")
        self.titre_detail.pack(anchor="w", pady=(0, 8))
        self.image_detail = tk.Canvas(self.detail, width=TAILLE_VIGNETTE[0], height=TAILLE_VIGNETTE[1],
                                      background=theme.ECRAN["fond"], highlightthickness=0, borderwidth=0)
        self.grille_detail = tk.Frame(self.detail, background=c["panneau"])
        self.texte_detail = tk.Label(self.detail, background=c["panneau"], foreground=c["t2"], justify="left",
                                     wraplength=360, font=theme.police(self, "Petit"))
        self._remplir_tableau()
        self._afficher_detail()

    # --- entrées --------------------------------------------------------------------------

    def ajouter(self, horodatage: float, genre: str, quoi: str, detail: str,
                image: Optional[ImagePil.Image] = None, **infos: Any) -> dict:
        """Nouvelle entrée en haut de la liste ; renvoie l'entrée (pour le fil de la page Surveiller)."""
        self._numero += 1
        entree = dict(numero=self._numero, horodatage=horodatage, genre=genre, quoi=quoi, detail=detail,
                      image=image.resize(TAILLE_VIGNETTE) if image is not None else None, **infos)
        self.entrees.insert(0, entree)
        del self.entrees[MAX_ENTREES_JOURNAL:]
        avec_image = [e for e in self.entrees if e["image"] is not None]
        for vieille in avec_image[MAX_IMAGES_GARDEES:]:
            vieille["image"] = None
        if self._passe_filtre(entree):
            self._inserer(entree, 0)
            for iid in self.journal.get_children()[MAX_ENTREES_JOURNAL:]:
                self.journal.delete(iid)
        self._mettre_a_jour_filtres()
        return entree

    def _passe_filtre(self, entree: dict) -> bool:
        genres = GENRES_DU_FILTRE[self.filtre.get()]
        return genres is None or entree["genre"] in genres

    def _inserer(self, entree: dict, position: Any = "end") -> None:
        self.journal.insert("", position, iid=str(entree["numero"]), text=heure(entree["horodatage"]),
                            image=self.points.get(entree["genre"], ""), values=(entree["quoi"], entree["detail"]),
                            tags=(entree["genre"],))

    def _remplir_tableau(self) -> None:
        self.journal.delete(*self.journal.get_children())
        for entree in self.entrees:
            if self._passe_filtre(entree):
                self._inserer(entree)
        self._mettre_a_jour_filtres()
        self._afficher_detail()

    def _mettre_a_jour_filtres(self) -> None:
        for cle, titre in FILTRES:
            genres = GENRES_DU_FILTRE[cle]
            n = len(self.entrees) if genres is None else sum(e["genre"] in genres for e in self.entrees)
            self.boutons_filtre[cle].config(text=f"{titre} · {n}")
        if self.journal.get_children():
            self.journal_vide.place_forget()
        else:
            self.journal_vide.place(x=0, y=40, relwidth=1, width=-16)

    def entrees_visibles(self) -> list[dict]:
        return [e for e in self.entrees if self._passe_filtre(e)]

    # --- détail ---------------------------------------------------------------------------

    def _entree_choisie(self) -> Optional[dict]:
        choix = self.journal.selection()
        if not choix:
            return None
        return next((e for e in self.entrees if str(e["numero"]) == choix[0]), None)

    def _afficher_detail(self) -> None:
        c = self.c
        entree = self._entree_choisie()
        for w in (self.image_detail, self.grille_detail, self.texte_detail):
            w.pack_forget()
        for enfant in self.grille_detail.winfo_children():
            enfant.destroy()
        if entree is None:
            self.titre_detail.config(text="DÉTAIL")
            self.texte_detail.config(text="Choisissez une ligne pour voir le détail. Pour une alerte, l'image "
                                          "prise à ce moment-là s'affiche ici.")
            self.texte_detail.pack(anchor="w")
            return
        genre = entree["genre"]
        titre = {"alerte": "Alerte de", "rafale": "Mouvement de",
                 "echec": "Envoi raté de"}.get(genre, "Événement de")
        self.titre_detail.config(text=f"{titre.upper()} {heure(entree['horodatage'])}")
        if entree["image"] is not None:
            self._photo_detail = ImageTk.PhotoImage(entree["image"])
            cv = self.image_detail
            cv.delete("all")
            cv.create_image(0, 0, image=self._photo_detail, anchor="nw")
            dessiner_superpositions(cv, self.roi, self.masques, TAILLE_VIGNETTE[0] / LARGEUR_IMAGE)
            etiquette_image(cv, 8, TAILLE_VIGNETTE[1] - 8, "Image au moment de l'événement", "sw")
            cv.pack(anchor="w", pady=(0, 12))
        cases = [("Quoi", entree["quoi"]), ("Date", heure(entree["horodatage"], avec_date=True))]
        if entree.get("fraction") is not None:
            cases.append(("Part de la zone", pourcent(entree["fraction"])))
        if entree.get("id_alerte") is not None:
            cases.append(("Référence", f"n° {entree['id_alerte']}"))
        for n, (cle, valeur) in enumerate(cases):
            case = tk.Frame(self.grille_detail, background=c["panneau"])
            case.grid(row=n // 2, column=n % 2, sticky="nw", padx=(0, 24), pady=(0, 10))
            tk.Label(case, text=cle, background=c["panneau"], foreground=c["t3"],
                     font=theme.police(self, "Legende")).pack(anchor="w")
            tk.Label(case, text=valeur, background=c["panneau"], foreground=c["t1"], wraplength=170, justify="left",
                     font=theme.police(self, "CorpsGras")).pack(anchor="w")
        self.grille_detail.pack(anchor="w", fill="x")
        if entree["detail"]:
            self.texte_detail.config(text=entree["detail"])
            self.texte_detail.pack(anchor="w")

    # --- export ---------------------------------------------------------------------------

    def _demander_export(self) -> None:
        chemin = filedialog.asksaveasfilename(parent=self, title="Exporter l'historique",
                                              defaultextension=".csv", filetypes=[("CSV", "*.csv")],
                                              initialfile=f"historique-{time.strftime('%Y-%m-%d')}.csv")
        if chemin:
            self.exporter_csv(chemin)

    def exporter_csv(self, chemin: str) -> int:
        """Écrit les lignes visibles (filtre en cours) ; point-virgule et BOM pour Excel en français."""
        lignes = self.entrees_visibles()
        with open(chemin, "w", newline="", encoding="utf-8-sig") as f:
            ecrivain = csv.writer(f, delimiter=";")
            ecrivain.writerow(["date", "heure", "quoi", "détail"])
            for e in reversed(lignes):
                date, h = heure(e["horodatage"], avec_date=True).split(" ")
                ecrivain.writerow([date, h, e["quoi"], e["detail"]])
        return len(lignes)


# ----------------------------------------------------------------------------------------
# Lecture des événements et fenêtre principale
# ----------------------------------------------------------------------------------------


class LecteurEvenements:
    """Vide la file de MAIN toutes les 100 ms (au plus 50 événements) ; seule la dernière image est affichée."""

    def __init__(self, racine: tk.Misc, file: "queue.Queue", distribuer: Callable[[Evenement], None]) -> None:
        self.racine = racine
        self.file = file
        self.distribuer = distribuer
        self._prochain: Optional[str] = None

    def lancer(self) -> None:
        self._prochain = self.racine.after(PERIODE_MS, self._passage_periodique)

    def arreter(self) -> None:
        if self._prochain is not None:
            self.racine.after_cancel(self._prochain)
            self._prochain = None

    def _passage_periodique(self) -> None:
        try:
            self.passage()
        finally:
            self._prochain = self.racine.after(PERIODE_MS, self._passage_periodique)

    def passage(self) -> int:
        """Traite au plus MAX_PAR_PASSAGE événements ; renvoie le nombre lu."""
        derniere_image: Optional[ImageRecue] = None
        lus = 0
        while lus < MAX_PAR_PASSAGE:
            try:
                evt = self.file.get_nowait()
            except queue.Empty:
                break
            lus += 1
            if isinstance(evt, ImageRecue):
                derniere_image = evt
            else:
                self.distribuer(evt)
        if derniere_image is not None:
            self.distribuer(derniere_image)
        return lus


class FenetrePrincipale:
    """Fenêtre : barre de gauche, barre du haut, trois pages ; lecture des événements ; fermeture."""

    PAGES = (("surveiller", "Surveiller", "camera"), ("historique", "Historique", "liste"),
             ("reglages", "Réglages", "reglages"))

    def __init__(self, coordinateur: IControle, racine: Optional[tk.Tk] = None, mode: Optional[str] = None) -> None:
        self.coordinateur = coordinateur
        self.racine = racine or tk.Tk()
        self.racine.title("Vidéosurveillance")
        self.racine.geometry("1280x800")
        self.racine.minsize(1240, 700)
        self.racine.protocol("WM_DELETE_WINDOW", self._sur_fermeture)
        self._fermeture = False
        self._tic_prevu: Optional[str] = None
        self._moteur: Optional[MoteurRetenu] = None
        self.etat = Etat.ARRETEE
        self._debut: Optional[float] = None
        self.c = theme.appliquer_theme(self.racine, mode or theme.mode_par_defaut())

        self._rail()
        corps = ttk.Frame(self.racine)
        corps.pack(side="left", fill="both", expand=True)
        self._barre_du_haut(corps)
        filet(corps).pack(fill="x")
        conteneur = ttk.Frame(corps)
        conteneur.pack(fill="both", expand=True)
        conteneur.columnconfigure(0, weight=1)
        conteneur.rowconfigure(0, weight=1)

        self.page_historique = PageHistorique(conteneur)
        self.page_surveiller = PageSurveiller(conteneur, coordinateur,
                                              ouvrir_reglages=lambda: self.afficher_page("reglages"),
                                              ouvrir_historique=lambda: self.afficher_page("historique"))
        self.page_reglages = PageReglages(conteneur, coordinateur, sur_enregistrement=self._config_enregistree,
                                          sur_modification=self._config_modifiee)
        self.pages = {"surveiller": self.page_surveiller, "historique": self.page_historique,
                      "reglages": self.page_reglages}
        self.afficher_page("surveiller")
        for n, (cle, _, _) in enumerate(self.PAGES, start=1):
            self.racine.bind_all(f"<Control-Key-{n}>", lambda _e, k=cle: self.afficher_page(k))

        config = coordinateur.lire_config()
        # Avant tout enregistrement, on considère valide une configuration qui a une URL ;
        # MAIN revalide de toute façon au démarrage et publie une Erreur si elle ne l'est pas.
        url = str(config.parametres.get("url_camera", ""))
        self._appliquer_config(config, valide=url.startswith(("http://", "https://")))
        self._pastille_etat(Etat.ARRETEE)

        self.lecteur = LecteurEvenements(self.racine, coordinateur.evenements, self.distribuer)

    # --- cadre de la fenêtre --------------------------------------------------------------

    def _rail(self) -> None:
        c = self.c
        rail = tk.Frame(self.racine, background=c["fond"], width=80)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        logo = tk.Canvas(rail, width=40, height=40, background=c["accent"], highlightthickness=0, borderwidth=0)
        dessiner_icone(logo, "oeil", c["texte_sur_accent"], 24, 8, 8)
        logo.pack(pady=(16, 24))
        self.elements_rail: dict[str, tk.Frame] = {}
        for cle, titre, nom_icone in self.PAGES:
            el = tk.Frame(rail, background=c["fond"], width=64, height=60, cursor="hand2", takefocus=1,
                          highlightthickness=2, highlightbackground=c["fond"], highlightcolor=c["focus"])
            el.pack(pady=(0, 4))
            el.pack_propagate(False)
            ic = tk.Canvas(el, width=24, height=24, highlightthickness=0, borderwidth=0, background=c["fond"])
            ic.pack(pady=(8, 2))
            etiquette = tk.Label(el, text=titre, background=c["fond"], foreground=c["t3"],
                                 font=theme.police(self.racine, "Rail"))
            etiquette.pack()
            el.icone, el.etiquette, el.nom_icone, el.titre = ic, etiquette, nom_icone, titre   # type: ignore
            for w in (el, ic, etiquette):
                w.bind("<Button-1>", lambda _e, k=cle: self.afficher_page(k))
            el.bind("<Return>", lambda _e, k=cle: self.afficher_page(k))
            el.bind("<space>", lambda _e, k=cle: self.afficher_page(k))
            self.elements_rail[cle] = el
        bas = tk.Frame(rail, background=c["fond"])
        bas.pack(side="bottom", pady=16)
        icone(bas, "horloge", c["t3"], c["fond"], 18).pack()
        self.horloge = tk.Label(bas, text=time.strftime("%H:%M"), background=c["fond"], foreground=c["t3"],
                                font=theme.police(self.racine, "Rail"))
        self.horloge.pack(pady=(2, 0))

    def _barre_du_haut(self, parent: tk.Misc) -> None:
        c = self.c
        barre = tk.Frame(parent, background=c["app"], height=56, padx=24)
        barre.pack(fill="x")
        barre.pack_propagate(False)
        tk.Label(barre, text="Caméra", background=c["app"], foreground=c["t1"],
                 font=theme.police(self.racine, "Titre2")).pack(side="left")
        self.hote = tk.Label(barre, background=c["app"], foreground=c["t3"], font=theme.police(self.racine, "Mono"))
        self.hote.pack(side="left", padx=(12, 0), pady=(3, 0))
        self.bandeau_factice = Puce(barre, avec_point=False)
        self.bandeau_factice.regler("Mode essai : rien ne part pour de vrai", c["accent_pale"], c["accent_texte"])
        self.puce_etat = Puce(barre)
        self.puce_etat.pack(side="right")
        self.texte_entete = self.puce_etat.texte

    def afficher_page(self, cle: str) -> None:
        c = self.c
        for k, page in self.pages.items():
            if k == cle:
                page.grid(row=0, column=0, sticky="nsew")
            else:
                page.grid_remove()
        for k, el in self.elements_rail.items():
            actif = k == cle
            fond = c["sel"] if actif else c["fond"]
            teindre(el, fond)
            el.configure(highlightbackground=fond)
            el.icone.delete("all")                                                        # type: ignore
            dessiner_icone(el.icone, el.nom_icone, c["accent"] if actif else c["t2"], 24)  # type: ignore
            el.etiquette.configure(foreground=c["t1"] if actif else c["t3"])              # type: ignore
        self.page_active = cle

    def titre_page(self, cle: str) -> str:
        return self.elements_rail[cle].etiquette.cget("text")                             # type: ignore

    def _pastille_etat(self, etat: Etat) -> None:
        fond, texte, rond = COULEURS_ETAT[etat]
        libelle = etat.value
        if etat == Etat.EN_SURVEILLANCE and self._debut is not None:
            libelle += f" depuis {heure(self._debut)[:5]}"
        self.puce_etat.regler(libelle, self.c[fond], self.c[texte], self.c[rond])

    # --- boucle ---------------------------------------------------------------------------

    def lancer(self) -> None:
        self.lecteur.lancer()
        self._tic()
        self.racine.mainloop()

    def _tic(self) -> None:
        self.horloge.config(text=time.strftime("%H:%M"))
        self.page_surveiller.tic()
        self._tic_prevu = self.racine.after(1000, self._tic)

    # --- configuration --------------------------------------------------------------------

    def _config_modifiee(self, modifie: bool) -> None:
        if hasattr(self, "elements_rail"):
            self.elements_rail["reglages"].etiquette.config(                               # type: ignore
                text="Réglages •" if modifie else "Réglages")

    def _config_enregistree(self, config: ConfigAffichable) -> None:
        self._appliquer_config(config, valide=True)

    def _appliquer_config(self, config: ConfigAffichable, valide: bool) -> None:
        if config.parametres.get("mode_alerte", "factice") == "factice":
            self.bandeau_factice.pack(side="right", padx=(8, 0), before=self.puce_etat)
        else:
            self.bandeau_factice.pack_forget()
        self.hote.config(text=hote(str(config.parametres.get("url_camera", ""))) or "adresse pas encore réglée")
        self.page_surveiller.appliquer_config(config, valide)
        self.page_historique.roi = config.parametres.get("roi")
        self.page_historique.masques = list(config.parametres.get("masques", []))

    # --- événements -----------------------------------------------------------------------

    def _journaliser(self, horodatage: float, genre: str, quoi: str, detail: str, avec_image: bool = False,
                     **infos: Any) -> None:
        image = self.page_surveiller._image if avec_image else None
        entree = self.page_historique.ajouter(horodatage, genre, quoi, detail, image, **infos)
        self.page_surveiller.ajouter_au_fil(entree)

    def _changement_etat(self, evt: EtatSurveillance) -> None:
        ancien, nouveau = self.etat, evt.etat
        self.etat = nouveau
        if nouveau == Etat.EN_SURVEILLANCE and ancien == Etat.DEMARRAGE:
            self._debut = evt.horodatage
            moteur = ""
            if self._moteur is not None:
                moteur = f"Moteur {self._moteur.moteur}" + (f" ({self._moteur.raison_repli})"
                                                            if self._moteur.raison_repli else "")
            self._journaliser(evt.horodatage, "info", "Surveillance lancée", moteur)
        elif nouveau == Etat.EN_SURVEILLANCE and ancien == Etat.CAMERA_INDISPONIBLE:
            self._journaliser(evt.horodatage, "info", "La caméra répond de nouveau", "")
        elif nouveau == Etat.CAMERA_INDISPONIBLE and ancien != Etat.CAMERA_INDISPONIBLE:
            self._journaliser(evt.horodatage, "erreur", "Caméra muette", evt.detail or "Elle ne répond plus.")
        elif nouveau == Etat.ARRETEE and ancien in (Etat.EN_SURVEILLANCE, Etat.CAMERA_INDISPONIBLE):
            self._journaliser(evt.horodatage, "info", "Surveillance arrêtée", "")
        if nouveau == Etat.ARRETEE:
            self._debut = None
        self.page_surveiller.mettre_a_jour_etat(nouveau, evt.detail)
        self._pastille_etat(nouveau)

    def distribuer(self, evt: Evenement) -> None:
        """Transmet chaque événement à la page concernée (tableau 38)."""
        surveiller = self.page_surveiller
        if isinstance(evt, ImageRecue):
            surveiller.afficher_image(evt)
            self.page_reglages.afficher_image(evt.image)
        elif isinstance(evt, EtatSurveillance):
            self._changement_etat(evt)
        elif isinstance(evt, MoteurRetenu):
            self._moteur = evt
            surveiller.afficher_moteur(evt)
        elif isinstance(evt, Mesure):
            surveiller.afficher_mesure(evt)
        elif isinstance(evt, AlerteEnvoyee):
            self._journaliser(evt.horodatage, "alerte", f"Alerte n° {evt.id_alerte} envoyée", evt.resume,
                              avec_image=True, fraction=surveiller.derniere_fraction, id_alerte=evt.id_alerte)
            surveiller.signaler_alerte(evt.horodatage, evt.resume)
        elif isinstance(evt, AlerteEchouee):
            self._journaliser(evt.horodatage, "echec", f"Alerte n° {evt.id_alerte} non envoyée", evt.cause,
                              avec_image=True, id_alerte=evt.id_alerte)
        elif isinstance(evt, DetectionSansEnvoi):
            delai = nombre_fr(surveiller._anti_rafale(), 0)
            self._journaliser(evt.horodatage, "rafale", "Mouvement, pas d'envoi",
                              f"Moins de {delai} s après la dernière alerte.", avec_image=True,
                              fraction=evt.fraction_changee)
        elif isinstance(evt, Erreur):
            surveiller.afficher_erreur(evt)
            # Les erreurs de caméra se répètent à chaque cycle : la panne est notée une fois, par l'état.
            if evt.source != "camera":
                self._journaliser(evt.horodatage, "erreur", f"Erreur ({evt.source})", evt.message)

    def _sur_fermeture(self) -> None:
        if self._fermeture:
            return
        self._fermeture = True
        self.lecteur.arreter()
        if self._tic_prevu is not None:
            self.racine.after_cancel(self._tic_prevu)
        c = self.c
        voile = tk.Frame(self.racine, background=c["app"])
        voile.place(relx=0, rely=0, relwidth=1, relheight=1)
        tk.Label(voile, text="Fermeture en cours…", background=c["app"], foreground=c["t1"],
                 font=theme.police(self.racine, "Titre1")).place(relx=0.5, rely=0.45, anchor="center")
        tk.Label(voile, text="On arrête proprement la caméra, le calcul et les envois. Ça prend quelques secondes.",
                 background=c["app"], foreground=c["t2"],
                 font=theme.police(self.racine, "Corps")).place(relx=0.5, rely=0.52, anchor="center")
        self.racine.update_idletasks()
        try:
            self.coordinateur.fermer()
        finally:
            self.racine.destroy()
