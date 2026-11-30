#!/bin/zsh
# Doppelklick startet die Fotowand (Mac)
cd "$(dirname "$0")" || exit 1
export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"
uv run --offline fotowand start || { echo; read "?Fehler. Eingabetaste zum Schließen"; }
