Systeme de videosurveillance · Projet de conception 6GEI311 (UQAC, automne 2026)
Equipe titans : Zongo T Julien , Zongo A T Razack

1. Prerequis
   - Windows, avec Python 3.14 (version standard, 64 bits). Version testee : Python 3.14.10.
   - Acces a Internet vers PyPI pendant l'installation (environ 70 Mo, plus environ 700 Mo
     pour le GPU si une carte NVIDIA est presente).
   - Dossier du projet accessible en ecriture. Aucun droit administrateur n'est necessaire.
   - Facultatif : carte NVIDIA avec un pilote compatible CUDA 12 (nvidia-smi affiche
     « CUDA Version: 12.x » ou plus). Sans carte, le calcul se fait avec NumPy sur le CPU.

   Si le poste n'a pas de Python 3.14 qui fonctionne (cas observe au laboratoire : Python
   present dans C:\APPS\Python mais incomplet), l'installer pour l'utilisateur courant :
     a. Telecharger « Windows installer (64-bit) » de Python 3.14 sur
        https://www.python.org/downloads/windows/
     b. Dans l'installateur, choisir « Customize installation » ;
        decocher « py launcher » (sinon un compte administrateur est demande), puis Next ;
        laisser « Install Python 3.14 for all users » decoche, puis Install.
        Python s'installe dans %LOCALAPPDATA%\Programs\Python\Python314.
     c. Ouvrir une nouvelle invite de commandes. setup.bat trouve ce Python tout seul.

2. Installation
   Double-cliquer sur setup.bat, ou dans une invite de commandes a la racine du projet :
       setup.bat
   Le script (8 etapes) cherche Python 3.14, cree .venv, installe les dependances figees
   (requirements.txt), ajoute numba-cuda (requirements-gpu.txt) si nvidia-smi est present,
   copie config.exemple.json et secrets.exemple.json s'ils manquent, cree le dossier journaux,
   puis verifie l'installation. Il peut etre relance sans danger.

3. Lancement
   Application complete     : .venv\Scripts\python -m videosurveillance
   Tests                    : .venv\Scripts\python -m pytest
   Interface seule (simulee): .venv\Scripts\python -m outils.faux_coordinateur
   Gain du GPU (ENF-P2)     : .venv\Scripts\python -m outils.mesure_moteurs
                              (option --url <adresse d'une image JPEG> pour des images de camera)

4. Premiere configuration
   a. Laisser le mode d'alerte « factice » pour un premier essai : aucun SMS ni courriel n'est envoye.
   b. Donner l'adresse d'une image fixe JPEG de la camera (url_camera), par exemple pour une
      camera Axis : http://<adresse>/axis-cgi/jpg/image.cgi?resolution=640x480
      Si la camera demande un mot de passe, choisir l'authentification basic ou digest.
   c. Saisir les identifiants (camera, Twilio, SendGrid) et les destinataires dans l'ecran
      de configuration de l'application, puis passer au mode d'alerte reel.

   config.json  : parametres (URL de la camera, intervalle, seuils, moteur, canaux).
   secrets.json : identifiant et mot de passe de la camera, cles Twilio et SendGrid,
                  destinataires. Ce fichier n'est JAMAIS versionne (voir .gitignore).
   Ne jamais ecrire un secret dans le code, un courriel, un commit ou une capture d'ecran.

5. Depannage
   - « Python 3.14 introuvable ou inutilisable » : voir la section 1.
   - Erreur au demarrage de Python (« No module named 'encodings' », « Could not find platform
     independent libraries ») : une variable PYTHONPATH du poste pointe vers une autre
     installation. setup.bat l'ignore ; pour l'application, taper d'abord : set PYTHONPATH=
   - Moteur NumPy affiche au lieu de numba : normal sans carte NVIDIA. La raison du repli est
     affichee dans l'interface et ecrite dans le journal.
   - Camera indisponible : verifier l'adresse et le reseau, par exemple avec
       curl -i "<adresse de l'image>" -o NUL
     La reponse attendue est 200 avec Content-Type: image/jpeg. La surveillance continue et
     reessaie a chaque intervalle.
   - Envoi d'alerte echoue : verifier les cles et les destinataires dans l'ecran de
     configuration ; le detail est dans journaux\videosurveillance.log.

6. Structure
   videosurveillance/  messages.py (contrats communs), main.py, camera.py, calcul.py,
                       api.py, gui.py, configuration.py, journal.py
   outils/             faux_coordinateur.py (developpement de la GUI sans MAIN),
                       essai_alertes.py (essai reel des alertes), mesure_moteurs.py (gain du GPU)
   tests/              un fichier par composant ; les tests « a_realiser » sont ignores
                       tant que le composant n'est pas ecrit
   journaux/           journal d'execution (cree par setup.bat ou au lancement, non versionne)

7. Regles de dependance (verifiees par tests/test_contrats.py)
   gui     -> main (IControle), messages
   main    -> camera, calcul, api, messages, configuration, journal (jamais gui ni tkinter)
   calcul  -> numpy, numba, messages (jamais tkinter ni requests)
   camera  -> requests, Pillow, numpy, messages
   api     -> requests, messages

8. Conventions
   PEP 8, identifiants en francais sans accents, unite dans le nom (delai_s, duree_ms).
   Message de commit : « composant : action a l'infinitif », par exemple
   « calcul : realiser le moteur NumPy ».
