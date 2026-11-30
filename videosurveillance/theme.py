"""Thème de la GUI : couleurs, polices et styles ttk de la « console de garde ».

Palette retenue avec l'équipe : bleus et blanc (palette 13 de l'article Hostinger sur les palettes
de sites web : #E9F1FA, #00ABE4, #FFFFFF), retouchée pour la lisibilité. Le bleu vif ne sert qu'aux
dessins (courbe, zone) ; boutons et liens prennent un bleu foncé tiré du même bleu ; l'alerte est
la seule couleur chaude (orange). Contrastes mesurés en mode clair : texte 14,7:1, blanc sur le
bouton 5,7:1, lien 7,1:1, vert 4,7:1, rouge 5,4:1, bordure des champs 3,4:1.

Les écrans n'écrivent jamais une couleur en dur : ils passent par un rôle (fond, panneau, t1…),
qui a une valeur en mode clair et une en mode sombre.
Mode sombre : variable d'environnement VIDEOSURVEILLANCE_THEME=sombre.
"""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# ----------------------------------------------------------------------------------------
# Couleurs
# ----------------------------------------------------------------------------------------

CLAIR: dict[str, str] = {
    # Surfaces
    "fond": "#E9F1FA",              # barre de gauche, fond des listes de réglages
    "app": "#F7FAFD",               # fond de la fenêtre
    "panneau": "#FFFFFF",           # panneaux et champs
    "panneau2": "#E9F1FA",          # en-têtes de tableau, boutons discrets, pastilles neutres
    "ligne": "#DCE6F0",             # filets
    "survol": "#EEF5FB",
    "sel": "#DDF2FB",               # ligne choisie, élément actif
    "inactif": "#E3EAF1",
    # Textes
    "t1": "#13263A",
    "t2": "#4B5E73",
    "t3": "#5B6C80",
    "texte_inactif": "#7F8FA1",
    # Action (bleu foncé tiré de #00ABE4)
    "accent": "#006D9E",
    "accent_survol": "#005E88",
    "accent_clic": "#004F73",
    "texte_sur_accent": "#FFFFFF",
    "accent_texte": "#005E88",      # liens, texte en bleu
    "accent_pale": "#DDF2FB",
    "focus": "#006D9E",
    "bord_btn": "#768AA0",
    "bord_saisie": "#768AA0",
    # États
    "vert": "#1E7A48",
    "vert_pale": "#E2F4EA",
    "rouge": "#C0392B",
    "rouge_pale": "#FBE6E5",
    "danger": "#C0392B",            # bouton Démarrer / Arrêter la surveillance (texte blanc 5,4:1)
    "danger_survol": "#A93226",
    "danger_clic": "#922B21",
    "texte_sur_danger": "#FFFFFF",
    "alerte": "#F2A93B",            # orange : la seule couleur chaude de l'écran
    "texte_sur_alerte": "#13263A",
    "alerte_pale": "#FDF0DC",
    "alerte_icone": "#B36B00",
    "neutre": "#5B6C80",            # point « mouvement sans envoi », « arrêtée »
    # Dessins
    "graphe": "#00ABE4",
    "graphe_pale": "#D6F1FB",
    "zone": "#5CCFF5",              # se voit sur l'image grise de la caméra
    "masque": "#F0605A",
}

SOMBRE: dict[str, str] = {
    "fond": "#0E1A26",
    "app": "#13212F",
    "panneau": "#1A2A3A",
    "panneau2": "#22364A",
    "ligne": "#2A3F55",
    "survol": "#22364A",
    "sel": "#1D3A52",
    "inactif": "#22364A",
    "t1": "#E9F1FA",
    "t2": "#B5C6D6",
    "t3": "#93A7BC",
    "texte_inactif": "#6A8098",
    "accent": "#38BDF0",
    "accent_survol": "#5CCFF5",
    "accent_clic": "#8ADDF8",
    "texte_sur_accent": "#0B1620",
    "accent_texte": "#6DD3F7",
    "accent_pale": "#123A52",
    "focus": "#38BDF0",
    "bord_btn": "#6A8098",
    "bord_saisie": "#6A8098",
    "vert": "#5CC98C",
    "vert_pale": "#133A2A",
    "rouge": "#F28B85",
    "rouge_pale": "#3D1D20",
    "danger": "#F28B85",
    "danger_survol": "#F5A39E",
    "danger_clic": "#F8BBB7",
    "texte_sur_danger": "#0B1620",
    "alerte": "#F2A93B",
    "texte_sur_alerte": "#13263A",
    "alerte_pale": "#3A2C12",
    "alerte_icone": "#F2A93B",
    "neutre": "#93A7BC",
    "graphe": "#38BDF0",
    "graphe_pale": "#173449",
    "zone": "#5CCFF5",
    "masque": "#F0605A",
}

THEMES = {"clair": CLAIR, "sombre": SOMBRE}

# Zone de l'image : toujours sombre, quel que soit le mode (comme un écran de caméra).
ECRAN = {"fond": "#1B2430", "texte": "#C9D6E3", "texte_fort": "#FFFFFF", "hud": "#0B1118",
         "poignee": "#FFFFFF"}

# ----------------------------------------------------------------------------------------
# Polices (tailles négatives = pixels ; Tk n'a que normal et bold)
# ----------------------------------------------------------------------------------------

POLICE = "Segoe UI"
POLICE_MONO = "Consolas"
STYLES_TEXTE = {                     # nom : (taille en px, gras)
    "Titre1": (20, True),            # titres de page et de carte d'état
    "Titre2": (16, True),
    "Corps": (14, False),
    "CorpsGras": (14, True),
    "Petit": (13, False),
    "PetitGras": (13, True),
    "Legende": (12, False),
    "LegendeGras": (12, True),
    "Rail": (11, False),
    "Bouton": (14, True),
    "GrandBouton": (15, True),
}


def mode_par_defaut() -> str:
    """« sombre » si VIDEOSURVEILLANCE_THEME=sombre, sinon « clair »."""
    mode = os.environ.get("VIDEOSURVEILLANCE_THEME", "clair").strip().lower()
    return mode if mode in THEMES else "clair"


def couleurs(racine: tk.Misc) -> dict[str, str]:
    """Rôles de couleur du thème appliqué à cette fenêtre."""
    return racine._root().__dict__.get("_couleurs_theme", CLAIR)


def police(racine: tk.Misc, nom: str) -> tkfont.Font:
    """Police nommée (Corps, Titre1, Mono…), créée une fois par fenêtre et gardée en vie."""
    racine = racine._root()
    polices = racine.__dict__.setdefault("_polices_theme", {})
    if nom not in polices:
        if nom in ("Mono", "MonoGras"):
            polices[nom] = tkfont.Font(root=racine, family=POLICE_MONO, size=-13,
                                       weight="bold" if nom == "MonoGras" else "normal")
        elif nom == "Lien":
            polices[nom] = tkfont.Font(root=racine, family=POLICE, size=-13, weight="bold")
        else:
            taille, gras = STYLES_TEXTE[nom]
            polices[nom] = tkfont.Font(root=racine, family=POLICE, size=-taille,
                                       weight="bold" if gras else "normal")
    return polices[nom]


# ----------------------------------------------------------------------------------------
# Styles ttk
# ----------------------------------------------------------------------------------------


def appliquer_theme(racine: tk.Tk, mode: str = "clair") -> dict[str, str]:
    """Configure ttk (thème « clam ») avec les rôles du mode choisi ; renvoie ces rôles."""
    c = THEMES.get(mode, CLAIR)
    racine.__dict__["_couleurs_theme"] = c
    corps, petit, legende = police(racine, "Corps"), police(racine, "Petit"), police(racine, "Legende")
    racine.configure(background=c["app"])
    # Pas de « *Font » global : il écraserait la police des styles ttk (titres, libellés en gras).
    for nom in ("TkDefaultFont", "TkTextFont"):
        tkfont.nametofont(nom, root=racine).configure(family=POLICE, size=-14)
    for classe in ("Label", "Listbox", "Entry", "Button", "Text", "TEntry", "TSpinbox", "TCombobox"):
        racine.option_add(f"*{classe}.font", corps)
    for prefixe in ("*Listbox", "*TCombobox*Listbox"):
        racine.option_add(f"{prefixe}.background", c["panneau"])
        racine.option_add(f"{prefixe}.foreground", c["t1"])
        racine.option_add(f"{prefixe}.selectBackground", c["sel"])
        racine.option_add(f"{prefixe}.selectForeground", c["t1"])

    s = ttk.Style(racine)
    s.theme_use("clam")
    s.configure(".", background=c["app"], foreground=c["t1"], font=corps, bordercolor=c["bord_saisie"],
                focuscolor=c["focus"], troughcolor=c["panneau2"], selectbackground=c["sel"],
                selectforeground=c["t1"], fieldbackground=c["panneau"], insertcolor=c["t1"],
                lightcolor=c["app"], darkcolor=c["app"])
    s.map(".", foreground=[("disabled", c["texte_inactif"])])

    # Cadres et textes. Préfixe « Panneau. » = posé sur un panneau blanc.
    s.configure("TFrame", background=c["app"])
    s.configure("Panneau.TFrame", background=c["panneau"])
    s.configure("Filet.TFrame", background=c["ligne"])
    for prefixe, fond in (("", c["app"]), ("Panneau.", c["panneau"])):
        s.configure(f"{prefixe}TLabel", background=fond, foreground=c["t1"], font=corps)
        s.configure(f"{prefixe}Fort.TLabel", background=fond, foreground=c["t1"], font=police(racine, "CorpsGras"))
        s.configure(f"{prefixe}Aide.TLabel", background=fond, foreground=c["t2"], font=petit)
        s.configure(f"{prefixe}Discret.TLabel", background=fond, foreground=c["t3"], font=legende)
        s.configure(f"{prefixe}Section.TLabel", background=fond, foreground=c["t2"],
                    font=police(racine, "PetitGras"))
        s.configure(f"{prefixe}Titre.TLabel", background=fond, foreground=c["t1"], font=police(racine, "Titre1"))
        s.configure(f"{prefixe}Erreur.TLabel", background=fond, foreground=c["rouge"],
                    font=police(racine, "LegendeGras"))
        s.configure(f"{prefixe}Succes.TLabel", background=fond, foreground=c["vert"],
                    font=police(racine, "LegendeGras"))
        s.configure(f"{prefixe}Mention.TLabel", background=fond, foreground=c["accent_texte"], font=legende)
        s.configure(f"{prefixe}Modifie.TLabel", background=fond, foreground=c["accent_texte"],
                    font=police(racine, "PetitGras"))
        s.configure(f"{prefixe}Mono.TLabel", background=fond, foreground=c["t1"], font=police(racine, "Mono"))
        for nom in ("TCheckbutton", "TRadiobutton"):
            s.configure(f"{prefixe}{nom}", background=fond, foreground=c["t1"],
                        indicatorbackground=c["panneau"], indicatorforeground=c["accent"],
                        upperbordercolor=c["bord_saisie"], lowerbordercolor=c["bord_saisie"])
            s.map(f"{prefixe}{nom}", background=[("active", fond)],
                  indicatorbackground=[("disabled", c["inactif"])])
        # Lien : texte bleu foncé, sans cadre.
        s.configure(f"{prefixe}Lien.TButton", background=fond, foreground=c["accent_texte"], bordercolor=fond,
                    lightcolor=fond, darkcolor=fond, padding=0, font=police(racine, "Lien"),
                    focuscolor=c["focus"], relief="flat")
        s.map(f"{prefixe}Lien.TButton", background=[("active", fond)], lightcolor=[("active", fond)],
              darkcolor=[("active", fond)], foreground=[("active", c["t1"])])

    # Boutons : un seul bouton plein (bleu foncé) par écran ; les autres sont bordés.
    base = dict(padding=(16, 8), relief="solid", borderwidth=1, focusthickness=2, font=police(racine, "Bouton"))

    def bouton(nom: str, fond: str, texte: str, bord: str, survol: str, clic: str) -> None:
        s.configure(nom, background=fond, foreground=texte, bordercolor=bord, lightcolor=fond, darkcolor=fond,
                    focuscolor=c["focus"], **base)
        etats = [("disabled", c["inactif"]), ("pressed", clic), ("active", survol)]
        s.map(nom, background=etats, lightcolor=etats, darkcolor=etats,
              bordercolor=[("disabled", c["inactif"]), ("focus", c["focus"])],
              foreground=[("disabled", c["texte_inactif"])])

    bouton("Primaire.TButton", c["accent"], c["texte_sur_accent"], c["accent"], c["accent_survol"],
           c["accent_clic"])
    bouton("TButton", c["panneau"], c["t1"], c["bord_btn"], c["survol"], c["sel"])
    bouton("Secondaire.TButton", c["panneau"], c["t1"], c["bord_btn"], c["survol"], c["sel"])
    bouton("Discret.TButton", c["panneau2"], c["t1"], c["panneau2"], c["sel"], c["ligne"])
    s.configure("Discret.TButton", padding=(12, 6), font=police(racine, "PetitGras"))
    # Rouge : démarrer et arrêter la surveillance, l'action la plus lourde de l'écran.
    bouton("Danger.TButton", c["danger"], c["texte_sur_danger"], c["danger"], c["danger_survol"], c["danger_clic"])
    s.configure("Grand.Danger.TButton", font=police(racine, "GrandBouton"), padding=(20, 10))
    s.configure("Grand.Primaire.TButton", font=police(racine, "GrandBouton"), padding=(20, 10))
    s.configure("Grand.Secondaire.TButton", font=police(racine, "GrandBouton"), padding=(20, 10))
    # Outils de tracé : boutons à bascule, plein quand l'outil est choisi.
    s.configure("Outil.Toolbutton", background=c["panneau2"], foreground=c["t1"], bordercolor=c["panneau2"],
                lightcolor=c["panneau2"], darkcolor=c["panneau2"], padding=(12, 6), relief="flat",
                font=police(racine, "PetitGras"), focuscolor=c["focus"])
    s.map("Outil.Toolbutton",
          background=[("selected", c["accent"]), ("active", c["sel"])],
          lightcolor=[("selected", c["accent"]), ("active", c["sel"])],
          darkcolor=[("selected", c["accent"]), ("active", c["sel"])],
          bordercolor=[("selected", c["accent"]), ("focus", c["focus"])],
          foreground=[("selected", c["texte_sur_accent"])])

    # Filtres de l'historique : pastilles à bascule, foncées quand elles sont choisies.
    s.configure("Puce.Toolbutton", background=c["panneau2"], foreground=c["t2"], bordercolor=c["panneau2"],
                lightcolor=c["panneau2"], darkcolor=c["panneau2"], padding=(12, 4), relief="flat",
                font=petit, focuscolor=c["focus"])
    s.map("Puce.Toolbutton",
          background=[("selected", c["t1"]), ("active", c["sel"])],
          lightcolor=[("selected", c["t1"]), ("active", c["sel"])],
          darkcolor=[("selected", c["t1"]), ("active", c["sel"])],
          bordercolor=[("selected", c["t1"]), ("focus", c["focus"])],
          foreground=[("selected", c["app"])], font=[("selected", police(racine, "PetitGras"))])

    # Saisies : bord gris-bleu (3,4:1), bleu foncé au focus.
    for nom in ("TEntry", "TSpinbox", "TCombobox"):
        s.configure(nom, fieldbackground=c["panneau"], foreground=c["t1"], bordercolor=c["bord_saisie"],
                    lightcolor=c["panneau"], darkcolor=c["panneau"], padding=(8, 6), insertcolor=c["t1"],
                    arrowcolor=c["t2"], background=c["panneau2"])
        s.map(nom, bordercolor=[("focus", c["focus"]), ("hover", c["t2"])], lightcolor=[("focus", c["focus"])],
              fieldbackground=[("disabled", c["inactif"]), ("readonly", c["panneau"])],
              foreground=[("disabled", c["texte_inactif"])], background=[("active", c["sel"])])

    # Curseur de sensibilité.
    s.configure("Horizontal.TScale", background=c["accent"], troughcolor=c["panneau2"], bordercolor=c["panneau2"],
                lightcolor=c["accent"], darkcolor=c["accent"], sliderlength=18, sliderthickness=18,
                gripcount=0)
    s.map("Horizontal.TScale", background=[("active", c["accent_survol"])])

    # Tableau de l'historique.
    s.configure("Treeview", background=c["panneau"], fieldbackground=c["panneau"], foreground=c["t1"],
                rowheight=40, bordercolor=c["panneau"], font=corps, lightcolor=c["panneau"],
                darkcolor=c["panneau"])
    s.map("Treeview", background=[("selected", c["sel"])], foreground=[("selected", c["t1"])])
    s.configure("Treeview.Heading", background=c["panneau2"], foreground=c["t3"], font=police(racine, "LegendeGras"),
                relief="flat", padding=(12, 8), bordercolor=c["panneau2"], lightcolor=c["panneau2"],
                darkcolor=c["panneau2"])
    s.map("Treeview.Heading", background=[("active", c["sel"])])

    # Barres de défilement fines.
    for nom in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        s.configure(nom, background=c["panneau2"], troughcolor=c["app"], bordercolor=c["app"],
                    arrowcolor=c["t2"], lightcolor=c["panneau2"], darkcolor=c["panneau2"], gripcount=0)
        s.map(nom, background=[("active", c["sel"])])
    return c
