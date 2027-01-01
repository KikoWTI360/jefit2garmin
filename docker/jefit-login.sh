#!/bin/sh
# Asks for the Jefit username and password and writes them to .env. Run it in a terminal.
set -eu
cd "$(dirname "$0")/.."
[ -t 0 ] || { echo "error: run this in a terminal" >&2; exit 2; }
[ -f .env ] || { echo "error: no .env here; copy .env.example first" >&2; exit 2; }

printf 'Jefit username: '
read -r JEFIT_U
trap 'stty echo' EXIT INT TERM
stty -echo
printf 'Jefit password (not shown): '
read -r JEFIT_P
stty echo
echo
[ -n "$JEFIT_U" ] && [ -n "$JEFIT_P" ] || { echo "error: empty; nothing changed" >&2; exit 2; }
case "$JEFIT_U$JEFIT_P" in
    *"'"*) echo "error: a ' can't be written to .env; nothing changed" >&2; exit 2 ;;
esac

umask 077
export JEFIT_U JEFIT_P
# ENVIRON, unlike awk -v, leaves backslashes alone
awk -v q="'" '
    /^JEFIT_USERNAME=/ { print "JEFIT_USERNAME=" q ENVIRON["JEFIT_U"] q; next }
    /^JEFIT_PASSWORD=/ { print "JEFIT_PASSWORD=" q ENVIRON["JEFIT_P"] q; next }
    { print }' .env > .env.new
mv .env.new .env
echo "Saved in .env"
