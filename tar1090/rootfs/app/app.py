#!/usr/bin/env python3

import os
import re
import sys
import json
import math
import time
import signal
import ssl
import ipaddress
import logging
import threading
from collections import deque
from datetime import datetime
from urllib.parse import urlsplit

import requests
from flask import Flask, jsonify, request, send_from_directory

# The UI lives at <rootfs>/var/www/tar1090: /var/www/tar1090 in the image,
# tar1090/rootfs/var/www/tar1090 when run from a checkout (simple-start.sh).
STATIC_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', 'var', 'www', 'tar1090'))

# Create Flask app with support for Home Assistant ingress. static_url_path=''
# serves every file under the static folder from the site root.
class _App(Flask):
    def get_send_file_max_age(self, name):
        # Vendored Leaflet/MapLibre (~1.3 MB, version-pinned) would otherwise
        # be revalidated per file on every page load; let browsers reuse them
        # for a day. The app's own files keep revalidating.
        if name and name.replace(os.sep, '/').startswith('vendor/'):
            return 86400
        return super().get_send_file_max_age(name)


app = _App(__name__, static_folder=STATIC_DIR, static_url_path='')

# Configure logging. Per-poll and per-request messages are DEBUG so the
# Supervisor log is not flooded; connection changes are logged at INFO/WARNING.
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
logging.getLogger('werkzeug').setLevel(logging.WARNING)

# Configuration from environment variables with options.json fallback
OPTIONS_PATH = '/data/options.json'
SECRET_KEYS = {'CARTO_API_KEY'}
_options = None


def _load_options():
    """Read /data/options.json once; an unreadable file counts as empty."""
    global _options
    if _options is None:
        try:
            with open(OPTIONS_PATH, 'r') as f:
                loaded = json.load(f)
            _options = loaded if isinstance(loaded, dict) else {}
        except (OSError, ValueError):
            _options = {}
    return _options


def get_config_value(key, default, value_type=str):
    """Get a configuration value from env vars or options.json.

    Missing, empty or null values and values that fail type conversion fall
    back to the default.
    """
    value = os.getenv(key.upper())
    source = 'environment'
    if value is None or value in ('', 'null'):
        value = _load_options().get(key.lower())
        source = 'options.json'
    if value is None or value in ('', 'null'):
        return default

    try:
        if value_type == int:
            value = int(value)
        elif value_type == float:
            value = float(value)
            if not math.isfinite(value):  # "nan"/"inf" would serialise as invalid JSON
                raise ValueError("not a finite number")
        elif value_type == bool:
            value = str(value).lower() in ('true', '1', 'yes', 'on')
        else:
            value = str(value)
    except (TypeError, ValueError):
        logger.warning(f"Invalid value for {key} from {source}: {value!r}; using default {default!r}")
        return default

    shown = '<set>' if key.upper() in SECRET_KEYS else value
    logger.info(f"Read {key} from {source}: {shown}")
    return value


_HOSTNAME_RE = re.compile(r'[A-Za-z0-9._-]+|[0-9A-Fa-f:.]+')


def build_tar1090_url(raw_host, port):
    """Build the aircraft.json URL from the configured host and port.

    Accepts a bare host as well as values such as "http://host",
    "https://host" or "host:8080" that users commonly paste in; a port in the
    host wins, and an https URL without a port defaults to 443 rather than to
    tar1090_port (which is normally 8080).
    """
    raw = str(raw_host or '').strip()
    scheme = 'http'
    host = host_port = None
    path = ''
    try:
        host = str(ipaddress.IPv6Address(raw))  # bare IPv6 literal
    except ValueError:
        try:
            parts = urlsplit(raw if '://' in raw else 'http://' + raw)
        except ValueError:
            pass
        else:
            host, host_port, path = parts.hostname, parts.port, parts.path
            if parts.scheme == 'https':
                scheme = 'https'
            elif parts.scheme != 'http':
                logger.error(f"tar1090_host {raw!r} uses unsupported scheme "
                             f"{parts.scheme!r}; using http")

    valid_host = bool(host and _HOSTNAME_RE.fullmatch(host))
    if not valid_host:
        logger.error(f"tar1090_host {raw!r} is not a valid host name or IP address")
        host, path = raw, ''
    elif '://' in raw and path not in ('', '/'):
        logger.warning(f"tar1090_host {raw!r} includes a path; using {host!r}")

    if host_port is not None:
        if host_port != port:
            logger.warning(f"Using port {host_port} from tar1090_host instead of tar1090_port {port}")
        port = host_port
    elif '://' in raw and scheme == 'https':
        if port != 443:
            logger.warning(f"tar1090_host {raw!r} is https without a port; "
                           f"using 443 instead of tar1090_port {port}")
        port = 443

    if valid_host and ':' in host:  # IPv6 literal
        host = f"[{host}]"
    return f"{scheme}://{host}:{port}/data/aircraft.json"


TAR1090_HOST = get_config_value('TAR1090_HOST', '192.0.2.100')
TAR1090_PORT = get_config_value('TAR1090_PORT', 8080, int)
UPDATE_INTERVAL = max(1, get_config_value('UPDATE_INTERVAL', 1, int))
SHOW_HISTORY = get_config_value('SHOW_HISTORY', True, bool)
AUTO_CENTER = get_config_value('AUTO_CENTER', False, bool)
MAP_PROVIDER = get_config_value('MAP_PROVIDER', 'carto_dark')
CARTO_API_KEY = get_config_value('CARTO_API_KEY', '')
MAP_CENTER_LAT = get_config_value('MAP_CENTER_LAT', 54.7023, float)
MAP_CENTER_LON = get_config_value('MAP_CENTER_LON', -3.2765, float)
MAP_ZOOM = get_config_value('MAP_ZOOM', 8, int)
# Listener address and port. The add-on is reached through ingress on 5000;
# standalone runs (simple-start.sh) may override them.
BIND_HOST = get_config_value('BIND_HOST', '0.0.0.0')
PORT = get_config_value('WEB_PORT', 5000, int)
# Optional HTTPS for standalone runs: set both to certificate and key file
# paths. Unset means plain HTTP. (The add-on is reached through ingress.)
TLS_CERT = get_config_value('WEB_TLS_CERT', '').strip()
TLS_KEY = get_config_value('WEB_TLS_KEY', '').strip()
# Cap on concurrent standalone HTTPS connections. Each connection costs a
# thread and a TLS session; a client that opens many and stalls the handshake
# must not be able to grow the process without bound.
TLS_MAX_CONNECTIONS = 64

TAR1090_URL = build_tar1090_url(TAR1090_HOST, TAR1090_PORT)

# Upper bound on a single aircraft.json body. A busy feeder produces well
# under 1 MB; anything far larger is a misconfiguration (e.g. an aggregator).
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
HISTORY_LENGTH = 12  # snapshots kept for /api/history; the UI does not use them
# Memory cap for /api/history: at most one snapshot per HISTORY_MIN_SPACING
# seconds, none for a feed with more than HISTORY_MAX_AIRCRAFT aircraft, and
# at most HISTORY_MAX_BYTES of snapshot JSON in total. A busy feed would
# otherwise keep 12 x 4 MB bodies for an endpoint the UI never reads.
HISTORY_MIN_SPACING = 5
HISTORY_MAX_AIRCRAFT = 2000
HISTORY_MAX_BYTES = 8 * 1024 * 1024
# Data older than this is treated as stale: the API stops serving aircraft
# and health reports "degraded".
STALE_AFTER = max(10, 3 * UPDATE_INTERVAL + 5)

# Global variables to store aircraft data
aircraft_data = {"aircraft": [], "now": 0, "messages": 0}
aircraft_history = deque()  # bounded by HISTORY_LENGTH and HISTORY_MAX_BYTES
history_bytes = deque()  # serialized size of each aircraft_history entry
last_success = None  # time.monotonic() of the last good fetch
last_history = None  # time.monotonic() of the last stored history snapshot
data_lock = threading.Lock()

# Per-aircraft flight paths for the UI's trail toggle, recorded server-side so
# a browser that opens the map (or turns trails on) sees where each aircraft
# has been, like tar1090's own tracks. A point is kept when the aircraft has
# moved and TRAIL_MIN_SPACING seconds have passed; aircraft unseen for
# TRAIL_EXPIRE seconds are dropped.
TRAIL_MAX_POINTS = 720
TRAIL_MIN_SPACING = 5
TRAIL_EXPIRE = 300
# Memory cap for the trails cache, like HISTORY_MAX_AIRCRAFT for the history
# deque: a feed with many one-off hexes must not grow it without bound.
TRAILS_MAX_AIRCRAFT = 2000
# Upper bound on the points /api/trails serializes in one response. At 2000
# aircraft x 720 points the JSON would be tens of megabytes; the endpoint
# therefore serves only aircraft in the current feed, newest-seen first, and
# stops at this many points.
TRAILS_MAX_TOTAL_POINTS = 200000
trails = {}  # hex -> {"points": [[lat, lon], ...], "last_point": t, "seen": t}

# One keep-alive connection to tar1090 for the poller, instead of a new TCP
# connection (and socket left in TIME_WAIT) every UPDATE_INTERVAL. Only the
# poller thread uses it.
_session = requests.Session()


_HEX_RE = re.compile(r'~?[0-9a-f]{6}')


def valid_position(ac):
    """True if the record has a numeric lat in -90..90 and lon in -180..180."""
    lat, lon = ac.get('lat'), ac.get('lon')
    if isinstance(lat, bool) or isinstance(lon, bool):
        return False
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return False
    return -90 <= lat <= 90 and -180 <= lon <= 180


def sanitize_aircraft_data(data):
    """Return data if it looks like tar1090's aircraft.json, else None.

    Records that are not objects or have no valid ICAO hex are dropped. A bad
    lat/lon pair is removed from its record, so the aircraft stays listed
    without a position.
    """
    if not isinstance(data, dict) or not isinstance(data.get('aircraft'), list):
        return None
    clean = []
    for ac in data['aircraft']:
        if not isinstance(ac, dict):
            continue
        hex_id = ac.get('hex')
        if not isinstance(hex_id, str) or not _HEX_RE.fullmatch(hex_id.strip().lower()):
            continue
        if ('lat' in ac or 'lon' in ac) and not valid_position(ac):
            ac = {k: v for k, v in ac.items() if k not in ('lat', 'lon')}
        clean.append(ac)
    data['aircraft'] = clean
    return data


def record_history(data):
    """Store one /api/history snapshot; call with data_lock held.

    Keeps at most HISTORY_LENGTH snapshots and HISTORY_MAX_BYTES of JSON in
    total, dropping the oldest first. A single snapshot larger than the whole
    budget is skipped rather than evicting every other snapshot.
    """
    size = len(json.dumps(data, separators=(',', ':')).encode('utf-8'))
    if size > HISTORY_MAX_BYTES:
        logger.debug("Not storing a %d-byte history snapshot (cap %d)",
                     size, HISTORY_MAX_BYTES)
        return
    aircraft_history.append(data)
    history_bytes.append(size)
    while (len(aircraft_history) > HISTORY_LENGTH
           or sum(history_bytes) > HISTORY_MAX_BYTES):
        aircraft_history.popleft()
        history_bytes.popleft()


def record_trails(aircraft, now):
    """Add the latest positions to the trails; call with data_lock held."""
    for ac in aircraft:
        hex_id = str(ac.get('hex', '')).strip().lower()
        if not hex_id or not valid_position(ac):
            continue
        lat, lon = ac['lat'], ac['lon']
        trail = trails.setdefault(hex_id, {"points": [], "last_point": 0, "seen": now})
        trail["seen"] = now
        points = trail["points"]
        point = [round(lat, 5), round(lon, 5)]
        if points and points[-1] == point:
            continue
        if points and now - trail["last_point"] < TRAIL_MIN_SPACING:
            points[-1] = point  # keep the newest position without adding a point
            continue
        points.append(point)
        trail["last_point"] = now
        if len(points) > TRAIL_MAX_POINTS:
            del points[0]
    for hex_id in [h for h, t in trails.items() if now - t["seen"] > TRAIL_EXPIRE]:
        del trails[hex_id]
    # Evict the aircraft seen longest ago if the cap is exceeded, so one-off
    # hexes cannot grow the cache beyond TRAILS_MAX_AIRCRAFT.
    excess = len(trails) - TRAILS_MAX_AIRCRAFT
    if excess > 0:
        oldest = sorted(trails.items(), key=lambda item: item[1]["seen"])
        for hex_id, _ in oldest[:excess]:
            del trails[hex_id]


def _reject_non_finite(token):
    """json.loads parse_constant hook: NaN/Infinity literals are invalid JSON."""
    raise ValueError(f"non-finite number {token!r} in tar1090 response")


def contains_non_finite(value):
    """True if value holds a float that is NaN or infinite (e.g. 1e309)."""
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(contains_non_finite(v) for v in value.values())
    if isinstance(value, list):
        return any(contains_non_finite(v) for v in value)
    return False


def fetch_aircraft_data():
    """Fetch aircraft data from tar1090. Returns (data, error)."""
    try:
        # A keep-alive connection that tar1090 closed can fail one poll; that is
        # absorbed: STALE_AFTER >= 10 s spans several poll intervals.
        # Redirects are not followed: a tar1090 host must not be able to
        # steer the poller to another URL.
        with _session.get(TAR1090_URL, timeout=5, stream=True,
                          allow_redirects=False) as response:
            if 300 <= response.status_code < 400:
                return None, f"tar1090 answered with a redirect (HTTP {response.status_code}), which is not followed"
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                body += chunk
                if len(body) > MAX_RESPONSE_BYTES:
                    return None, f"response larger than {MAX_RESPONSE_BYTES} bytes"
        data = json.loads(body, parse_constant=_reject_non_finite)
        if contains_non_finite(data):
            # 1e309 parses to inf without calling parse_constant, so the
            # finiteness walk is required as well as the parse hook.
            return None, "tar1090 response contains a non-finite number"
        data = sanitize_aircraft_data(data)
    except (requests.exceptions.RequestException, ValueError) as e:
        return None, str(e)
    if data is None:
        return None, "response is not a tar1090 aircraft.json object"
    return data, None


def data_age():
    """Seconds since the last successful fetch, or None if there was none."""
    return None if last_success is None else time.monotonic() - last_success


def data_is_stale():
    age = data_age()
    return age is None or age > STALE_AFTER


def update_aircraft_data():
    """Background thread to continuously update aircraft data"""
    global aircraft_data, last_success, last_history

    connected = None
    next_run = time.monotonic()
    while True:
        try:
            new_data, error = fetch_aircraft_data()
        except Exception as e:  # keep the poller alive whatever happens
            new_data, error = None, f"unexpected error: {e}"

        if new_data is not None:
            # Add timestamp for history tracking
            new_data['timestamp'] = datetime.now().isoformat()
            with data_lock:
                aircraft_data = new_data
                last_success = time.monotonic()
                if (SHOW_HISTORY and len(new_data['aircraft']) <= HISTORY_MAX_AIRCRAFT
                        and (last_history is None
                             or last_success - last_history >= HISTORY_MIN_SPACING)):
                    record_history(new_data)
                    last_history = last_success
                record_trails(new_data['aircraft'], last_success)
            count = len(new_data['aircraft'])
            if connected is not True:
                logger.info(f"Receiving data from tar1090 at {TAR1090_URL} ({count} aircraft)")
            logger.debug(f"Updated aircraft data: {count} aircraft")
            connected = True
        else:
            if connected is not False:
                logger.warning(f"Cannot get data from tar1090 at {TAR1090_URL}: {error}")
            logger.debug(f"Fetch failed: {error}")
            connected = False

        # Fixed-rate schedule; if a slow fetch overran, start again right away
        next_run += UPDATE_INTERVAL
        delay = next_run - time.monotonic()
        if delay < 0:
            next_run = time.monotonic()
            delay = 0
        time.sleep(delay)


# Content Security Policy for the UI. Basemaps load from Carto (vector style,
# tiles, sprites, fonts) and Esri; MapLibre runs its tile workers from blob:
# URLs. Inline styles are needed for Leaflet markers and popups. By default
# there is no frame-ancestors: the page is embedded by HA ingress and by
# dashboard iframes. Set FRAME_ANCESTORS (for example 'self') to restrict
# who may embed it, e.g. for a standalone run.
_FRAME_ANCESTORS_RE = re.compile(r"[A-Za-z0-9:/.*' -]+")


def sanitize_frame_ancestors(value):
    """Return value if it is a safe frame-ancestors list, else empty.

    The value is interpolated into the Content-Security-Policy header, so
    only the characters used by origins and 'self' are accepted.
    """
    value = (value or '').strip()
    if value and not _FRAME_ANCESTORS_RE.fullmatch(value):
        logger.warning("Ignoring FRAME_ANCESTORS: it contains characters that are not allowed")
        return ''
    return value


FRAME_ANCESTORS = sanitize_frame_ancestors(get_config_value('FRAME_ANCESTORS', ''))

CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob: https://*.cartocdn.com https://server.arcgisonline.com",
    "connect-src 'self' https://*.cartocdn.com",
    "worker-src 'self' blob:",
    "child-src blob:",
    "font-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'none'",
] + ([f"frame-ancestors {FRAME_ANCESTORS}"] if FRAME_ANCESTORS else []))


@app.after_request
def add_security_headers(response):
    response.headers.setdefault('Content-Security-Policy', CONTENT_SECURITY_POLICY)
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    return response


# API routes - both with and without /api/ prefix for compatibility
@app.route('/aircraft', methods=['GET'])
@app.route('/api/aircraft', methods=['GET'])
def get_aircraft():
    """Get current aircraft data (no aircraft while tar1090 is unreachable)"""
    with data_lock:
        stale = data_is_stale()
        data = dict(aircraft_data, stale=stale)
    if stale:
        data['aircraft'] = []
    return jsonify(data)


@app.route('/aircraft/history', methods=['GET'])
@app.route('/api/aircraft/history', methods=['GET'])
@app.route('/api/history', methods=['GET'])
def get_aircraft_history():
    """Get aircraft history data; ?limit=N returns only the newest N records"""
    if not SHOW_HISTORY:
        return jsonify({"error": "History not enabled"}), 400

    limit = None
    if 'limit' in request.args:
        try:
            limit = int(request.args['limit'])
        except ValueError:
            limit = -1
        if limit < 0:
            return jsonify({"error": "limit must be a whole number, 0 or more"}), 400
    with data_lock:
        if limit is None:
            history = list(aircraft_history)
        elif limit > 0:
            history = list(aircraft_history)[-limit:]
        else:
            history = []
    return jsonify({"history": history})


@app.route('/trails', methods=['GET'])
@app.route('/api/trails', methods=['GET'])
def get_trails():
    """Flight path of every aircraft seen recently, as {hex: [[lat, lon], ...]}"""
    with data_lock:
        if data_is_stale():
            return jsonify({"trails": {}, "stale": True})
        # Only aircraft in the current feed get a trail: the map has no marker
        # for any other hex, so those points would just be bytes on the wire.
        # Newest-seen first, then stop at TRAILS_MAX_TOTAL_POINTS.
        current = {str(ac.get('hex', '')).strip().lower()
                   for ac in aircraft_data.get('aircraft', [])}
        candidates = sorted(
            ((hex_id, trail) for hex_id, trail in trails.items()
             if hex_id in current and len(trail["points"]) > 1),
            key=lambda item: item[1]["seen"], reverse=True)
        data = {}
        budget = TRAILS_MAX_TOTAL_POINTS
        for hex_id, trail in candidates:
            if budget <= 0:
                break
            points = trail["points"][-budget:]
            data[hex_id] = list(points)
            budget -= len(points)
    return jsonify({"trails": data, "stale": False})


@app.route('/config', methods=['GET'])
@app.route('/api/config', methods=['GET'])
def get_config():
    """Get addon configuration.

    carto_api_key is returned on purpose: the browser needs it to request
    Carto tiles, so it is a client-side key (restrict it by domain at Carto).
    """
    return jsonify({
        "update_interval": UPDATE_INTERVAL,
        "show_history": SHOW_HISTORY,
        "auto_center": AUTO_CENTER,
        "map_provider": MAP_PROVIDER,
        "carto_api_key": CARTO_API_KEY,
        "map_center_lat": MAP_CENTER_LAT,
        "map_center_lon": MAP_CENTER_LON,
        "map_zoom": MAP_ZOOM,
        # The UI uses these to size its own trail buffer and sample rate
        # instead of hard-coding copies that drift from the add-on's.
        "trail_max_points": TRAIL_MAX_POINTS,
        "trail_min_spacing": TRAIL_MIN_SPACING
    })


@app.route('/health', methods=['GET'])
@app.route('/api/health', methods=['GET'])
def health_check():
    """Health check endpoint: "degraded" while tar1090 data is stale"""
    with data_lock:
        stale = data_is_stale()
        age = data_age()
        count = 0 if stale else len(aircraft_data.get('aircraft', []))
        now = aircraft_data.get('now', 0)
    return jsonify({
        "status": "degraded" if stale else "healthy",
        "tar1090_reachable": not stale,
        "seconds_since_last_data": None if age is None else round(age, 1),
        "timestamp": datetime.now().isoformat(),
        "aircraft_count": count,
        "last_update": now
    })


@app.route('/stats', methods=['GET'])
@app.route('/api/stats', methods=['GET'])
def get_stats():
    """Get statistics about the service"""
    with data_lock:
        stale = data_is_stale()
        current_aircraft = [] if stale else aircraft_data.get('aircraft', [])

        # Calculate some basic stats
        aircraft_with_position = [a for a in current_aircraft if valid_position(a)]
        aircraft_with_callsign = [a for a in current_aircraft
                                  if isinstance(a.get('flight'), str) and a['flight'].strip()]

        stats = {
            "total_aircraft": len(current_aircraft),
            "aircraft_with_position": len(aircraft_with_position),
            "aircraft_with_callsign": len(aircraft_with_callsign),
            "last_update": aircraft_data.get('now', 0),
            "messages_total": aircraft_data.get('messages', 0),
            "history_records": len(aircraft_history) if SHOW_HISTORY else 0,
            "stale": stale
        }

    return jsonify(stats)


@app.route('/')
def index():
    """Serve the main page"""
    return send_from_directory(app.static_folder, 'index.html')


@app.route('/ping')
def ping():
    """Simple ping endpoint for ingress health check"""
    return "pong"


def _handle_sigterm(signum, frame):
    sys.exit(0)


def tls_warnings(bind_host, cert, key, addon=False):
    """Plain-language startup notes about HTTPS (empty list = nothing to say)."""
    if bool(cert) != bool(key):
        return ["WEB_TLS_CERT and WEB_TLS_KEY must both be set to turn on "
                "HTTPS; only one is set."]
    if cert or addon:
        return []
    if bind_host in ('127.0.0.1', '::1', 'localhost'):
        return []
    return [f"Serving plain HTTP on {bind_host}: the page and the Carto key "
            "it contains can be read on the network. Set WEB_TLS_CERT and "
            "WEB_TLS_KEY to serve HTTPS."]


def make_tls_server(flask_app, host, port, cert, key,
                    max_connections=TLS_MAX_CONNECTIONS):
    """Return a wsgiref HTTPS server, or raise OSError / ssl.SSLError.

    Each connection is wrapped in its own thread with a handshake timeout, so
    a client that stalls during the handshake cannot block the others. At most
    max_connections are served at once; further connections are closed at
    once, so a TLS flood cannot create unbounded threads. HTTP/1.1 keep-alive
    lets one connection serve many polls (one handshake instead of one per
    request).
    """
    import socket
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import (WSGIServer, WSGIRequestHandler,
                                       make_server)

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)

    class QuietHandler(WSGIRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, fmt, *args):
            logger.debug("%s - %s", self.client_address[0], fmt % args)

        def handle(self):
            try:
                super().handle()
            except (ConnectionError, ssl.SSLError) as e:
                # A client closing an idle keep-alive connection is normal.
                logger.debug("HTTPS connection from %s ended: %s",
                             self.client_address[0], e)

    class TLSServer(ThreadingMixIn, WSGIServer):
        daemon_threads = True
        address_family = (socket.AF_INET6 if ':' in host
                          else socket.AF_INET)

        def __init__(self, *args, **kwargs):
            self.connection_slots = threading.BoundedSemaphore(max_connections)
            super().__init__(*args, **kwargs)

        def process_request(self, request, client_address):
            if not self.connection_slots.acquire(blocking=False):
                logger.warning("Refusing HTTPS connection from %s: %d already active",
                               client_address[0], max_connections)
                self.shutdown_request(request)
                return
            try:
                super().process_request(request, client_address)
            except Exception:
                self.connection_slots.release()
                raise

        def process_request_thread(self, request, client_address):
            try:
                request.settimeout(10)
                request = context.wrap_socket(request, server_side=True)
            except (OSError, ssl.SSLError) as e:
                logger.debug("TLS handshake from %s failed: %s",
                             client_address[0], e)
                self.close_request(request)
                self.connection_slots.release()
                return
            try:
                super().process_request_thread(request, client_address)
            finally:
                self.connection_slots.release()

        def handle_error(self, request, client_address):
            logger.debug("HTTPS connection from %s ended with an error",
                         client_address[0], exc_info=True)

    return make_server(host, port, flask_app, server_class=TLSServer,
                       handler_class=QuietHandler)


def serve_https(flask_app, host, port, cert, key,
                max_connections=TLS_MAX_CONNECTIONS):
    """Serve the app over HTTPS with the standard library (no extra package)."""
    make_tls_server(flask_app, host, port, cert, key,
                    max_connections).serve_forever()


if __name__ == '__main__':
    logger.info("Starting Tar1090 Aircraft Tracker API")
    logger.info(f"Polling tar1090 at {TAR1090_URL} every {UPDATE_INTERVAL}s")

    # Exit promptly on docker/Supervisor stop, also when running as PID 1
    signal.signal(signal.SIGTERM, _handle_sigterm)

    # Start background thread for data updates
    update_thread = threading.Thread(target=update_aircraft_data, daemon=True)
    update_thread.start()

    for line in tls_warnings(BIND_HOST, TLS_CERT, TLS_KEY,
                             addon=bool(os.getenv('TRACKER_ADDON'))):
        logger.warning(line)
    if TLS_CERT and TLS_KEY:
        logger.info(f"Starting web server (HTTPS) on {BIND_HOST}:{PORT}")
        try:
            serve_https(app, BIND_HOST, PORT, TLS_CERT, TLS_KEY)
            sys.exit(0)
        except (OSError, ssl.SSLError) as e:
            # Falling back to HTTP would silently expose the page and the
            # Carto key in clear text on the address the user asked to secure.
            logger.error(f"HTTPS failed ({e}); refusing to fall back to plain HTTP. "
                         "Fix WEB_TLS_CERT/WEB_TLS_KEY and restart.")
            sys.exit(1)

    try:
        from waitress import serve
    except ImportError:
        serve = None

    if serve is not None:
        logger.info(f"Starting web server (waitress) on {BIND_HOST}:{PORT}")
        serve(app, host=BIND_HOST, port=PORT, threads=8)
    else:
        logger.warning("waitress is not installed; using Flask's development server")
        app.run(host=BIND_HOST, port=PORT, debug=False, threaded=True)
