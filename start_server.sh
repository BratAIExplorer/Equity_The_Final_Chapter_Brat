#!/usr/bin/env bash
# Start the bot on a Linux server with PM2 (auto-restart + start on reboot) and install the watchman.
# Run from the project folder AFTER .env is in place:   bash start_server.sh
set -euo pipefail
cd "$(dirname "$0")"
DIR="$(pwd)"

[ -f .env ] || { echo "STOP: .env is missing in $DIR"; exit 1; }
[ -x .venv/bin/python ] || { python3 -m venv .venv; }
.venv/bin/pip install -q -r requirements.txt
umask 077
chmod 700 .
chmod 600 .env
for f in macd_bot_state.json macd_bot.log MACD_Signals.xlsx trade_diary.csv; do [ -f "$f" ] && chmod 600 "$f"; done

pm2 describe brat-equity-bot >/dev/null 2>&1 \
  && pm2 restart brat-equity-bot \
  || pm2 start macd_excel_bot.py --name brat-equity-bot --interpreter "$DIR/.venv/bin/python" --cwd "$DIR"
pm2 save

# Watchman: every 10 minutes, Monday-Friday (it works out India time itself). Added only once.
LINE="*/10 * * * 1-5 cd $DIR && .venv/bin/python watchdog.py >> watchdog.log 2>&1"
if ! CURRENT="$(crontab -l 2>&1)"; then
  case "$CURRENT" in *"no crontab"*) CURRENT="" ;; *) echo "STOP: cannot read crontab"; exit 1 ;; esac
fi
if ! grep -qF "$DIR && .venv/bin/python watchdog.py" <<<"$CURRENT"; then
  printf '%s\n' "$CURRENT" > "/root/crontab.bak-brat-$(date +%F)"
  printf '%s\n%s\n' "$CURRENT" "$LINE" | sed '/^$/d' | crontab -
fi

.venv/bin/python watchdog.py --test
echo "Started. Logs: pm2 logs brat-equity-bot"
