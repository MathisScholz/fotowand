#!/bin/zsh
# Doppelklick startet die Einlese-Station (Mac): Fotos an die Fotowand schicken
cd "$(dirname "$0")" || exit 1
export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"
uv run --offline fotowand station || { echo; read "?Fehler. Eingabetaste zum Schließen"; }
