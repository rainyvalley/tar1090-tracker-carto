"""Node-based unit tests for script.js helpers (escaping, colours, popups).

The UI has no JS test runner; like tests/test_icon_size.py, these extract the
method source from script.js and run it under node, so they need no browser.
"""

import json
import pathlib
import re
import shutil
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / 'tar1090/rootfs/var/www/tar1090/script.js'
NODE = pytest.mark.skipif(shutil.which('node') is None, reason='node not installed')


def _method(src, name):
    """Extract an AircraftTracker method as a standalone function expression."""
    pattern = re.compile(
        rf'    (async )?{re.escape(name)}\(.*?\) \{{.*?\n    \}}\n', re.S)
    match = pattern.search(src)
    assert match, f'{name} not found in script.js'
    body = match.group(0).strip()
    if match.group(1):
        body = body[len('async '):]
    body = body[len(name):]
    prefix = 'async function ' if match.group(1) else 'function '
    return prefix + body


def test_the_validated_view_is_used_for_both_map_centre_paths():
    """initMap and Center Map must go through mapViewFromConfig.

    The helper's unit test stays green if the call sites go back to
    this.config.map_center_lat, which would let an out-of-range latitude
    reach MapLibre and abort the page before any polling starts.
    """
    src = SCRIPT.read_text()
    init_map = _method(src, 'initMap')
    assert 'this.mapViewFromConfig()' in init_map
    assert 'this.config.map_center_lat' not in init_map
    # initMap plus the Center Map button handler.
    assert src.count('this.mapViewFromConfig()') == 2


def test_update_aircraft_prunes_retained_trail_state():
    """pruneTrailState must run from the poll path, or the maps grow forever."""
    update = _method(SCRIPT.read_text(), 'updateAircraft')
    assert 'this.pruneTrailState()' in update


def _harness(extra, *methods):
    src = SCRIPT.read_text()
    lines = ['const h = {};']
    for name in methods:
        lines.append(f'h.{name} = {_method(src, name)};')
    lines.append(extra)
    return '\n'.join(lines)


def _run(js):
    result = subprocess.run(['node', '-e', js], capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


@NODE
def test_escape_html_covers_all_special_characters():
    payload = '<>&"\''
    js = _harness(
        f'console.log(JSON.stringify(h.escapeHtml({json.dumps(payload)})));',
        'escapeHtml')
    assert _run(js) == '&lt;&gt;&amp;&quot;&#39;'


@NODE
def test_unknown_altitude_has_its_own_colour():
    js = _harness(
        'console.log(JSON.stringify({'
        'unknown: h.getAircraftColor({altitude: null}),'
        'ground: h.getAircraftColor({altitude: 0}),'
        'low: h.getAircraftColor({altitude: 4000})'
        '}));',
        'getAircraftColor')
    colours = _run(js)
    assert colours['unknown'] not in (colours['ground'], colours['low'])
    assert colours['ground'] == colours['low'] == '#ff4444'


@NODE
def test_apply_rotation_only_rewrites_changed_rotation():
    """An unchanged rotation must not restart the CSS transition."""
    js = _harness(
        'const writes = [];'
        'const container = {style: {value: "",'
        '  getPropertyValue() { return this.value; },'
        '  setProperty(name, value) { writes.push([name, value]); this.value = value; }}};'
        'const el = {querySelector: () => container};'
        'const marker = {rotation: undefined, getElement: () => el};'
        'h.applyRotation(marker, 90);'
        'h.applyRotation(marker, 90);'
        'const replaced = {rotation: 45, getElement: () => ({'
        '  querySelector: () => ({style: {value: "",'
        '    getPropertyValue() { return this.value; },'
        '    setProperty(name, value) { writes.push([name, value]); this.value = value; }}})})};'
        'h.applyRotation(replaced, 45);'
        'console.log(JSON.stringify(writes));',
        'applyRotation')
    assert _run(js) == [['--rot', '90deg'], ['--rot', '45deg']]


@NODE
def test_create_popup_content_escapes_special_characters():
    aircraft = {
        'hex': 'a1b2c3',
        'flight': '<>&"\'',
        'registration': '',
        'altitude': 10000,
        'onGround': False,
        'gs': 250,
        'track': 90,
        'squawk': '7000',
        'category': 'A3',
    }
    js = _harness(
        f'console.log(JSON.stringify(h.createPopupContent.call(h, {json.dumps(aircraft)})));',
        'escapeHtml', 'flightAwareUrl', 'formatAltitude', 'createPopupContent')
    html = _run(js)
    assert '&lt;&gt;&amp;&quot;&#39;' in html
    assert '<>&' not in html


@NODE
def test_trail_cap_and_spacing_come_from_config_with_fallbacks():
    """REUSE-3: the UI sizes its buffer from /api/config, not a copy."""
    js = _harness(
        'console.log(JSON.stringify({'
        'cap: h.trailCapFromConfig({trail_max_points: 240}),'
        'capFraction: h.trailCapFromConfig({trail_max_points: 240.9}),'
        'capMissing: h.trailCapFromConfig({}),'
        'capTooSmall: h.trailCapFromConfig({trail_max_points: 1}),'
        'spacing: h.trailSpacingFromConfig({trail_min_spacing: 2}),'
        'spacingMissing: h.trailSpacingFromConfig({trail_min_spacing: 0})'
        '}));',
        'trailCapFromConfig', 'trailSpacingFromConfig')
    assert _run(js) == {
        'cap': 240,
        'capFraction': 240,
        'capMissing': 720,
        'capTooSmall': 720,
        'spacing': 2000,
        'spacingMissing': 5000,
    }


@NODE
def test_update_trail_appends_and_redraws_incrementally():
    """EFF-1: one point per spacing sample, addLatLng unless the cap shifted."""
    js = _harness(
        '''
const events = [];
let fakeNow = 1000000;
performance.now = () => fakeNow;
h.trailPoints = new Map();
h.trailLines = new Map();
h.trailLastAdd = new Map();
h.maxTrailPoints = 2;
h.trailMinSpacingMs = 5000;
h.map = {removeLayer() {}};
global.L = {polyline(points, options) {
  events.push(['polyline', points.slice()]);
  return {
    points: points.slice(),
    options,
    addTo() { events.push(['addTo']); return this; },
    addLatLng(p) { this.points.push(p); events.push(['addLatLng', p]); },
    setLatLngs(p) { this.points = p.slice(); events.push(['setLatLngs', p.slice()]); },
    setStyle(style) { this.options.color = style.color; events.push(['setStyle']); }
  };
}};
const point = (lat, lon) => [lat, lon];
h.updateTrail('abc123', point(1, 1), 'red');  // first point: no line yet
h.updateTrail('abc123', point(1, 1), 'red');  // no movement: nothing
fakeNow += 5000;
h.updateTrail('abc123', point(2, 2), 'red');  // second point: draw the line
fakeNow += 1000;
h.updateTrail('abc123', point(3, 3), 'red');  // too soon: sampled out
fakeNow += 5000;
h.updateTrail('abc123', point(4, 4), 'blue'); // over the cap: full redraw
console.log(JSON.stringify({
  events,
  points: h.trailPoints.get('abc123'),
  line: h.trailLines.get('abc123').points
}));
''',
        'updateTrail')
    result = _run(js)
    assert result['events'] == [
        ['polyline', [[1, 1], [2, 2]]],
        ['addTo'],
        ['setLatLngs', [[2, 2], [4, 4]]],
        ['setStyle'],
    ]
    assert result['points'] == [[2, 2], [4, 4]]
    assert result['line'] == [[2, 2], [4, 4]]
    # No addLatLng: the only appends were the one that created the line and
    # the one that overflowed it, so no intermediate re-projection happened.


@NODE
def test_trail_sampling_survives_a_backward_wall_clock_step():
    """Trail timing must use a monotonic clock, not Date.now.

    A backwards wall-clock step (NTP, VM resume, manual set) used to leave
    trailLastAdd in the future, so every new position was sampled out until
    the clock caught up and the trail stopped growing.
    """
    js = _harness(
        '''
let mono = 1000000;
let wall = 5000000;
performance.now = () => mono;
Date.now = () => wall;  // wall clock that can jump backwards
h.trailPoints = new Map();
h.trailLines = new Map();
h.trailLastAdd = new Map();
h.maxTrailPoints = 720;
h.trailMinSpacingMs = 5000;
h.map = {removeLayer() {}};
global.L = {polyline(points, options) {
  return {points: points.slice(), options: options || {}, addTo() { return this; },
    addLatLng(p) { this.points.push(p); },
    setLatLngs(p) { this.points = p.slice(); },
    setStyle(style) { this.options.color = style.color; }};
}};
h.updateTrail('abc123', [1, 1], 'red');
wall -= 600000;   // clock step backwards
mono += 5000;     // monotonic time still advances
h.updateTrail('abc123', [2, 2], 'red');
mono += 5000;
h.updateTrail('abc123', [3, 3], 'red');
console.log(JSON.stringify({
  points: h.trailPoints.get('abc123'),
  last: h.trailLastAdd.get('abc123')
}));
''',
        'updateTrail')
    result = _run(js)
    assert result['points'] == [[1, 1], [2, 2], [3, 3]]
    assert result['last'] == 1010000


@NODE
def test_removing_an_aircraft_and_clearing_trails_drops_sampling_state():
    """Corrected contract: dropping a marker keeps the recorded trail.

    removeAircraft hides the marker and its line, but the add-on still holds
    the path, so one positionless poll (or one poll that omits the aircraft)
    must not erase it. clearTrails is the explicit wipe (Trails toggled off or
    a stale spell).
    """
    js = _harness(
        '''
const removed = [];
h.map = {removeLayer(layer) { removed.push(layer); }};
h.aircraftMarkers = new Map([['abc123', {}]]);
h.trailLines = new Map([['abc123', {}]]);
h.trailPoints = new Map([['abc123', [[1, 1]]]]);
h.trailLastAdd = new Map([['abc123', 5]]);
h.trailGone = new Map();
h.removeAircraft('abc123');
const afterRemove = {
  markers: h.aircraftMarkers.size, lines: h.trailLines.size,
  points: h.trailPoints.size, last: h.trailLastAdd.size,
  gone: h.trailGone.size
};
h.trailLines = new Map([['def456', {}]]);
h.trailPoints = new Map([['def456', [[2, 2]]]]);
h.trailLastAdd = new Map([['def456', 6]]);
h.trailGone = new Map([['def456', 7]]);
h.trailsLoaded = true;
h.clearTrails();
console.log(JSON.stringify({
  removed: removed.length,
  afterRemove,
  afterClear: {
    lines: h.trailLines.size, points: h.trailPoints.size,
    last: h.trailLastAdd.size, gone: h.trailGone.size,
    loaded: h.trailsLoaded
  }
}));
''',
        'removeAircraft', 'clearTrails')
    assert _run(js) == {
        'removed': 3,
        'afterRemove': {'markers': 0, 'lines': 0, 'points': 1, 'last': 1,
                        'gone': 1},
        'afterClear': {'lines': 0, 'points': 0, 'last': 0, 'gone': 0,
                       'loaded': False},
    }


@NODE
def test_positionless_poll_keeps_the_recorded_trail():
    """A poll without lat/lon hides the marker but must not erase history."""
    js = _harness(
        '''
h.map = {removeLayer() {}};
h.aircraftMarkers = new Map([['abc123', {}]]);
h.trailLines = new Map([['abc123', {}]]);
h.trailPoints = new Map([['abc123', [[1, 1]]]]);
h.trailLastAdd = new Map([['abc123', 5]]);
h.trailGone = new Map();
h.updateAircraftMarker({hex: 'abc123', lat: null, lon: null});
console.log(JSON.stringify({
  markers: h.aircraftMarkers.size,
  lines: h.trailLines.size,
  points: h.trailPoints.get('abc123'),
  last: h.trailLastAdd.get('abc123'),
  gone: h.trailGone.has('abc123')
}));
''',
        'updateAircraftMarker', 'removeAircraft')
    assert _run(js) == {
        'markers': 0,
        'lines': 0,
        'points': [[1, 1]],
        'last': 5,
        'gone': True,
    }


@NODE
def test_gone_trail_state_is_pruned_after_the_retention_window():
    """Keeping trails across dropouts must not grow the maps without bound."""
    js = _harness(
        '''
h.trailPoints = new Map([['abc123', [[1, 1]]], ['def456', [[2, 2]]]]);
h.trailLastAdd = new Map([['abc123', 5], ['def456', 6]]);
h.trailGone = new Map([['abc123', 1000], ['def456', 9000]]);
h.trailRetainMs = 5000;
h.pruneTrailState(7000);
console.log(JSON.stringify({
  points: [...h.trailPoints.keys()],
  last: [...h.trailLastAdd.keys()],
  gone: [...h.trailGone.keys()]
}));
''',
        'pruneTrailState')
    assert _run(js) == {
        'points': ['def456'], 'last': ['def456'], 'gone': ['def456'],
    }


@NODE
def test_load_trails_retries_until_markers_exist():
    """An empty first poll or an early Trails click must not latch."""

    js = _harness(
        '''
h.showHistory = true;
h.trailsLoaded = false;
h.aircraftMarkers = new Map();
h.fetchAPI = async () => ({trails: {abc123: [[1, 1], [2, 2]]}});
(async () => {
  await h.loadTrails();
  const before = h.trailsLoaded;
  h.trailPoints = new Map();
  h.trailLastAdd = new Map();
  h.trailLines = new Map();
  h.maxTrailPoints = 720;
  h.map = {removeLayer() {}};
  h.getAircraftColor = () => 'red';
  h.updateTrail = () => {};
  h.aircraftMarkers = new Map([['abc123', {
    getLatLng: () => ({lat: 2, lng: 2}), aircraft: {altitude: 1000}
  }]]);
  await h.loadTrails();
  console.log(JSON.stringify({
    before,
    after: h.trailsLoaded,
    points: h.trailPoints.get('abc123')
  }));
})();
''',
        'loadTrails')
    assert _run(js) == {
        'before': False,
        'after': True,
        'points': [[1, 1], [2, 2]],
    }


@NODE
def test_load_trails_is_not_stacked_by_concurrent_polls():
    """A slow /api/trails must not be requested again on every poll.

    Before trailing requests were guarded, a fetch pending longer than one
    update interval saw a new /api/trails request each poll (and on every
    Trails click), stacking multi-MB responses on the add-on. The in-flight
    latch is cleared when the request finishes, so later polls fetch again.
    """
    js = _harness(
        '''
h.showHistory = true;
h.trailsLoaded = false;
h.trailsPending = false;
h.aircraftMarkers = new Map([['abc123', {
  getLatLng: () => ({lat: 1, lng: 1}), aircraft: {altitude: 1000}
}]]);
h.trailPoints = new Map();
h.trailLastAdd = new Map();
h.trailLines = new Map();
h.maxTrailPoints = 720;
h.map = {removeLayer() {}};
h.getAircraftColor = () => 'red';
h.updateTrail = () => {};
let calls = 0;
let release;
h.fetchAPI = () => {
  calls += 1;
  if (calls === 1) {
    return new Promise((resolve) => { release = () => resolve({trails: {}}); });
  }
  return Promise.resolve({trails: {}});
};
(async () => {
  const first = h.loadTrails();
  // Polls and Trails clicks landing while that first fetch is still pending.
  await h.loadTrails();
  await h.loadTrails();
  const inFlight = calls;
  release();
  await first;
  const afterPending = h.trailsPending;
  await h.loadTrails();  // the latch cleared: fetching is allowed again
  console.log(JSON.stringify({
    inFlight, total: calls, afterPending, latched: h.trailsLoaded
  }));
})();
''',
        'loadTrails')
    assert _run(js) == {
        'inFlight': 1,
        'total': 2,
        'afterPending': False,
        'latched': True,
    }


@NODE
def test_map_view_falls_back_for_out_of_range_config():
    """An out-of-range latitude must not abort initMap (MapLibre throws)."""
    js = _harness(
        '''
const good = h.mapViewFromConfig.call({config: {
  map_center_lat: 51.5, map_center_lon: -0.12, map_zoom: 7}});
const bad = h.mapViewFromConfig.call({config: {
  map_center_lat: 95, map_center_lon: 200, map_zoom: 99}});
const missing = h.mapViewFromConfig.call({config: {}});
console.log(JSON.stringify({good, bad, missing}));
''',
        'mapViewFromConfig')
    assert _run(js) == {
        'good': {'lat': 51.5, 'lon': -0.12, 'zoom': 7},
        'bad': {'lat': 54.7023, 'lon': -3.2765, 'zoom': 8},
        'missing': {'lat': 54.7023, 'lon': -3.2765, 'zoom': 8},
    }


@NODE
def test_create_popup_content_neutralises_script_payload():
    aircraft = {
        'hex': 'a1b2c3',
        'flight': '<script>alert(1)</script>',
        'registration': '"><img src=x onerror=alert(1)>',
        'altitude': None,
        'onGround': False,
        'gs': 100,
        'track': 0,
        'squawk': '',
        'category': '',
    }
    js = _harness(
        f'console.log(JSON.stringify(h.createPopupContent.call(h, {json.dumps(aircraft)})));',
        'escapeHtml', 'flightAwareUrl', 'formatAltitude', 'createPopupContent')
    html = _run(js)
    assert '<script>' not in html
    assert '</script>' not in html
    assert '&lt;script&gt;' in html
    assert '<img' not in html
