# Tar1090 Aircraft Tracker (Carto) — Home Assistant Add-on

This add-on shows the aircraft from your [tar1090](https://github.com/wiedehopf/tar1090) server on a live map inside Home Assistant. Click an aircraft to see its callsign, altitude, speed and track, with a link to FlightAware. You can also run it as a small standalone web server without Home Assistant.

## Features

- **Live map.** Aircraft move on a Leaflet map. Click one for callsign, altitude, speed and track.
- **FlightAware link.** The popup has a **View on FlightAware** link, using the registration if known, else the callsign. Ctrl+click or right-click on a marker opens the same page.
- **Trails.** The **Trails** button draws the path each aircraft has flown: up to 720 points per aircraft, at most one every 5 seconds. The browser remembers your choice.
- **Base maps.** Carto Light, Carto Dark, Carto Voyager and Esri Satellite. Pick the default with `map_provider`, or switch in the map's dropdown.
- **Sidebar panel.** The add-on opens in the Home Assistant sidebar through ingress.

## Requirements

- A running tar1090 server, reachable over the network from Home Assistant (or from the machine running the standalone server).
- For the add-on: Home Assistant OS or Supervised.
- For the standalone server: Python 3 with Flask and Requests.
- A browser with WebGL for the Carto maps. The browser must be able to reach `basemaps.cartocdn.com`, `tiles.basemaps.cartocdn.com` and `server.arcgisonline.com`.

## Install (Home Assistant add-on)

1. In Home Assistant, go to **Settings → Add-ons → Add-on Store → ⋮ → Repositories** and add:

   ```
   https://github.com/rainyvalley/tar1090-tracker-carto
   ```

2. Install **Tar1090 Aircraft Tracker**.
3. Open the **Configuration** tab. Set at least **Tar1090 Host** and your **Map Center**. See [Configuration](#configuration) for every option.
4. Click **Save**, then **Start**. The add-on appears in the sidebar with an airplane icon.

### Install as a local add-on

1. Copy the `tar1090/` folder to `/addons/tar1090-carto/` on your Home Assistant host.
2. Go to **Settings → Add-ons → Add-on Store → ⋮ → Check for updates**. It appears under **Local add-ons**.
3. Install, configure and start it as above. After you edit files there, use **Rebuild**, not just Restart.

### Direct port (optional)

By default the add-on is reached only through the sidebar. To also get a plain web address (needed for dashboard cards and REST sensors), set a host port for `5000/tcp` under the add-on's **Network** settings, for example `8099`.

That port has **no authentication**. Leave it empty unless you need it, and never forward it to the internet.

## Install (standalone, without Home Assistant)

1. Install the packages. On Alpine:

   ```bash
   apk add --no-cache python3 py3-flask py3-requests
   ```

   Elsewhere:

   ```bash
   pip install flask requests
   ```

2. Get the code and start it, pointing it at your tar1090 server:

   ```bash
   git clone https://github.com/rainyvalley/tar1090-tracker-carto.git
   cd tar1090-tracker-carto
   TAR1090_HOST=<tar1090-host> ./simple-start.sh
   ```

3. Open `http://localhost:8099`.

Every setting in [Configuration](#configuration) can be passed as an upper-case environment variable, for example `MAP_CENTER_LAT=51.5 MAP_CENTER_LON=-0.1 ./simple-start.sh`.

To keep settings out of your shell history, copy `.env.example` to `.env` in the checkout. `simple-start.sh` loads it before applying the built-in defaults, and `.env` is git-ignored.

By default the server listens on `127.0.0.1`, so only this machine can open the page. To reach it from other devices on a network you trust, start it with `BIND_HOST=0.0.0.0`. The server has **no authentication**, so never forward its port to the internet.

### Turn on HTTPS (standalone only)

In Home Assistant, ingress already uses your Home Assistant address, so this is not needed there.

1. Make a self-signed certificate. Add your host name or IP after `certs` if you use one:

   ```bash
   scripts/make-cert.sh certs <your-hostname>
   ```

   This writes `certs/tracker.crt` and `certs/tracker.key`. To use your own certificate instead, skip this step.

2. Start with both paths set:

   ```bash
   WEB_TLS_CERT=certs/tracker.crt WEB_TLS_KEY=certs/tracker.key ./simple-start.sh
   ```

3. Open `https://localhost:8099`. The browser warns about a self-signed certificate; accept it once or import `tracker.crt`. With curl, add `--cacert certs/tracker.crt`.

## Configuration

### Map and data settings

These are the add-on options (Configuration tab). For the standalone server, use the upper-case name as an environment variable (for example `tar1090_host` becomes `TAR1090_HOST`).

| Option | Default | What it does |
|---|---|---|
| `tar1090_host` | `192.0.2.100` | IP address or host name of your tar1090 server. Prefix with `https://` if tar1090 serves TLS; the port then defaults to 443. A port in the host (`host:8080`) overrides `tar1090_port`. |
| `tar1090_port` | `8080` | Port of your tar1090 server. |
| `update_interval` | `1` | Seconds between updates (1 to 60). |
| `show_history` | `true` | Shows trails when the map opens and enables `/api/history`. The **Trails** button overrides it per browser. |
| `map_center_lat` | `0.0` | Latitude the map opens on (-90 to 90). Set this to your location. |
| `map_center_lon` | `0.0` | Longitude the map opens on (-180 to 180). Set this to your location. |
| `map_zoom` | `8` | Initial zoom, 1 (whole world) to 18 (street level). |
| `auto_center` | `false` | Keeps the map fitted to the aircraft. Panning or zooming pauses it; **Center Map** turns it back on. |
| `map_provider` | `carto_dark` | Default base map: `carto_light`, `carto_dark`, `carto_voyager` or `esri_satellite`. |
| `carto_api_key` | empty | Optional Carto key. See [Carto API key](#carto-api-key). |

Example add-on configuration:

```yaml
tar1090_host: "<tar1090-host>"
tar1090_port: 8080
update_interval: 1
show_history: true
map_center_lat: 51.5
map_center_lon: -0.1
map_zoom: 8
auto_center: false
map_provider: "carto_dark"
carto_api_key: ""
```

### Standalone server settings

These are environment variables for `simple-start.sh` only. The add-on does not use them.

| Variable | Default | What it does |
|---|---|---|
| `BIND_HOST` | `127.0.0.1` | Address the web server listens on. Use `0.0.0.0` to allow other devices on your network. |
| `WEB_PORT` | `8099` | Port of the web interface (1 to 65535). |
| `WEB_TLS_CERT` | empty | Path to a TLS certificate. Set together with `WEB_TLS_KEY` to serve HTTPS. |
| `WEB_TLS_KEY` | empty | Path to the TLS private key. Set together with `WEB_TLS_CERT`. |
| `FRAME_ANCESTORS` | empty | Content-Security-Policy `frame-ancestors` value. Empty allows any site to embed the page. Set `'self'` to block framing by other sites, or `'self' http://<home-assistant-host>:8123` to allow your Home Assistant dashboard. |

If you run `tar1090/rootfs/app/app.py` directly instead of `simple-start.sh`, `BIND_HOST` defaults to `0.0.0.0` and `WEB_PORT` to `5000`.

### Carto API key

The Carto maps load without a key. A free key from [carto.com/basemaps](https://carto.com/basemaps) is needed only if Carto starts to require one, or to let browsers without WebGL use Carto's flat tiles. The browser uses the key, so anyone who can open the page can read it. Restrict it to your domain in the Carto dashboard.

## Usage

### FlightAware links

Open an aircraft's popup and click **View on FlightAware**. The link is:

- With a **registration** (tail number): `https://www.flightaware.com/live/flight/<registration>`
- Otherwise with a **callsign**: `https://www.flightaware.com/live/flight/<callsign>`

### Show it on a Home Assistant dashboard

Dashboard cards need the [direct port](#direct-port-optional) (`http://<host>:8099`) or a standalone install. The sidebar address needs a Home Assistant login, so cards cannot use it.

If you open Home Assistant over `https://`, the browser blocks a card that loads an `http://` page. Either open Home Assistant over `http://`, or put the tracker behind your own HTTPS reverse proxy.

**Webpage card**

1. Edit your dashboard.
2. **Add Card → Webpage Card**.
3. Set **URL** to `http://<host>:8099`, **Title** to `Aircraft Tracker`, **Aspect Ratio** to `16:9`.

**Panel dashboard**

1. **Settings → Dashboards → Add Dashboard**.
2. Create a dashboard of type **Panel (iframe)**.
3. Set **URL** to `http://<host>:8099`, **Title** to `Aircraft Tracker`, **Icon** to `mdi:airplane`.

**Aircraft count sensor**

To show the number of aircraft with a position as a sensor, add this to `configuration.yaml` and restart Home Assistant:

```yaml
rest:
  - resource: http://<host>:8099/api/stats
    scan_interval: 10
    sensor:
      - name: "Aircraft in range"
        value_template: "{{ value_json.aircraft_with_position }}"
        unit_of_measurement: "aircraft"
```

### API endpoints

| Path | Returns |
|---|---|
| `/api/aircraft` | Current aircraft. Returns `"stale": true` and no aircraft when tar1090 has not answered for a while. |
| `/api/trails` | Recorded path of each current aircraft: `{"trails": {"<hex>": [[lat, lon], ...]}}`. At most 200000 points per response. |
| `/api/history` (also `/api/aircraft/history`, `/aircraft/history`) | Up to the last 12 snapshots, at most one every 5 seconds, when `show_history` is on. No snapshots are kept for feeds of more than 2000 aircraft. `?limit=N` returns the newest N (N must be a whole number of 0 or more, else HTTP 400). |
| `/api/config` | The map settings the browser uses, including `carto_api_key` and the trail limits. |
| `/api/health` | `"healthy"`, or `"degraded"` when tar1090 data is stale. |
| `/api/stats` | `total_aircraft` (all aircraft) and `aircraft_with_position` (only those with a valid position). |
| `/ping` | `pong`. Used by the add-on watchdog. |

`/aircraft`, `/trails`, `/config`, `/health` and `/stats` also answer without the `/api` prefix.

## Updating

- **Add-on:** when a new version is available, Home Assistant shows an **Update** button on the add-on page. For a local add-on, replace the files in `/addons/tar1090-carto/` and use **Rebuild**.
- **Standalone:** run `git pull` in the checkout, then restart `simple-start.sh`.

## Troubleshooting

| Problem | Fix |
|---|---|
| Header shows **tar1090 unreachable** | Check that tar1090 is running, that `tar1090_host` and `tar1090_port` are right, and that the network between the tracker and tar1090 works. The add-on log shows the error. If the tar1090 address answers with a redirect, use the final address. |
| Map tiles do not load | Check that the browser's device can reach `basemaps.cartocdn.com`, `tiles.basemaps.cartocdn.com` and `server.arcgisonline.com`. |
| Only **Satellite** in the map dropdown | The browser has no WebGL and no `carto_api_key` is set. Set `carto_api_key`, or use a browser with WebGL. |
| The map switched to satellite by itself | Carto rejected its map style (HTTP 401 or 403). Set `carto_api_key`. |
| Add-on not in the store | Check the repository address and the Home Assistant log. As an alternative, use the [standalone install](#install-standalone-without-home-assistant). |
| Dashboard card is blank | Use `http://<host>:8099`, not the sidebar address, and match `http`/`https` to how you open Home Assistant. |
| Log says "must both be set" | Set both `WEB_TLS_CERT` and `WEB_TLS_KEY`, or neither. |
| Log says "HTTPS failed ... refusing to fall back to plain HTTP" | The certificate or key file is missing, unreadable or does not match. Fix the files and restart. |
| Log says "Serving plain HTTP on 0.0.0.0" | The server is reachable on the network without HTTPS. Set the TLS settings, or use `BIND_HOST=127.0.0.1`. |

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## Credits

- Based on [random-robbie/tar1090-tracker](https://github.com/random-robbie/tar1090-tracker).
- Aircraft data from [wiedehopf/tar1090](https://github.com/wiedehopf/tar1090).
- Base map tiles © OpenStreetMap contributors and © CARTO; satellite imagery © Esri.

## License

BSD 2-Clause License. See [LICENSE](LICENSE).

## A note on AI assistance

Parts of this project — code, configuration, and documentation — were written with the help of generative AI. Everything in here was reviewed, tested, and corrected by a human before being committed; nothing was accepted on the model's say-so.
