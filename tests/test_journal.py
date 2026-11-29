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
