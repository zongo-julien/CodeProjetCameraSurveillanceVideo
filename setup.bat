@echo off
REM Installation du projet de videosurveillance (6GEI311). Aucun droit administrateur requis.
REM Le script peut etre relance sans danger : il ne refait que ce qui manque et n'ecrase jamais
REM config.json ni secrets.json. Etapes : document 3.0 Composantes, section 5.
setlocal
cd /d "%~dp0"

REM Un PYTHONPATH ou un PYTHONHOME herite du poste peut empecher Python de demarrer : c'est le cas
REM observe au laboratoire le 7 decembre 2026 (PYTHONPATH vers une ancienne installation). Ils sont
REM ignores pendant ce script seulement.
set "PYTHONPATH="
set "PYTHONHOME="

echo [1/8] Recherche de Python 3.14...
REM Chaque candidat doit executer du code, pas seulement afficher sa version : au laboratoire,
REM un Python 3.14 incomplet repondait a --version mais ne demarrait pas.
set "PY="
set "VERIF=import sys; sys.exit(0 if sys.version_info[:2] == (3, 14) else 1)"
set "PY_UTILISATEUR=%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
py -3.14 -c "%VERIF%" >nul 2>&1 && set "PY=py -3.14"
if not defined PY if exist "%PY_UTILISATEUR%" (
    "%PY_UTILISATEUR%" -c "%VERIF%" >nul 2>&1 && set PY="%PY_UTILISATEUR%"
)
if not defined PY (
    python -c "%VERIF%" >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo ERREUR : Python 3.14 introuvable ou inutilisable sur ce poste.
    echo   Installer Python 3.14 64 bits pour l'utilisateur courant, sans droits administrateur,
    echo   depuis https://www.python.org/downloads/windows/ en suivant readme.txt, section 1.
    echo   Puis ouvrir une nouvelle invite de commandes et relancer setup.bat.
    exit /b 1
)
echo   Python retenu : %PY%

echo [2/8] Creation de l'environnement virtuel .venv...
if not exist ".venv\Scripts\python.exe" (
    %PY% -m venv .venv || (echo ERREUR : creation de .venv impossible. & exit /b 1)
)

echo [3/8] Mise a jour de pip...
".venv\Scripts\python.exe" -m pip install --upgrade pip

echo [4/8] Installation des dependances...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo ERREUR : installation des dependances impossible, verifier la connexion Internet.
    exit /b 1
)

echo [5/8] Dependances GPU (facultatives)...
where nvidia-smi >nul 2>&1
if errorlevel 1 (
    echo Aucune carte NVIDIA detectee : le moteur NumPy sur CPU sera utilise.
) else (
    ".venv\Scripts\python.exe" -m pip install -r requirements-gpu.txt || echo AVERTISSEMENT : numba-cuda non installe, repli sur NumPy.
)

echo [6/8] Fichiers de configuration...
if not exist "config.json" copy "config.exemple.json" "config.json" >nul
if not exist "secrets.json" copy "secrets.exemple.json" "secrets.json" >nul

echo [7/8] Dossier du journal...
if not exist "journaux" mkdir "journaux"

echo [8/8] Verification...
".venv\Scripts\python.exe" -c "import sys, numpy, numba, PIL, requests; print('Python', sys.version.split()[0], '| numpy', numpy.__version__, '| numba', numba.__version__, '| Pillow', PIL.__version__)"
if errorlevel 1 (
    echo ERREUR : verification echouee.
    exit /b 1
)

echo.
echo Installation terminee.
echo   Lancer l'application : .venv\Scripts\python -m videosurveillance
echo   Lancer les tests     : .venv\Scripts\python -m pytest
echo   Interface seule      : .venv\Scripts\python -m outils.faux_coordinateur
echo Remplir secrets.json (jamais versionne) avant d'utiliser la camera ou les alertes reelles.
endlocal
