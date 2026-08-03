@echo off
REM Rattrapage contacts complet du profil resto-na (Nouvelle-Aquitaine, ~3900 fiches).
REM Tache ponctuelle (schtasks /sc once), independante de la session Claude qui l'a lancee.
REM Peut prendre plusieurs heures. Sortie journalisee dans rattrapage_resto_na_log.txt.
setlocal
set PY=C:\Users\frank\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe
set SCRIPT=%~dp0veille_prospection.py

"%PY%" "%SCRIPT%" --profil resto-na --rattrapage-contacts --max-recherche-contact 4000 > "%~dp0rattrapage_resto_na_log.txt" 2>&1
exit /b %ERRORLEVEL%
