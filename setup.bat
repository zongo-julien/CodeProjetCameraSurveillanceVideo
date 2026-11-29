@echo off
REM Installation du projet de videosurveillance (6GEI311). Aucun droit administrateur requis.
setlocal
cd /d "%~dp0"

echo [1/7] Recherche de Python 3.14...
set "PY="
py -3.14 --version >nul 2>&1 && set "PY=py -3.14"
if not defined PY (
    python -c "import sys; sys.exit(0 if sys.version_info[:2]==(3,14) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo ERREUR : Python 3.14 introuvable. Installer Python 3.14 puis relancer setup.bat.
    exit /b 1
)

echo [2/7] Creation de l'environnement virtuel .venv...
if not exist ".venv\Scripts\python.exe" (
    %PY% -m venv .venv || (echo ERREUR : creation de .venv impossible. & exit /b 1)
)

echo [3/7] Mise a jour de pip...
".venv\Scripts\python.exe" -m pip install --upgrade pip

echo [4/7] Installation des dependances...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo ERREUR : installation des dependances impossible, verifier la connexion Internet.
    exit /b 1
)

echo [5/7] Dependances GPU (facultatives)...
where nvidia-smi >nul 2>&1
if errorlevel 1 (
    echo Aucune carte NVIDIA detectee : le moteur NumPy sur CPU sera utilise.
) else (
    ".venv\Scripts\python.exe" -m pip install -r requirements-gpu.txt || echo AVERTISSEMENT : numba-cuda non installe, repli sur NumPy.
)

echo [6/7] Fichiers de configuration...
if not exist "config.json" copy "config.exemple.json" "config.json" >nul
if not exist "secrets.json" copy "secrets.exemple.json" "secrets.json" >nul
if not exist "journaux" mkdir "journaux"

echo [7/7] Verification...
".venv\Scripts\python.exe" -c "import sys, numpy, PIL, requests; print('Python', sys.version.split()[0], '| numpy', numpy.__version__, '| Pillow', PIL.__version__)"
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
