Systeme de videosurveillance · Projet de conception 6GEI311 (UQAC, automne 2026)
Equipe : Zongo T Julien (GUI, configuration, CAMERA, API), Zongo A T Razack (CALCUL, MAIN, installation)
Conception : docs/3.0-Composantes_6GEI311_V2.1.pdf
Claude Code : regles dans CLAUDE.md, prompts dans docs/PROMPTS_CLAUDE_CODE.md

1. Installation (Windows, Python 3.14)
   Double-cliquer sur setup.bat, ou dans un terminal a la racine du projet :
       setup.bat
   Le script cree .venv, installe les dependances, ajoute numba-cuda si une carte NVIDIA
   est detectee, puis copie config.exemple.json et secrets.exemple.json s'ils manquent.

2. Lancement
   Application complete     : .venv\Scripts\python -m videosurveillance
   Interface seule (simulee): .venv\Scripts\python -m outils.faux_coordinateur
   Tests                    : .venv\Scripts\python -m pytest

3. Configuration et secrets
   config.json  : parametres (URL de la camera, intervalle, seuils, moteur, canaux).
   secrets.json : identifiant et mot de passe de la camera, cles Twilio et SendGrid,
                  destinataires. Ce fichier n'est JAMAIS versionne (voir .gitignore).
   Ne jamais ecrire un secret dans le code, un courriel, un commit ou une capture d'ecran.

4. Structure
   videosurveillance/  messages.py (contrats communs), main.py, camera.py, calcul.py,
                       api.py, gui.py, configuration.py, journal.py
   outils/             faux_coordinateur.py (developpement de la GUI sans MAIN)
   tests/              un fichier par composant ; les tests « a_realiser » sont ignores
                       tant que le composant n'est pas ecrit
   journaux/           journal d'execution (cree au lancement, non versionne)

5. Regles de dependance (verifiees par tests/test_contrats.py)
   gui     -> main (IControle), messages
   main    -> camera, calcul, api, messages, configuration, journal (jamais gui ni tkinter)
   calcul  -> numpy, numba, messages (jamais tkinter ni requests)
   camera  -> requests, Pillow, numpy, messages
   api     -> requests, messages

6. Conventions
   PEP 8, identifiants en francais sans accents, unite dans le nom (delai_s, duree_ms).
   Message de commit : « composant : action a l'infinitif », par exemple
   « calcul : realiser le moteur NumPy ».
