@echo off
rem Doppelklick startet die Einlese-Station (Windows): Karten kopieren und an die Fotowand schicken
chcp 65001 >nul
cd /d "%~dp0"
uv run --offline fotowand station
if errorlevel 1 pause
