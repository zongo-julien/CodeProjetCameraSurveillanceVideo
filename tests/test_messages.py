"""Tests du module commun : les messages doivent traverser une multiprocessing.Queue (pickle)."""
import pickle
import time
from datetime import datetime

import numpy as np

from videosurveillance import messages as m


def aller_retour(objet):
    return pickle.loads(pickle.dumps(objet))


def test_image_traverse_pickle_sans_perte():
    pixels = np.random.default_rng(0).integers(0, 256, (480, 640), dtype=np.uint8)
    image = aller_retour(m.Image(id_image=1, horodatage=time.time(), pixels=pixels))
    assert image.pixels.dtype == np.uint8
    assert image.pixels.shape == (480, 640)
    assert np.array_equal(image.pixels, pixels)


def test_messages_calcul_traversent_pickle():
    for msg in (m.ConfigCalcul(roi=(0, 0, 640, 480)), m.Reinitialiser(), m.Arret(),
                m.Pret(moteur="numpy"), m.ResultatMesure(1, 0.0, 0.05, 3.2),
                m.ErreurCalcul(None, "test")):
        assert aller_retour(msg) == msg


def test_resultat_mesure_duree_noyau_facultative():
    assert m.ResultatMesure(1, 0.0, 0.1, 2.0).duree_noyau_ms is None


def test_rapport_envoi_succes_global():
    echec = m.ResultatCanal("sms", "+1••••1234", succes=False)
    succes = m.ResultatCanal("courriel", "a•••@domaine", succes=True)
    assert not m.RapportEnvoi(1, [echec]).succes_global
    assert m.RapportEnvoi(1, [echec, succes]).succes_global


def test_evenements_derivent_de_evenement():
    for cls in (m.ImageRecue, m.EtatSurveillance, m.MoteurRetenu, m.Mesure, m.AlerteEnvoyee,
                m.AlerteEchouee, m.DetectionSansEnvoi, m.Erreur):
        assert issubclass(cls, m.Evenement)


def test_demande_alerte_ne_contient_aucun_secret():
    champs = set(m.DemandeAlerte.__dataclass_fields__)
    assert champs == {"id_alerte", "horodatage", "type_evenement", "fraction_changee"}
    assert m.DemandeAlerte(1, datetime.now(), "mouvement détecté", 0.2).fraction_changee == 0.2
