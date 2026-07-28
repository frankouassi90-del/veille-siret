@echo off
REM Flux national des immatriculations françaises — exécuté chaque matin à 5h.
REM Collecte incrémentale (dateDernierTraitementUniteLegale) dès la 2e exécution.
REM --horizon 60 : inclut les créations à venir, déjà enregistrées avant ouverture.
setlocal
set PY=C:\Users\frank\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe
set SCRIPT=%~dp0veille_prospection.py

"%PY%" "%SCRIPT%" --profil national --dept FR --jours 10 --horizon 60 --sans-bodacc --entreprises-seules --max-enrichissement 0 --score-min 0 --purge-suivi 180 --sans-recherche-contact
exit /b %ERRORLEVEL%
