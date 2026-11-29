"""Tests du composant CALCUL (CC8 : au moins la détection de changement entre deux images)."""
import numpy as np
import pytest

from videosurveillance.calcul import construire_masque
from videosurveillance.messages import ConfigCalcul


def test_masque_k_zone_et_exclusion():
    k = construire_masque(ConfigCalcul(roi=(100, 50, 200, 100), masques=[(100, 50, 50, 20)]))
    assert k.shape == (480, 640) and k.dtype == bool
    assert k.sum() == 200 * 100 - 50 * 20
    assert not k[60, 120] and k[100, 250] and not k[0, 0]


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : MoteurNumpy")
def test_deux_images_identiques_donnent_une_fraction_nulle():
    """Première image : initialisation, f = 0 ; même image ensuite : f = 0."""


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : MoteurNumpy")
def test_un_rectangle_ajoute_est_detecte():
    """Un rectangle de 60 x 120 pixels ajouté dans la zone d'intérêt donne une fraction proche de 7200 / N_K."""


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : MoteurNumpy")
def test_pas_de_debordement_uint8():
    """Pixels à 10 contre référence à 20 : différence de 10, et non 246."""


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : MoteurNumba (simulateur CUDA : NUMBA_ENABLE_CUDASIM=1)")
def test_parite_numpy_numba():
    """Les deux moteurs donnent le même nombre de pixels changés, à une tolérance près au seuil."""
