#!/bin/zsh
# Arranca o detiene el servidor para la app de Mac. Uso: launcher.sh start|stop
cd "$(dirname "$0")" || exit 1
# Las apps de Mac no heredan el PATH de la terminal (necesario para encontrar Tesseract)
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
URL="http://127.0.0.1:5057"
STATE="$HOME/Library/Caches/pdf-to-epub"
LOG="$HOME/Library/Logs/pdf-to-epub.log"
PIDFILE="$STATE/server.pid"
mkdir -p "$STATE"

running() { curl -s --max-time 1 "$URL" | grep -q "<title>PDF → EPUB</title>"; }

case "$1" in
  start)
    running && exit 0
    if [ ! -x .venv/bin/python ]; then
      { python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; } >>"$LOG" 2>&1 || exit 1
    fi
    nohup .venv/bin/python app.py >"$LOG" 2>&1 &
    echo $! >"$PIDFILE"
    for i in {1..75}; do running && exit 0; sleep 0.2; done
    echo "El servidor no arrancó. Revisa $LOG" >&2
    exit 1
    ;;
  stop)
    [ -f "$PIDFILE" ] || exit 0
    PID=$(<"$PIDFILE")
    # Solo se detiene si ese PID sigue siendo nuestro servidor
    ps -p "$PID" -o command= | grep -q "app.py" && kill "$PID"
    rm -f "$PIDFILE"
    ;;
esac
