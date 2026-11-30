"""Tests du composant CALCUL (CC8 : au moins la détection de changement entre deux images)."""
import numpy as np
import pytest

from videosurveillance.calcul import CalculDetection, MoteurNumpy, construire_masque, lisser_3x3
from videosurveillance.messages import ConfigCalcul, Image


def _calcul(**parametres) -> CalculDetection:
    config = ConfigCalcul(roi=parametres.pop("roi", (0, 0, 640, 480)), **parametres)
    return CalculDetection(MoteurNumpy(), config)


def _image(pixels, id_image=1, horodatage=0.0) -> Image:
    return Image(id_image=id_image, horodatage=horodatage, pixels=pixels)


def test_masque_k_zone_et_exclusion():
    k = construire_masque(ConfigCalcul(roi=(100, 50, 200, 100), masques=[(100, 50, 50, 20)]))
    assert k.shape == (480, 640) and k.dtype == bool
    assert k.sum() == 200 * 100 - 50 * 20
    assert not k[60, 120] and k[100, 250] and not k[0, 0]


def test_lissage_3x3_bords_et_interieur():
    """Moyenne des voisins disponibles : une image constante reste constante, même au bord."""
    assert np.allclose(lisser_3x3(np.full((480, 640), 77, dtype=np.uint8)), 77.0)
    x = np.zeros((480, 640), dtype=np.uint8)
    x[0, 0] = 36
    lisse = lisser_3x3(x)
    assert lisse.dtype == np.float32
    assert lisse[0, 0] == pytest.approx(9.0)      # coin : 4 voisins
    assert lisse[1, 1] == pytest.approx(4.0)      # intérieur : 9 voisins
    assert lisse[2, 2] == 0.0


def test_deux_images_identiques_donnent_une_fraction_nulle():
    """Première image : initialisation, f = 0 ; même image ensuite : f = 0."""
    rng = np.random.default_rng(0)
    pixels = rng.integers(0, 256, size=(480, 640), dtype=np.uint8)
    calcul = _calcul()
    premier = calcul.traiter(_image(pixels, 1, 10.0))
    assert premier.fraction_changee == 0.0 and calcul.etat.initialisee
    assert calcul.etat.reference.dtype == np.float32 and calcul.etat.reference.shape == (480, 640)
    second = calcul.traiter(_image(pixels.copy(), 2, 11.0))
    assert second.fraction_changee == 0.0
    assert (second.id_image, second.horodatage) == (2, 11.0)
    assert second.duree_calcul_ms >= 0.0 and second.duree_noyau_ms is None


def test_un_rectangle_ajoute_est_detecte():
    """Un rectangle de 60 x 120 pixels ajouté dans la zone d'intérêt donne une fraction proche de 7200 / N_K."""
    calcul = _calcul(roi=(100, 100, 400, 300))
    n_k = 400 * 300
    fond = np.full((480, 640), 50, dtype=np.uint8)
    calcul.traiter(_image(fond))
    avec_objet = fond.copy()
    avec_objet[200:260, 250:370] = 200
    f = calcul.traiter(_image(avec_objet, 2, 1.0)).fraction_changee
    # Le lissage étale le bord du rectangle d'au plus un pixel : entre 60 x 120 et 62 x 122.
    assert 7200 / n_k <= f <= 62 * 122 / n_k


def test_le_masque_exclut_le_changement():
    """Un changement situé dans un masque d'exclusion (ou hors zone) n'est pas compté."""
    calcul = _calcul(roi=(0, 0, 640, 480), masques=[(0, 0, 200, 40)])
    fond = np.zeros((480, 640), dtype=np.uint8)
    calcul.traiter(_image(fond))
    horodatage = fond.copy()
    horodatage[5:30, 5:190] = 255
    assert calcul.traiter(_image(horodatage, 2, 1.0)).fraction_changee == 0.0


def test_pas_de_debordement_uint8():
    """Pixels à 10 contre référence à 20 : différence de 10, et non 246."""
    calcul = _calcul(seuil_pixel=25)
    calcul.traiter(_image(np.full((480, 640), 20, dtype=np.uint8)))
    assert calcul.traiter(_image(np.full((480, 640), 10, dtype=np.uint8), 2, 1.0)).fraction_changee == 0.0
    calcul.configurer(ConfigCalcul(roi=(0, 0, 640, 480), seuil_pixel=5, alpha=0.05))
    # Référence à 19,5 après la mise à jour : |10 - 19,5| = 9,5 > 5 partout.
    assert calcul.traiter(_image(np.full((480, 640), 10, dtype=np.uint8), 3, 2.0)).fraction_changee == 1.0


def test_moyenne_glissante_et_alpha_un():
    """B <- (1 - α) B + α L après la mesure ; avec α = 1, la référence est l'image précédente."""
    calcul = _calcul(alpha=0.25)
    calcul.traiter(_image(np.full((480, 640), 100, dtype=np.uint8)))
    calcul.traiter(_image(np.full((480, 640), 200, dtype=np.uint8), 2, 1.0))
    assert np.allclose(calcul.etat.reference, 125.0)
    calcul.configurer(ConfigCalcul(roi=(0, 0, 640, 480), alpha=1.0))
    assert calcul.etat.initialisee                    # Config ne réinitialise pas la référence
    calcul.traiter(_image(np.full((480, 640), 200, dtype=np.uint8), 3, 2.0))
    assert np.allclose(calcul.etat.reference, 200.0)


def test_reinitialiser_prend_l_image_suivante_comme_reference():
    calcul = _calcul()
    calcul.traiter(_image(np.zeros((480, 640), dtype=np.uint8)))
    calcul.reinitialiser()
    blanc = np.full((480, 640), 255, dtype=np.uint8)
    assert calcul.traiter(_image(blanc, 2, 1.0)).fraction_changee == 0.0
    assert calcul.traiter(_image(blanc, 3, 2.0)).fraction_changee == 0.0


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : MoteurNumba (simulateur CUDA : NUMBA_ENABLE_CUDASIM=1)")
def test_parite_numpy_numba():
    """Les deux moteurs donnent le même nombre de pixels changés, à une tolérance près au seuil."""
