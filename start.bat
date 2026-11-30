@echo off
rem Doppelklick startet die Fotowand (Windows)
chcp 65001 >nul
cd /d "%~dp0"
uv run --offline fotowand start
if errorlevel 1 pause
