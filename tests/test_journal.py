"""Tests du journal : aucun identifiant en clair (ENF-S4)."""
import logging

from videosurveillance import journal


def test_identifiants_masques_dans_une_url(tmp_path):
    j = logging.getLogger("videosurveillance.test")
    j.handlers.clear()
    fichier = tmp_path / "test.log"
    h = logging.FileHandler(fichier, encoding="utf-8")
    h.setFormatter(logging.Formatter(journal.FORMAT))
    h.addFilter(journal.FiltreSecrets())
    j.addHandler(h)
    j.setLevel(logging.INFO)
    journal.inscrire(j, logging.WARNING, "CAMERA", "erreur", "url=http://admin:motdepasse@10.0.0.5/image.jpg")
    h.close()
    texte = fichier.read_text(encoding="utf-8")
    assert "motdepasse" not in texte and "admin" not in texte
    assert "http://***:***@10.0.0.5/image.jpg" in texte
    assert "| WARNING | CAMERA | erreur |" in texte


def _journal_de_test(tmp_path, formateur):
    j = logging.getLogger("videosurveillance.test2")
    j.handlers.clear()
    j.propagate = False
    fichier = tmp_path / "test2.log"
    h = logging.FileHandler(fichier, encoding="utf-8")
    h.setFormatter(formateur)
    h.addFilter(journal.FiltreSecrets())
    j.addHandler(h)
    j.setLevel(logging.INFO)
    return j, h, fichier


def test_entree_sans_source_ni_evenement(tmp_path):
    """Un appel direct à logging (sans extra) ne doit pas provoquer d'erreur de formatage."""
    j, h, fichier = _journal_de_test(tmp_path, journal.Formateur())
    j.info("message libre")
    h.close()
    assert "| INFO | MAIN | - | message libre" in fichier.read_text(encoding="utf-8")


def test_secrets_masques_dans_les_arguments(tmp_path):
    j, h, fichier = _journal_de_test(tmp_path, logging.Formatter(journal.FORMAT))
    j.warning("url=%s, mot_de_passe=%s", "http://admin:secret123@10.0.0.5/image.jpg", "hunter2",
              extra={"source": "CAMERA", "evenement": "erreur"})
    j.info("en-tetes=%s", {"Authorization": "Bearer SG.abcdefghijkl.mnopqrstuvwx"},
           extra={"source": "API", "evenement": "envoi"})
    h.close()
    texte = fichier.read_text(encoding="utf-8")
    for secret in ("admin", "secret123", "hunter2", "SG.abcdefghijkl"):
        assert secret not in texte
    assert "http://***:***@10.0.0.5/image.jpg" in texte and "mot_de_passe=***" in texte


def test_trace_d_exception_masquee(tmp_path):
    j, h, fichier = _journal_de_test(tmp_path, journal.Formateur())
    try:
        raise ConnectionError("echec pour http://admin:secret123@10.0.0.5/image.jpg")
    except ConnectionError:
        j.exception("requete echouee")
    h.close()
    assert "secret123" not in fichier.read_text(encoding="utf-8")


def test_masquer_laisse_les_details_ordinaires():
    ligne = "id=9, fraction=0.182, decision=ALERTE, destinataire=+1••••••1234, code=201"
    assert journal.masquer(ligne) == ligne
    assert journal.masquer("cle_api=abc, twilio_cle_secret: 'xyz'") == "cle_api=***, twilio_cle_secret: '***'"
