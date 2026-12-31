#!/bin/bash
# Run the tracker without Home Assistant, from a checkout of this repository.
# Requires Python 3 with Flask and Requests.
#
# The web server has no authentication and, by default, listens only on this
# machine (127.0.0.1). To reach it from another device on a trusted network,
# run it with BIND_HOST=0.0.0.0. Never forward the port to the internet.

set -euo pipefail

# Resolve this script's real directory first, so invoking it through a symlink
# (e.g. ~/bin/simple-start -> checkout/simple-start.sh) still finds the
# checkout. The relative TLS paths below stay anchored to the caller's $PWD.
SOURCE=${BASH_SOURCE[0]}
while [ -L "$SOURCE" ]; do
    SOURCE_DIR=$(cd -P "$(dirname -- "$SOURCE")" && pwd)
    SOURCE=$(readlink -- "$SOURCE")
    case "$SOURCE" in
        /*) ;;
        *) SOURCE="$SOURCE_DIR/$SOURCE" ;;
    esac
done
SCRIPT_DIR=$(cd -P "$(dirname -- "$SOURCE")" && pwd)

# Optional local settings, not committed (copy .env.example to .env).
if [ -f "$SCRIPT_DIR/.env" ]; then
    set -a
    # shellcheck disable=SC1091
    . "$SCRIPT_DIR/.env"
    set +a
fi

# Configuration
TAR1090_HOST=${TAR1090_HOST:-"192.0.2.100"}
TAR1090_PORT=${TAR1090_PORT:-"8080"}
UPDATE_INTERVAL=${UPDATE_INTERVAL:-"1"}
SHOW_HISTORY=${SHOW_HISTORY:-"true"}
MAP_CENTER_LAT=${MAP_CENTER_LAT:-"0.0"}
MAP_CENTER_LON=${MAP_CENTER_LON:-"0.0"}
MAP_ZOOM=${MAP_ZOOM:-"8"}
AUTO_CENTER=${AUTO_CENTER:-"false"}
MAP_PROVIDER=${MAP_PROVIDER:-"carto_dark"}
CARTO_API_KEY=${CARTO_API_KEY:-""}
BIND_HOST=${BIND_HOST:-"127.0.0.1"}
WEB_PORT=${WEB_PORT:-"8099"}
# WEB_PORT is handed to the web server unchanged. Reject anything that is not a
# decimal port here, or bind() fails later with a confusing traceback.
case "$WEB_PORT" in
    ''|*[!0-9]*)
        echo "❌ WEB_PORT must be a number between 1 and 65535, got: '$WEB_PORT'" >&2
        exit 1
        ;;
esac
if [ "${#WEB_PORT}" -gt 5 ] ||
   [ "$((10#$WEB_PORT))" -lt 1 ] || [ "$((10#$WEB_PORT))" -gt 65535 ]; then
    echo "❌ WEB_PORT must be between 1 and 65535, got: '$WEB_PORT'" >&2
    exit 1
fi
# Optional CSP frame-ancestors value, e.g. "'self'". Empty = no restriction.
FRAME_ANCESTORS=${FRAME_ANCESTORS:-""}
# Optional HTTPS: paths to a certificate and its key (see scripts/make-cert.sh)
WEB_TLS_CERT=${WEB_TLS_CERT:-""}
WEB_TLS_KEY=${WEB_TLS_KEY:-""}
# Resolve relative paths from where this script was started before the cd
# below, so the documented "certs/tracker.crt" keeps working.
case "$WEB_TLS_CERT" in
    ""|/*) ;;
    *) WEB_TLS_CERT="$PWD/$WEB_TLS_CERT" ;;
esac
case "$WEB_TLS_KEY" in
    ""|/*) ;;
    *) WEB_TLS_KEY="$PWD/$WEB_TLS_KEY" ;;
esac
SCHEME=http
[ -n "$WEB_TLS_CERT" ] && [ -n "$WEB_TLS_KEY" ] && SCHEME=https

# Best-effort LAN address for the startup message (Linux, then macOS)
if [ "$BIND_HOST" = "0.0.0.0" ]; then
    ADDR=$(hostname -I 2>/dev/null | awk '{print $1}' || true)
    [ -n "$ADDR" ] || ADDR=$(ipconfig getifaddr en0 2>/dev/null || true)
    [ -n "$ADDR" ] || ADDR=localhost
else
    ADDR=$BIND_HOST
fi

echo "Starting Tar1090 Aircraft Tracker..."
# Never echo credentials embedded in TAR1090_HOST (u:p@host).
LOG_HOST=${TAR1090_HOST##*@}
echo "Connecting to tar1090 at ${LOG_HOST}:${TAR1090_PORT}"
echo "Web interface will be at ${SCHEME}://${ADDR}:${WEB_PORT}"

export TAR1090_HOST TAR1090_PORT UPDATE_INTERVAL SHOW_HISTORY
export MAP_CENTER_LAT MAP_CENTER_LON MAP_ZOOM AUTO_CENTER
export MAP_PROVIDER CARTO_API_KEY BIND_HOST WEB_PORT FRAME_ANCESTORS WEB_TLS_CERT WEB_TLS_KEY

# Start the Python app
cd "$SCRIPT_DIR/tar1090/rootfs/app" || exit 1
exec python3 app.py
