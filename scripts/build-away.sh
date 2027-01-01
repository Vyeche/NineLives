#!/usr/bin/env bash
# build-away.sh — test, build and install the report behind `kitty-away` (tools/away, written in
# Blood). Optional: NineLives works without it. Downloads nothing; needs Blood 0.0.30 and Clang 16+
# (on ARM: Clang 18+, or Apple Clang 17+).
#   bash scripts/build-away.sh            install to ~/.local/share/ninelives/away
#   bash scripts/build-away.sh FOLDER     put the program in FOLDER instead
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-${XDG_DATA_HOME:-$HOME/.local/share}/ninelives/away}"
case "$OUT" in /*) ;; *) OUT="$PWD/$OUT" ;; esac     # (we change folders below)
BLOOD="$(command -v blood || true)"
[ -n "$BLOOD" ] || BLOOD="$HOME/.blood/bin/blood"
[ -x "$BLOOD" ] || { echo "Blood isn't installed: https://github.com/anomalyco/blood (this needs 0.0.30)" >&2; exit 1; }
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
# its own copy and work store: nothing is left in the repo or in your other Blood projects' store
cp -R "$REPO/tools/away" "$WORK/away"
export BLOOD_DB="$WORK/store" BLOOD_OFFLINE=1
cd "$WORK/away"
"$BLOOD" load . >/dev/null
"$BLOOD" check
"$BLOOD" lint
"$BLOOD" test
"$BLOOD" build away.main --release -o "$WORK/ninelives-away"
mkdir -p "$OUT"
install -m 755 "$WORK/ninelives-away" "$OUT/ninelives-away"
HOME_OF_IT="${XDG_DATA_HOME:-$HOME/.local/share}/ninelives/away"
if [ "$OUT" = "$HOME_OF_IT" ]; then echo "Installed $OUT/ninelives-away. Turn the history on with: kitty-away on"
else echo "Built $OUT/ninelives-away. kitty-away looks for it in $HOME_OF_IT: run this without a folder to install it there."; fi
