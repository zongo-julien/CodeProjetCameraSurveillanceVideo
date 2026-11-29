"""Point d'entrée : python -m videosurveillance

Le garde `if __name__ == "__main__"` est obligatoire sous Windows : le processus CALCUL est
démarré par un nouvel interpréteur qui réimporte les modules.
"""
from videosurveillance.gui import FenetrePrincipale
from videosurveillance.main import Coordinateur


def principal() -> None:
    FenetrePrincipale(Coordinateur()).lancer()


if __name__ == "__main__":
    principal()
