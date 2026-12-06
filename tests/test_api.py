"""Smoke tests of the Flask routes through the test client."""

import json
import logging
import time

import pytest

from conftest import feed_aircraft
from test_fetch_aircraft_data import FakeSession

import app


def test_ping(client):
    resp = client.get('/ping')
    assert resp.status_code == 200
    assert resp.data == b'pong'


def test_index_served(client):
    resp = client.get('/')
    assert resp.status_code == 200
    assert b'Aircraft Tracker' in resp.data


def test_security_headers(client):
    resp = client.get('/ping')
    assert resp.headers['Content-Security-Policy'].startswith("default-src 'self'")
    assert resp.headers['X-Content-Type-Options'] == 'nosniff'
    assert resp.headers['Referrer-Policy'] == 'strict-origin-when-cross-origin'


@pytest.mark.usefixtures('reset_state_fixture')
def test_aircraft_stale_while_no_data(client):
    resp = client.get('/api/aircraft')
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['stale'] is True
    assert body['aircraft'] == []


@pytest.mark.usefixtures('reset_state_fixture')
def test_aircraft_served_when_fresh(client):
    feed_aircraft([{"hex": "a1b2c3", "lat": 54.0, "lon": -1.0}])
    for route in ('/api/aircraft', '/aircraft'):
        body = client.get(route).get_json()
        assert body['stale'] is False
        assert [a['hex'] for a in body['aircraft']] == ['a1b2c3']


@pytest.mark.usefixtures('reset_state_fixture')
def test_aircraft_empty_once_stale(client):
    feed_aircraft([{"hex": "a1b2c3", "lat": 54.0, "lon": -1.0}])
    app.last_success = time.monotonic() - (app.STALE_AFTER + 1)
    body = client.get('/api/aircraft').get_json()
    assert body['stale'] is True
    assert body['aircraft'] == []


@pytest.mark.usefixtures('reset_state_fixture')
def test_health_fresh(client):
    feed_aircraft([{"hex": "a1b2c3", "lat": 54.0, "lon": -1.0}])
    body = client.get('/api/health').get_json()
    assert body['status'] == 'healthy'
    assert body['tar1090_reachable'] is True
    assert body['aircraft_count'] == 1
    assert body['seconds_since_last_data'] is not None


@pytest.mark.usefixtures('reset_state_fixture')
def test_health_degraded_when_stale(client):
    app.last_success = time.monotonic() - (app.STALE_AFTER + 1)
    body = client.get('/api/health').get_json()
    assert body['status'] == 'degraded'
    assert body['tar1090_reachable'] is False
    assert body['aircraft_count'] == 0
    assert body['seconds_since_last_data'] > app.STALE_AFTER


@pytest.mark.usefixtures('reset_state_fixture')
def test_health_never_seen_data(client):
    body = client.get('/api/health').get_json()
    assert body['status'] == 'degraded'
    assert body['seconds_since_last_data'] is None


@pytest.mark.usefixtures('reset_state_fixture')
def test_trails_stale_is_empty(client):
    feed_aircraft([{"hex": "a1b2c3", "lat": 54.0, "lon": -1.0},
                   {"hex": "a1b2c3", "lat": 54.01, "lon": -1.01}])
    app.last_success = time.monotonic() - (app.STALE_AFTER + 1)
    body = client.get('/api/trails').get_json()
    assert body == {"trails": {}, "stale": True}


@pytest.mark.usefixtures('reset_state_fixture')
def test_trails_fresh_multi_point_only(client):
    with app.data_lock:
        # Space the points past TRAIL_MIN_SPACING so both are kept.
        app.record_trails([{"hex": "a1b2c3", "lat": 54.0, "lon": -1.0}], 1000)
        app.record_trails(
            [{"hex": "a1b2c3", "lat": 54.01, "lon": -1.01},
             {"hex": "d4e5f6", "lat": 55.0, "lon": -2.0}], 1010)
        # /api/trails only serves trails of aircraft in the current feed.
        app.aircraft_data = {"aircraft": [{"hex": "a1b2c3"}, {"hex": "d4e5f6"}],
                             "now": int(time.time()), "messages": 1}
        app.last_success = time.monotonic()  # fresh, so /api/trails serves them
    body = client.get('/api/trails').get_json()
    assert body['stale'] is False
    # d4e5f6 has one point only and is excluded.
    assert list(body['trails']) == ['a1b2c3']
    assert len(body['trails']['a1b2c3']) == 2


@pytest.mark.usefixtures('reset_state_fixture')
def test_trails_only_include_aircraft_in_the_current_feed(client):
    """A departed aircraft's trail is not sent: the map has no marker for it."""
    with app.data_lock:
        app.record_trails([{"hex": "abc123", "lat": 54.0, "lon": -1.0}], 1000)
        app.record_trails([{"hex": "abc123", "lat": 54.1, "lon": -1.1}], 1010)
        app.record_trails([{"hex": "def456", "lat": 55.0, "lon": -2.0}], 1000)
        app.record_trails([{"hex": "def456", "lat": 55.1, "lon": -2.1}], 1010)
        app.aircraft_data = {"aircraft": [{"hex": "ABC123"}], "now": int(time.time()), "messages": 1}
        app.last_success = time.monotonic()
    body = client.get('/api/trails').get_json()
    assert body['stale'] is False
    assert list(body['trails']) == ['abc123']


@pytest.mark.usefixtures('reset_state_fixture')
def test_trails_are_capped_at_the_total_point_budget(client, monkeypatch):
    monkeypatch.setattr(app, 'TRAILS_MAX_TOTAL_POINTS', 5)
    with app.data_lock:
        for hex_id, seen in (('aaa111', 1000), ('bbb222', 900)):
            for step in range(4):
                app.record_trails(
                    [{"hex": hex_id, "lat": 54.0 + step / 100, "lon": -1.0}],
                    seen + step * app.TRAIL_MIN_SPACING)
            app.trails[hex_id]['seen'] = seen  # newest-seen ordering
        app.aircraft_data = {"aircraft": [{"hex": "aaa111"}, {"hex": "bbb222"}],
                             "now": int(time.time()), "messages": 1}
        app.last_success = time.monotonic()
    body = client.get('/api/trails').get_json()
    total = sum(len(points) for points in body['trails'].values())
    assert total <= 5
    # Newest-seen aircraft is served first with all its points; the remainder
    # of a partial budget keeps the most recent points of the next aircraft,
    # not its oldest.
    assert list(body['trails']) == ['aaa111', 'bbb222']
    assert len(body['trails']['aaa111']) == 4
    assert body['trails']['bbb222'] == [[54.03, -1.0]]


@pytest.mark.usefixtures('reset_state_fixture')
def test_config_endpoint_reports_module_config(client, monkeypatch):
    # Pin the value so an ambient CARTO_API_KEY can't change the expectation.
    monkeypatch.setattr(app, 'CARTO_API_KEY', 'test-api-key')
    body = client.get('/api/config').get_json()
    assert body['update_interval'] == app.UPDATE_INTERVAL
    assert body['map_provider'] == app.MAP_PROVIDER
    assert body['carto_api_key'] == app.CARTO_API_KEY
    assert body['carto_api_key'] == 'test-api-key'  # pinned above, not the ambient env


@pytest.mark.usefixtures('reset_state_fixture')
def test_config_endpoint_reports_trail_limits(client, monkeypatch):
    """The UI sizes its trail buffer from /api/config, not a copied constant."""
    monkeypatch.setattr(app, 'TRAIL_MAX_POINTS', 123)
    monkeypatch.setattr(app, 'TRAIL_MIN_SPACING', 7)
    body = client.get('/api/config').get_json()
    assert body['trail_max_points'] == 123
    assert body['trail_min_spacing'] == 7


@pytest.mark.usefixtures('reset_state_fixture')
def test_stats_fresh(client):
    feed_aircraft([{"hex": "a1b2c3", "lat": 54.0, "lon": -1.0, "flight": "BA123"},
                   {"hex": "d4e5f6"}])
    body = client.get('/api/stats').get_json()
    assert body['total_aircraft'] == 2
    assert body['aircraft_with_position'] == 1
    assert body['aircraft_with_callsign'] == 1
    assert body['stale'] is False


@pytest.mark.usefixtures('reset_state_fixture')
def test_stats_stale_counts_are_zeroed(client):
    feed_aircraft([{"hex": "a1b2c3", "lat": 54.0, "lon": -1.0}])
    app.last_success = time.monotonic() - (app.STALE_AFTER + 1)
    body = client.get('/api/stats').get_json()
    assert body['total_aircraft'] == 0
    assert body['stale'] is True


@pytest.mark.usefixtures('reset_state_fixture')
def test_history_limit(client):
    feed_aircraft([{"hex": "a1b2c3", "lat": 54.0, "lon": -1.0}])
    time.sleep(0.01)
    feed_aircraft([{"hex": "d4e5f6", "lat": 55.0, "lon": -2.0}])
    full = client.get('/api/history').get_json()['history']
    assert len(full) == 2
    one = client.get('/api/history?limit=1').get_json()['history']
    assert len(one) == 1
    assert one[0]['aircraft'] == [{"hex": "d4e5f6", "lat": 55.0, "lon": -2.0}]
    none = client.get('/api/history?limit=0').get_json()['history']
    assert none == []

@pytest.mark.usefixtures('reset_state_fixture')
def test_config_hides_tar1090_address(client):
    body = client.get('/api/config').get_json()
    assert 'tar1090_host' not in body
    assert 'tar1090_port' not in body


@pytest.mark.usefixtures('reset_state_fixture')
def test_stats_position_count_ignores_bad_positions(client):
    feed_aircraft([{"hex": "a1b2c3", "lat": 54.0, "lon": -1.0},
                   {"hex": "d4e5f6", "lat": "x", "lon": -1.0},
                   {"hex": "a1b2c4", "lat": 95, "lon": 1.0}])
    body = client.get('/api/stats').get_json()
    assert body['total_aircraft'] == 3
    assert body['aircraft_with_position'] == 1


@pytest.mark.usefixtures('reset_state_fixture')
@pytest.mark.parametrize('value', ['abc', '-1', '1.5', ''])
def test_history_limit_invalid_is_400(client, value):
    resp = client.get('/api/history?limit=' + value)
    assert resp.status_code == 400
    assert 'limit' in resp.get_json()['error']


def test_frame_ancestors_not_set_by_default(client):
    assert 'frame-ancestors' not in client.get('/ping').headers['Content-Security-Policy']


def test_frame_ancestors_accepts_safe_value():
    value = "'self' http://homeassistant.local:8123"
    assert app.sanitize_frame_ancestors(value) == value


def test_frame_ancestors_ignores_unsafe_value(caplog):
    with caplog.at_level(logging.WARNING):
        assert app.sanitize_frame_ancestors("'self'; script-src *") == ''
    assert 'Ignoring FRAME_ANCESTORS' in caplog.text


def _reject_constant(token):
    raise ValueError(f'non-finite constant {token} in API response')


@pytest.mark.usefixtures('reset_state_fixture')
def test_non_finite_upstream_never_reaches_api(client, monkeypatch):
    """A non-finite poll is a failed poll, so every route stays valid JSON."""
    body = b'{"now": Infinity, "aircraft": [{"hex": "a1b2c3", "lat": 54.0, "lon": -1.0}]}'
    monkeypatch.setattr(app, '_session', FakeSession(body))

    def stop(_):
        raise SystemExit

    monkeypatch.setattr(app.time, 'sleep', stop)
    with pytest.raises(SystemExit):
        app.update_aircraft_data()

    for route in ('/api/aircraft', '/api/stats', '/api/health'):
        text = client.get(route).get_data(as_text=True)
        json.loads(text, parse_constant=_reject_constant)
    assert app.aircraft_data['aircraft'] == []


@pytest.mark.usefixtures('reset_state_fixture')
def test_each_distinct_poll_failure_cause_is_logged(caplog, monkeypatch):
    """After the first failure, a later different cause must still warn.

    The README says the log explains a broken connection; once the poller was
    marked disconnected the old code logged every later cause at debug only,
    so a 401/403/TLS/DNS change was invisible at the default log level.
    """
    results = iter([
        (None, 'HTTP 401'),
        (None, 'HTTP 401'),
        ({'now': int(time.time()), 'aircraft': []}, None),  # recovered
        (None, 'HTTP 401'),
        (None, 'HTTP 403'),
    ])

    def fake_fetch():
        return next(results)

    sleeps = []

    def stop(_):
        # One sleep per loop pass: let every scripted poll run, then stop.
        sleeps.append(_)
        if len(sleeps) == 5:
            raise SystemExit

    monkeypatch.setattr(app, 'fetch_aircraft_data', fake_fetch)
    monkeypatch.setattr(app.time, 'sleep', stop)
    with caplog.at_level(logging.WARNING):
        with pytest.raises(SystemExit):
            app.update_aircraft_data()

    warnings = [r.getMessage() for r in caplog.records
                if r.levelno == logging.WARNING
                and 'Cannot get data' in r.getMessage()]
    # First 401, the repeated 401 stays at debug, then 401 again after the
    # successful poll, then the changed cause 403.
    assert len(warnings) == 3
    assert 'HTTP 401' in warnings[0]
    assert 'HTTP 401' in warnings[1]
    assert 'HTTP 403' in warnings[2]
