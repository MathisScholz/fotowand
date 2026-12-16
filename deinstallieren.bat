@echo off
rem Doppelklick entfernt die Fotowand von diesem Laptop (Windows). Fragt vorher nach.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deinstallieren.ps1" %* & exit /b
