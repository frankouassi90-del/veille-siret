@echo off
REM Rattrapage contacts complet du profil resto-na (Nouvelle-Aquitaine, ~3900 fiches).
REM Delegue au superviseur PowerShell : detecte un blocage (bug de socket
REM post-veille Windows, voir docs\superpowers\specs\2026-08-12-superviseur-
REM rattrapage-design.md) et relance automatiquement, sans intervention
REM manuelle. Peut prendre plusieurs heures. Sortie du rattrapage journalisee
REM dans rattrapage_resto_na_log.txt, evenements du superviseur dans
REM superviseur_resto-na.log (accumule, jamais tronque).
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0superviser_rattrapage.ps1" -Profil resto-na -Plafond 4000
exit /b %ERRORLEVEL%
