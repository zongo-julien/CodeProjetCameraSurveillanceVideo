"""Composant GUI : interface Tkinter (onglets Configuration et Surveillance).

La GUI ne dépend que de IControle et des événements de messages.py. Pour la développer
sans MAIN, lancer : python -m outils.faux_coordinateur
Responsable : Julien Zongo. Référence : document « 3.0 Composantes » V2, section 2.6.
"""
from __future__ import annotations

import queue
import tkinter as tk
from tkinter import ttk

from videosurveillance.main import IControle
from videosurveillance.messages import Evenement

PERIODE_MS = 100          # lecture des événements toutes les 100 ms
MAX_PAR_PASSAGE = 50      # borne le temps passé à chaque passage


class FenetrePrincipale:
    """Point de départ : fenêtre et deux onglets vides, lecture périodique des événements."""

    def __init__(self, coordinateur: IControle) -> None:
        self.coordinateur = coordinateur
        self.racine = tk.Tk()
        self.racine.title("Système de vidéosurveillance")
        self.racine.protocol("WM_DELETE_WINDOW", self._sur_fermeture)

        onglets = ttk.Notebook(self.racine)
        self.onglet_surveillance = ttk.Frame(onglets, padding=10)
        self.onglet_configuration = ttk.Frame(onglets, padding=10)
        onglets.add(self.onglet_surveillance, text="Surveillance")
        onglets.add(self.onglet_configuration, text="Configuration")
        onglets.pack(fill="both", expand=True)

        # À remplacer par OngletControle et OngletConfiguration (section 2.6).
        barre = ttk.Frame(self.onglet_surveillance)
        barre.pack(anchor="w")
        ttk.Button(barre, text="Démarrer", command=self.coordinateur.demarrer).pack(side="left")
        ttk.Button(barre, text="Arrêter", command=self.coordinateur.arreter).pack(side="left", padx=6)
        self.dernier_evenement = ttk.Label(self.onglet_surveillance, text="Aucun événement reçu")
        self.dernier_evenement.pack(anchor="w", pady=8)
        ttk.Label(self.onglet_configuration, text="Onglet Configuration : à réaliser").pack(anchor="w")

    def lancer(self) -> None:
        self.racine.after(PERIODE_MS, self._lire_evenements)
        self.racine.mainloop()

    def _lire_evenements(self) -> None:
        for _ in range(MAX_PAR_PASSAGE):
            try:
                evt = self.coordinateur.evenements.get_nowait()
            except queue.Empty:
                break
            self._traiter(evt)
        self.racine.after(PERIODE_MS, self._lire_evenements)

    def _traiter(self, evt: Evenement) -> None:
        # À remplacer par la distribution vers les onglets (tableau des événements).
        self.dernier_evenement.config(text=f"Dernier événement : {type(evt).__name__}")

    def _sur_fermeture(self) -> None:
        self.coordinateur.fermer()
        self.racine.destroy()
