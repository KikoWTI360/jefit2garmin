#!/bin/sh
# Runs jefit2garmin every SYNC_INTERVAL_MINUTES. Each run's exit code is kept for the health check.
set -u
interval=${SYNC_INTERVAL_MINUTES:-120}
case $interval in
    ''|*[!0-9]*|0) echo "error: SYNC_INTERVAL_MINUTES must be a whole number of 1 or more" >&2; exit 2 ;;
esac
trap 'exit 0' TERM INT

while true; do
    echo "--- $(date '+%Y-%m-%d %H:%M %Z') run"
    jefit2garmin
    code=$?
    echo "$code" > /tmp/last_exit
    [ "$code" -eq 0 ] || echo "--- RUN FAILED (exit code $code); next try in $interval minutes"
    if [ -n "${TELEGRAM_BOT_TOKEN:-}" ]; then
        jefit2garmin --telegram-wait $((interval * 60)) "$code" &
        wait $!
        case $? in 0|10) continue ;; esac  # 10: an exercise was just mapped
    fi
    sleep $((interval * 60)) &
    wait $!
done
