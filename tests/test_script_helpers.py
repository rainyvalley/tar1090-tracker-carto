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
    pattern = re.compile(rf'    {re.escape(name)}\([^)]*\) \{{.*?\n    \}}\n', re.S)
    match = pattern.search(src)
    assert match, f'{name} not found in script.js'
    return 'function ' + match.group(0).strip()[len(name):]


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
Date.now = () => fakeNow;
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
def test_removing_an_aircraft_and_clearing_trails_drops_sampling_state():
    js = _harness(
        '''
const removed = [];
h.map = {removeLayer(layer) { removed.push(layer); }};
h.aircraftMarkers = new Map([['abc123', {}]]);
h.trailLines = new Map([['abc123', {}]]);
h.trailPoints = new Map([['abc123', [[1, 1]]]]);
h.trailLastAdd = new Map([['abc123', 5]]);
h.removeAircraft('abc123');
const afterRemove = {
  markers: h.aircraftMarkers.size, lines: h.trailLines.size,
  points: h.trailPoints.size, last: h.trailLastAdd.size
};
h.trailLines = new Map([['def456', {}]]);
h.trailPoints = new Map([['def456', [[2, 2]]]]);
h.trailLastAdd = new Map([['def456', 6]]);
h.clearTrails();
console.log(JSON.stringify({
  removed: removed.length,
  afterRemove,
  afterClear: {
    lines: h.trailLines.size, points: h.trailPoints.size,
    last: h.trailLastAdd.size
  }
}));
''',
        'removeAircraft', 'clearTrails')
    assert _run(js) == {
        'removed': 3,
        'afterRemove': {'markers': 0, 'lines': 0, 'points': 0, 'last': 0},
        'afterClear': {'lines': 0, 'points': 0, 'last': 0},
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
