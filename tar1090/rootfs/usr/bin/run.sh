#!/usr/bin/env bashio

# Read configuration straight from the options file the Supervisor writes.
# bashio::config goes through the Supervisor API, which newer bashio calls on
# a path this add-on is not granted ("Unable to access the API, forbidden").
CONFIG_PATH=/data/options.json
[ -r "$CONFIG_PATH" ] || bashio::exit.nok "Cannot read $CONFIG_PATH"

# Read all options in one jq pass instead of one jq process per key.
# The option set is defined once in config.yaml; this jq list, the export list
# below and app.py's get_config_value() calls must cover exactly the same keys.
# tests/test_option_coverage.py fails on any key missing from one of them.
# null becomes "" (same as the old select(. != null) -> empty fallback).
# Fields are joined with the ASCII unit separator (0x1f), not tabs: tab is IFS
# whitespace, so read would collapse an empty field (e.g. a cleared
# tar1090_host) and shift every later option into the wrong variable, and
# @tsv would also double any backslash in a value.
# Capture jq's output first and check its status: in a process substitution
# (`< <(jq ...)`) a failure is invisible to `read`, so the app would start with
# empty options. Read the captured line from a here-string instead.
if ! OPTIONS_ROW=$(jq -r '[
        .tar1090_host, .tar1090_port, .update_interval, .show_history,
        .map_center_lat, .map_center_lon, .map_zoom, .auto_center,
        .map_provider, .carto_api_key
    ] | map(if . == null then "" else tostring end) | join("\u001f")' "$CONFIG_PATH"); then
    bashio::exit.nok "Failed to parse options from $CONFIG_PATH"
fi
IFS=$'\x1f' read -r TAR1090_HOST TAR1090_PORT UPDATE_INTERVAL SHOW_HISTORY \
    MAP_CENTER_LAT MAP_CENTER_LON MAP_ZOOM AUTO_CENTER \
    MAP_PROVIDER CARTO_API_KEY <<< "$OPTIONS_ROW"

bashio::log.info "Starting Tar1090 Aircraft Tracker with Ingress..."

# Export environment variables for Python app
# (Every option is logged by app.py's get_config_value(), so it is not repeated
# here. carto_api_key is optional: Carto vector maps still work without one.)
export TAR1090_HOST
export TAR1090_PORT
export UPDATE_INTERVAL
export SHOW_HISTORY
export MAP_CENTER_LAT
export MAP_CENTER_LON
export MAP_ZOOM
export AUTO_CENTER
export MAP_PROVIDER
export CARTO_API_KEY
# Tells app.py it is behind ingress, so it skips the plain-HTTP note.
export TRACKER_ADDON=1

# Start the Python app with ingress support. exec so it receives SIGTERM
# directly when the add-on is stopped. The options file is read above as root;
# the web server itself runs as the unprivileged "tracker" user.
cd /app || bashio::exit.nok "Cannot change to /app"
exec su-exec tracker python3 app.py
