"""Essai réel des alertes : envoie UNE alerte d'essai par Twilio et/ou SendGrid.

À lancer à la main depuis la racine du projet (ne fait pas partie de pytest) :
    python -m outils.essai_alertes --sms --courriel
    python -m outils.essai_alertes --courriel --oui        (sans confirmation)
    python -m outils.essai_alertes --sms --modele-essai sms_internal_alerts   (compte d'essai Twilio)

Les identifiants et les destinataires sont lus dans secrets.json par GestionnaireConfig.
Aucune valeur de secrets.json n'est affichée : seulement les champs définis ou absents,
les destinataires masqués et le rapport d'envoi, aussi inscrit (masqué) dans
journaux/videosurveillance.log. Chaque envoi réel consomme du crédit.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime

from videosurveillance import journal
from videosurveillance.api import (PREFIXES, SECRETS_COURRIEL, SECRETS_SMS, ParametresAlerte, ServiceAlerteTwilio,
                                   etat_champ, masquer_destinataire)
from videosurveillance.configuration import GestionnaireConfig
from videosurveillance.messages import DemandeAlerte

DIAGNOSTICS = {
    "defini": lambda cle: "défini",
    "vide": lambda cle: "VIDE : à remplir",
    "modele": lambda cle: "ENTRE < > : remplacer par la vraie valeur, sans les chevrons",
    "format": lambda cle: ("FORMAT INATTENDU : adresse de courriel attendue" if cle == "courriel_expediteur"
                           else "FORMAT INATTENDU : doit commencer par " + " ou ".join(PREFIXES[cle])),
}


def main(arguments: list[str] | None = None) -> int:
    lecteur = argparse.ArgumentParser(description="Envoie une alerte d'essai réelle (Twilio, SendGrid).")
    lecteur.add_argument("--sms", action="store_true", help="envoyer par SMS (Twilio)")
    lecteur.add_argument("--courriel", action="store_true", help="envoyer par courriel (SendGrid)")
    lecteur.add_argument("--modele-essai", metavar="NOM",
                         help="compte d'essai Twilio : modèle prédéfini à envoyer (remplace twilio_modele_essai)")
    lecteur.add_argument("--oui", action="store_true", help="ne pas demander de confirmation")
    args = lecteur.parse_args(arguments)
    canaux = [c for c, actif in (("sms", args.sms), ("courriel", args.courriel)) if actif]
    if not canaux:
        lecteur.error("choisir au moins --sms ou --courriel")

    gestionnaire = GestionnaireConfig()
    if not gestionnaire.fichier_secrets.exists():
        print(f"Fichier introuvable : {gestionnaire.fichier_secrets.name} (copier secrets.exemple.json).")
        return 2
    try:
        secrets = gestionnaire.charger_secrets()
    except Exception as exc:                              # noqa: BLE001 : ne pas afficher le contenu
        print(f"secrets.json illisible ({type(exc).__name__}).")
        return 2
    parametres = ParametresAlerte.depuis({"canaux": canaux}, secrets)
    if args.modele_essai is not None:
        parametres.modele_essai_sms = args.modele_essai.strip()

    print("Champs de secrets.json (valeurs jamais affichées) :")
    for canal, champs in (("sms", SECRETS_SMS), ("courriel", SECRETS_COURRIEL)):
        if canal in canaux:
            for cle in champs:
                print(f"  {cle:28} {DIAGNOSTICS[etat_champ(cle, secrets.get(cle))](cle)}")
    for canal in canaux:
        masques = [masquer_destinataire(d) for d in parametres.destinataires.get(canal, [])]
        print(f"Destinataires {canal} : {', '.join(masques) or 'aucun'}")
    if "sms" in canaux:
        modele = parametres.modele_essai_sms
        print(f"Texte du SMS : {'modèle d’essai Twilio ' + modele if modele else 'texte libre (compte payant)'}")

    if not args.oui:
        reponse = input("Envoyer une alerte d'essai réelle maintenant ? (o/n) ").strip().lower()
        if reponse not in ("o", "oui"):
            print("Annulé, rien n'a été envoyé.")
            return 1

    demande = DemandeAlerte(id_alerte=0, horodatage=datetime.now().replace(microsecond=0),
                            type_evenement="mouvement détecté", fraction_changee=0.18)
    journal.configurer()                                  # résultat aussi inscrit dans journaux/videosurveillance.log
    rapport = ServiceAlerteTwilio(parametres).envoyer(demande)

    print("\nRapport d'envoi :")
    for r in rapport.resultats:
        etat = "OK   " if r.succes else "ÉCHEC"
        print(f"  {etat} {r.canal:8} {r.destinataire_masque:20} code={r.code_http} essais={r.nombre_essais} "
              f"catégorie={r.categorie_erreur or '-'} durée={r.duree_ms / 1000:.1f} s")
        if r.message:
            print(f"        {r.message}")
    print(f"Succès global : {'oui' if rapport.succes_global else 'non'} "
          "(« accepté par le service », la réception n'est pas confirmée).")
    return 0 if rapport.succes_global else 1


if __name__ == "__main__":
    sys.exit(main())
