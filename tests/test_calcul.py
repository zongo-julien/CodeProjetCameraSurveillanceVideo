"""Tests du composant CALCUL (CC8 : au moins la détection de changement entre deux images)."""
import warnings

import numpy as np
import pytest

from videosurveillance import calcul as calcul_module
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


# ------------------------------------------------------------------ moteur numba (A6)
# Sans GPU, ces tests utilisent le simulateur CUDA : set NUMBA_ENABLE_CUDASIM=1 avant pytest
# (c'est le cas dans l'intégration continue). Le simulateur exécute chaque fil en Python : les
# images sont donc petites. Sur un poste avec une carte NVIDIA, les mêmes tests tournent sur le GPU.


def _cuda_utilisable():
    try:
        from numba import cuda
        return cuda if cuda.is_available() else None
    except Exception:                                    # numba absent, bibliothèques CUDA introuvables
        return None


CUDA = _cuda_utilisable()
avec_cuda = pytest.mark.skipif(CUDA is None, reason="numba.cuda indisponible : lancer avec NUMBA_ENABLE_CUDASIM=1")


def _sequence(forme=(24, 32), n=6):
    """Fond bruité et carré clair qui se déplace : même suite d'images pour les deux moteurs."""
    generateur = np.random.default_rng(3)
    fond = generateur.integers(60, 140, forme).astype(np.int16)
    images = []
    for i in range(n):
        image = fond.copy()
        x = (i * 3) % (forme[1] // 2)
        image[forme[0] // 4:forme[0] // 2, x:x + forme[1] // 4] = 240
        image += generateur.integers(-3, 4, forme)
        images.append(np.clip(image, 0, 255).astype(np.uint8))
    return images


def _masque(forme=(24, 32)):
    k = np.zeros(forme, dtype=bool)
    k[2:forme[0] - 2, 3:forme[1] - 3] = True                     # zone d'intérêt
    k[0:6, 0:8] = False                                          # masque d'exclusion
    return k


@avec_cuda
def test_parite_numpy_numba():
    """Les deux moteurs donnent le même nombre de pixels changés, à une tolérance près au seuil (CC8)."""
    from videosurveillance.calcul import EtatDetection, MoteurNumba
    numpy, numba = MoteurNumpy(), MoteurNumba()
    etat_numpy = EtatDetection(masque_k=_masque(), seuil_pixel=25, alpha=0.05)
    etat_numba = EtatDetection(masque_k=_masque(), seuil_pixel=25, alpha=0.05)
    comptes = []
    for image in _sequence():
        attendu = numpy.compter_changements(image, etat_numpy)
        obtenu = numba.compter_changements(image, etat_numba)
        assert abs(attendu - obtenu) <= max(1, attendu // 1000)
        comptes.append(attendu)
    assert comptes[0] == 0 and all(c > 0 for c in comptes[1:])   # la suite contient de vrais changements
    assert numba.derniere_duree_noyau_ms is None or numba.derniere_duree_noyau_ms >= 0


@avec_cuda
def test_numba_initialisation_reinitialisation_et_changement_de_masque():
    from videosurveillance.calcul import EtatDetection, MoteurNumba
    moteur = MoteurNumba()
    noir, blanc = np.zeros((24, 32), dtype=np.uint8), np.full((24, 32), 255, dtype=np.uint8)
    etat = EtatDetection(masque_k=np.ones((24, 32), dtype=bool))
    assert moteur.compter_changements(noir, etat) == 0 and etat.initialisee   # étape 1 : B = L, f = 0
    assert moteur.compter_changements(blanc, etat) == 24 * 32
    etat.initialisee = False                                                   # Reinitialiser
    assert moteur.compter_changements(blanc, etat) == 0
    assert moteur.compter_changements(noir, etat) == 24 * 32
    etat.initialisee = False
    assert moteur.compter_changements(noir, etat) == 0                         # référence noire
    moitie = np.zeros((24, 32), dtype=bool)
    moitie[:, :16] = True
    etat.masque_k = moitie                                                     # ConfigCalcul : nouveau masque
    assert moteur.compter_changements(blanc, etat) == 24 * 16                  # seule la moitié est comptée


def test_choisir_numpy_demande():
    moteur, raison = calcul_module.choisir_moteur("numpy")
    assert isinstance(moteur, MoteurNumpy) and raison is None


def test_choisir_repli_si_module_cuda_indisponible(monkeypatch):
    def import_impossible():
        raise ImportError("No module named 'numba'")
    monkeypatch.setattr(calcul_module, "charger_cuda", import_impossible)
    moteur, raison = calcul_module.choisir_moteur("auto")
    assert isinstance(moteur, MoteurNumpy) and "module CUDA" in raison


class _FauxCuda:
    def __init__(self, disponible):
        self.disponible = disponible

    def is_available(self):
        return self.disponible


def test_choisir_repli_si_simulateur_ou_aucune_carte(monkeypatch):
    monkeypatch.setattr(calcul_module, "charger_cuda", lambda: _FauxCuda(True))
    monkeypatch.setattr(calcul_module, "simulateur_cuda_actif", lambda: True)
    assert "simulateur" in calcul_module.choisir_moteur("numba")[1]            # numba demandé : repli, pas d'échec
    monkeypatch.setattr(calcul_module, "simulateur_cuda_actif", lambda: False)
    monkeypatch.setattr(calcul_module, "charger_cuda", lambda: _FauxCuda(False))
    moteur, raison = calcul_module.choisir_moteur("auto")
    assert isinstance(moteur, MoteurNumpy) and "aucune carte" in raison


class _MoteurEnPanne(MoteurNumpy):
    nom = "numba"

    def __init__(self, cuda=None):
        super().__init__()

    def compter_changements(self, pixels, etat):
        raise RuntimeError("CUDA_ERROR_NO_BINARY_FOR_GPU")


class _MoteurFaux(MoteurNumpy):
    nom = "numba"

    def __init__(self, cuda=None):
        super().__init__()

    def compter_changements(self, pixels, etat):
        return super().compter_changements(pixels, etat) + 50              # résultat faux


class _MoteurJuste(MoteurNumpy):
    nom = "numba"

    def __init__(self, cuda=None):
        super().__init__()


def test_choisir_verifie_le_moteur_numba_sur_une_petite_image(monkeypatch):
    monkeypatch.setattr(calcul_module, "charger_cuda", lambda: _FauxCuda(True))
    monkeypatch.setattr(calcul_module, "simulateur_cuda_actif", lambda: False)
    monkeypatch.setattr(calcul_module, "MoteurNumba", _MoteurEnPanne)
    moteur, raison = calcul_module.choisir_moteur("auto")
    assert isinstance(moteur, MoteurNumpy) and "test du moteur numba échoué" in raison and "NO_BINARY" in raison
    monkeypatch.setattr(calcul_module, "MoteurNumba", _MoteurFaux)
    moteur, raison = calcul_module.choisir_moteur("auto")
    assert type(moteur) is MoteurNumpy and "différent de NumPy" in raison
    monkeypatch.setattr(calcul_module, "MoteurNumba", _MoteurJuste)
    moteur, raison = calcul_module.choisir_moteur("auto")
    assert isinstance(moteur, _MoteurJuste) and raison is None                 # les trois vérifications passent


class _MoteurQuiAvertit(MoteurNumpy):
    """Émet, comme numba-cuda sur une petite image, l'avertissement d'occupation de la carte."""

    nom = "numba"

    def __init__(self, autre: bool = False):
        super().__init__()
        self.autre = autre

    def compter_changements(self, pixels, etat):
        warnings.warn("Grid size 12 will likely result in GPU under-utilization due to low occupancy.",
                      RuntimeWarning)
        if self.autre:
            warnings.warn("autre avertissement", RuntimeWarning)
        return super().compter_changements(pixels, etat)


def test_verifier_parite_masque_l_avertissement_de_la_petite_image():
    """Constat du labo (7 déc.) : la petite image du test de parité occupe peu la carte, et numba-cuda
    le signale à chaque Démarrer. Cet avertissement est masqué ; les autres restent visibles."""
    with warnings.catch_warnings(record=True) as recus:
        warnings.simplefilter("always")
        assert calcul_module.verifier_parite(_MoteurQuiAvertit()) is None
    assert recus == []
    with warnings.catch_warnings(record=True) as recus:
        warnings.simplefilter("always")
        assert calcul_module.verifier_parite(_MoteurQuiAvertit(autre=True)) is None
    assert {str(r.message) for r in recus} == {"autre avertissement"}
