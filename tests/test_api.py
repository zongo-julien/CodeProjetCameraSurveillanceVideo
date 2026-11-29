"""Tests du composant API. Le service factice est réalisé ; le service Twilio est à venir."""
from datetime import datetime

import pytest

from videosurveillance.api import ServiceAlerteFactice
from videosurveillance.messages import DemandeAlerte


def demande(n=1):
    return DemandeAlerte(n, datetime(2026, 11, 28, 14, 5, 12), "mouvement détecté", 0.18)


def test_factice_enregistre_les_demandes():
    service = ServiceAlerteFactice()
    rapport = service.envoyer(demande(1))
    assert service.demandes_recues == [demande(1)]
    assert rapport.succes_global and rapport.mode == "factice"


@pytest.mark.parametrize("echec", ["temporaire", "definitive"])
def test_factice_simule_un_echec(echec):
    rapport = ServiceAlerteFactice(echec_simule=echec).envoyer(demande())
    assert not rapport.succes_global
    assert rapport.resultats[0].categorie_erreur == echec


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : ServiceAlerteTwilio (réponses HTTP simulées)")
def test_twilio_reessaie_seulement_les_erreurs_temporaires():
    """429 et 5xx : 2 nouveaux essais (2 s, puis 5 s) ; 400, 401, 403, 404 : aucun."""


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : masquage des destinataires dans le rapport")
def test_destinataires_masques_dans_le_rapport():
    """Exemples attendus : +1••••••1234 et a•••@domaine."""
