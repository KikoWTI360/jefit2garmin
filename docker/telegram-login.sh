#!/bin/sh
# Asks for the Telegram bot's token, writes it to .env and links your chat. Run it in a terminal.
set -eu
PATH=$PATH:/usr/local/bin  # where docker is on Synology
cd "$(dirname "$0")/.."
[ -t 0 ] || { echo "error: run this in a terminal" >&2; exit 2; }
[ -f .env ] || { echo "error: no .env here; copy .env.example first" >&2; exit 2; }

trap 'stty echo' EXIT INT TERM
stty -echo
printf 'Token dato da @BotFather (non si vede mentre lo incolli): '
read -r TOKEN
stty echo
echo
TOKEN=$(printf %s "$TOKEN" | tr -d '[:space:]')
printf %s "$TOKEN" | grep -Eq '^[0-9]+:[A-Za-z0-9_-]{30,}$' ||
    { echo "error: non sembra un token di BotFather; nulla e' cambiato" >&2; exit 2; }

umask 077
export TOKEN
awk -v q="'" '
    /^TELEGRAM_BOT_TOKEN=/ { print "TELEGRAM_BOT_TOKEN=" q ENVIRON["TOKEN"] q; done = 1; next }
    { print }
    END { if (!done) print "\nTELEGRAM_BOT_TOKEN=" q ENVIRON["TOKEN"] q }' .env > .env.new
mv .env.new .env
unset TOKEN
echo "Salvato in .env"

docker stop jefit2garmin > /dev/null 2>&1 || true  # two readers of one bot get in each other's way
docker compose run --rm cli --telegram-pair || echo "Collegamento non riuscito: rilancia questo comando." >&2
docker compose up -d || true  # restarts the scheduler, if it is enabled, with the new token
