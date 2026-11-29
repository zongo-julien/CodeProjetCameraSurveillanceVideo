"""Tests du composant CAMERA, avec des réponses HTTP simulées (aucune caméra réelle nécessaire)."""
import pytest

from videosurveillance.camera import ParametresCamera


def test_mot_de_passe_absent_de_la_representation():
    p = ParametresCamera(authentification="digest", utilisateur="u", mot_de_passe="secret-de-test")
    assert "secret-de-test" not in repr(p)


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : Camera.acquerir")
def test_image_jpeg_valide():
    """Réponse 200, image/jpeg 640 x 480 : ImageAcquise avec pixels_gris uint8 (480, 640)."""


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : Camera.acquerir")
def test_page_html_rejetee():
    """text/html : FormatInattendu, message « Cette URL renvoie une page web »."""


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : Camera.acquerir")
def test_flux_mjpeg_rejete():
    """multipart/x-mixed-replace : FormatInattendu, sans lire le reste du flux."""


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : Camera.acquerir")
def test_autre_taille_redimensionnee():
    """Image 1280 x 720 : redimensionnee vrai, image ramenée à 640 x 480."""


@pytest.mark.a_realiser
@pytest.mark.skip(reason="à réaliser : Camera.acquerir")
def test_acces_refuse():
    """Code 401 : ErreurHTTP, message sur l'authentification de la caméra."""
