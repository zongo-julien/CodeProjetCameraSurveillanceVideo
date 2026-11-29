"""Composant API : envoi des alertes (SMS par Twilio Messaging, courriel par SendGrid).

Le service factice est réalisé dès maintenant : il sert aux tests et aux démonstrations.
Responsable : Abdoul Razack Zongo. Référence : document « 3.0 Composantes » V2, section 2.5.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from videosurveillance.messages import DemandeAlerte, RapportEnvoi, ResultatCanal


class ServiceAlerte(ABC):
    @abstractmethod
    def envoyer(self, demande: DemandeAlerte) -> RapportEnvoi:
        """Envoie l'alerte sur les canaux actifs ; ne lève jamais d'exception réseau."""


@dataclass
class ParametresAlerte:
    canaux: list[str] = field(default_factory=list)                 # "sms", "courriel"
    identifiants: dict[str, str] = field(default_factory=dict, repr=False)
    expediteurs: dict[str, str] = field(default_factory=dict)
    destinataires: dict[str, list[str]] = field(default_factory=dict, repr=False)


class ServiceAlerteFactice(ServiceAlerte):
    """Réalisation sans réseau : enregistre les demandes, simule un succès ou un échec."""

    def __init__(self, echec_simule: str | None = None) -> None:
        self.demandes_recues: list[DemandeAlerte] = []
        self.echec_simule = echec_simule                  # None, "temporaire" ou "definitive"

    def envoyer(self, demande: DemandeAlerte) -> RapportEnvoi:
        self.demandes_recues.append(demande)
        succes = self.echec_simule is None
        resultat = ResultatCanal(canal="factice", destinataire_masque="(factice)", succes=succes,
                                 categorie_erreur=self.echec_simule)
        return RapportEnvoi(id_alerte=demande.id_alerte, resultats=[resultat], mode="factice")


class ServiceAlerteTwilio(ServiceAlerte):
    def __init__(self, parametres: ParametresAlerte) -> None:
        self.parametres = parametres

    def envoyer(self, demande: DemandeAlerte) -> RapportEnvoi:
        raise NotImplementedError("À réaliser : CanalSMS, CanalCourriel, PolitiqueReessai (section 2.5)")
