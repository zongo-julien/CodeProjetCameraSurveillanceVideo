"""Tests du composant CAMERA, avec des réponses HTTP simulées (aucune caméra réelle nécessaire)."""
import io

import numpy as np
import pytest
import requests
from PIL import Image

from videosurveillance.camera import (Camera, CameraInjoignable, DelaiDepasse, ErreurHTTP, FormatInattendu,
                                      ImageIllisible, ParametresCamera)


def jpeg(largeur=640, hauteur=480, couleur=(120, 60, 200)) -> bytes:
    tampon = io.BytesIO()
    Image.new("RGB", (largeur, hauteur), couleur).save(tampon, format="JPEG")
    return tampon.getvalue()


class FausseReponse:
    """Imite requests.Response en mode flux : code, en-têtes, iter_content, close."""

    def __init__(self, code=200, type_contenu="image/jpeg", corps=b"", blocs=None):
        self.status_code = code
        self.headers = {"Content-Type": type_contenu} if type_contenu else {}
        self._blocs = blocs if blocs is not None else [corps[i:i + 4096] for i in range(0, len(corps), 4096)]
        self.blocs_lus = 0
        self.fermee = False

    def iter_content(self, chunk_size=1):
        for bloc in self._blocs:
            self.blocs_lus += 1
            yield bloc

    def close(self):
        self.fermee = True


class FausseSession:
    def __init__(self, reponse=None, exception=None):
        self.reponse, self.exception, self.appels = reponse, exception, []

    def get(self, url, **kwargs):
        self.appels.append((url, kwargs))
        if self.exception:
            raise self.exception
        return self.reponse


def camera_avec(reponse=None, exception=None) -> Camera:
    camera = Camera(ParametresCamera())
    camera.session = FausseSession(reponse, exception)
    return camera


def flux_sans_fin():
    while True:
        yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + b"\xff\xd8" + b"\x00" * 1000


def test_mot_de_passe_absent_de_la_representation():
    p = ParametresCamera(authentification="digest", utilisateur="u", mot_de_passe="secret-de-test")
    assert "secret-de-test" not in repr(p)


def test_image_jpeg_valide():
    """Réponse 200, image/jpeg 640 x 480 : ImageAcquise avec pixels_gris uint8 (480, 640)."""
    corps = jpeg()
    camera = camera_avec(FausseReponse(corps=corps))
    image = camera.acquerir("http://camera.local/image.jpg", 1.0)

    assert image.pixels_gris.dtype == np.uint8
    assert image.pixels_gris.shape == (480, 640)
    assert image.pixels_gris.flags["C_CONTIGUOUS"]
    assert image.image_couleur.mode == "RGB" and image.image_couleur.size == (640, 480)
    assert image.taille_origine == (640, 480) and not image.redimensionnee
    assert image.taille_octets == len(corps)
    assert not image.image_repetee and image.duree_ms >= 0
    url, kwargs = camera.session.appels[0]
    assert kwargs["stream"] is True and kwargs["timeout"] == 1.0
    assert camera.session.reponse.fermee


def test_image_repetee_detectee():
    corps = jpeg()
    camera = camera_avec(FausseReponse(corps=corps))
    assert not camera.acquerir("http://c/i.jpg", 1.0).image_repetee
    camera.session.reponse = FausseReponse(corps=corps)
    assert camera.acquerir("http://c/i.jpg", 1.0).image_repetee
    camera.session.reponse = FausseReponse(corps=jpeg(couleur=(0, 0, 0)))
    assert not camera.acquerir("http://c/i.jpg", 1.0).image_repetee


def test_page_html_rejetee():
    """text/html : FormatInattendu, message « Cette URL renvoie une page web »."""
    camera = camera_avec(FausseReponse(type_contenu="text/html; charset=utf-8", corps=b"<html></html>"))
    with pytest.raises(FormatInattendu) as erreur:
        camera.acquerir("http://camera.local/", 1.0)
    assert "Cette URL renvoie une page web" in erreur.value.message_operateur
    assert camera.session.reponse.blocs_lus == 0


def test_flux_mjpeg_rejete():
    """multipart/x-mixed-replace : FormatInattendu, sans lire le reste du flux."""
    reponse = FausseReponse(type_contenu="multipart/x-mixed-replace; boundary=frame", blocs=flux_sans_fin())
    camera = camera_avec(reponse)
    with pytest.raises(FormatInattendu) as erreur:
        camera.acquerir("http://camera.local/video.mjpg", 1.0)
    assert "flux vidéo" in erreur.value.message_operateur
    assert reponse.blocs_lus == 0 and reponse.fermee


def test_flux_mal_annonce_borne_par_le_delai():
    """Un flux annoncé comme image/jpeg ne bloque pas au-delà de delai_s."""
    def octets_sans_fin():
        yield b"\xff\xd8"
        while True:
            yield b"\x00" * 1000

    reponse = FausseReponse(blocs=octets_sans_fin())
    camera = camera_avec(reponse)
    with pytest.raises((DelaiDepasse, FormatInattendu)):  # échéance ou plafond de 5 Mo, le premier atteint
        camera.acquerir("http://camera.local/video", 0.05)
    assert reponse.fermee


def test_autre_taille_redimensionnee():
    """Image 1280 x 720 : redimensionnee vrai, image ramenée à 640 x 480."""
    camera = camera_avec(FausseReponse(corps=jpeg(1280, 720)))
    image = camera.acquerir("http://camera.local/image.jpg", 1.0)
    assert image.redimensionnee
    assert image.taille_origine == (1280, 720)
    assert image.image_couleur.size == (640, 480)
    assert image.pixels_gris.shape == (480, 640)


@pytest.mark.parametrize("code", [401, 403])
def test_acces_refuse(code):
    """Code 401 : ErreurHTTP, message sur l'authentification de la caméra."""
    camera = camera_avec(FausseReponse(code=code, type_contenu="text/html"))
    with pytest.raises(ErreurHTTP) as erreur:
        camera.acquerir("http://camera.local/image.jpg", 1.0)
    assert "authentification de la caméra" in erreur.value.message_operateur


def test_autres_codes_http():
    with pytest.raises(ErreurHTTP, match="Adresse introuvable"):
        camera_avec(FausseReponse(code=404)).acquerir("http://c/x.jpg", 1.0)
    with pytest.raises(ErreurHTTP, match=r"code 500"):
        camera_avec(FausseReponse(code=500)).acquerir("http://c/x.jpg", 1.0)


def test_signature_non_jpeg_rejetee_malgre_l_en_tete():
    camera = camera_avec(FausseReponse(type_contenu="image/jpeg", corps=b"\x89PNG\r\n\x1a\n" + b"\x00" * 100))
    with pytest.raises(FormatInattendu, match="pas une image JPEG"):
        camera.acquerir("http://c/x.jpg", 1.0)


def test_image_tronquee_illisible():
    camera = camera_avec(FausseReponse(corps=jpeg()[:500]))
    with pytest.raises(ImageIllisible):
        camera.acquerir("http://c/x.jpg", 1.0)


def test_erreurs_reseau():
    with pytest.raises(DelaiDepasse):
        camera_avec(exception=requests.exceptions.ConnectTimeout()).acquerir("http://c/x.jpg", 1.0)
    with pytest.raises(CameraInjoignable):
        camera_avec(exception=requests.exceptions.ConnectionError()).acquerir("http://c/x.jpg", 1.0)


def test_authentification_configuree_dans_la_session():
    camera = Camera(ParametresCamera(authentification="digest", utilisateur="u", mot_de_passe="p"))
    assert isinstance(camera.session.auth, requests.auth.HTTPDigestAuth)
    assert camera.session.headers["Accept"] == "image/jpeg"
    assert Camera(ParametresCamera()).session.auth is None
