"""History snapshots are rate limited and size capped."""

import time

import pytest

import app



def _poll_once(monkeypatch, aircraft):
    data = {"aircraft": aircraft, "now": 1, "messages": 1}
    monkeypatch.setattr(app, 'fetch_aircraft_data', lambda: (data, None))

    def stop(_):
        raise SystemExit

    monkeypatch.setattr(app.time, 'sleep', stop)
    with pytest.raises(SystemExit):
        app.update_aircraft_data()


@pytest.mark.usefixtures('reset_state_fixture')
def test_history_gets_one_snapshot_per_spacing(monkeypatch):
    monkeypatch.setattr(app, 'last_history', None)
    _poll_once(monkeypatch, [{"hex": "a1b2c3"}])
    _poll_once(monkeypatch, [{"hex": "a1b2c3"}])  # immediately after: skipped
    assert len(app.aircraft_history) == 1
    monkeypatch.setattr(app, 'last_history', time.monotonic() - app.HISTORY_MIN_SPACING - 1)
    _poll_once(monkeypatch, [{"hex": "a1b2c3"}])
    assert len(app.aircraft_history) == 2


@pytest.mark.usefixtures('reset_state_fixture')
def test_oversized_feed_is_not_kept_in_history(monkeypatch):
    monkeypatch.setattr(app, 'last_history', None)
    many = [{"hex": "%06x" % i} for i in range(app.HISTORY_MAX_AIRCRAFT + 1)]
    _poll_once(monkeypatch, many)
    assert len(app.aircraft_history) == 0


def _snapshot(padding):
    return {"aircraft": [{"hex": "a1b2c3", "pad": "x" * padding}],
            "now": 1, "messages": 1}


def _serialized_size(data):
    import json
    return len(json.dumps(data, separators=(',', ':')).encode('utf-8'))


@pytest.mark.usefixtures('reset_state_fixture')
def test_history_byte_cap_drops_the_oldest_snapshots(monkeypatch):
    monkeypatch.setattr(app, 'HISTORY_LENGTH', 100)
    data = _snapshot(300)
    size = _serialized_size(data)
    monkeypatch.setattr(app, 'HISTORY_MAX_BYTES', size * 3 + size // 2)

    for index in range(5):
        app.record_history(dict(data, index=index))

    assert len(app.aircraft_history) == 3
    assert [entry['index'] for entry in app.aircraft_history] == [2, 3, 4]
    assert sum(app.history_bytes) <= app.HISTORY_MAX_BYTES
    assert len(app.history_bytes) == len(app.aircraft_history)


@pytest.mark.usefixtures('reset_state_fixture')
def test_single_snapshot_over_the_whole_budget_is_skipped(monkeypatch):
    monkeypatch.setattr(app, 'HISTORY_MAX_BYTES', 1000)
    app.record_history(_snapshot(2000))
    assert len(app.aircraft_history) == 0
    assert len(app.history_bytes) == 0


@pytest.mark.usefixtures('reset_state_fixture')
def test_history_keeps_newest_within_both_caps(monkeypatch):
    monkeypatch.setattr(app, 'HISTORY_LENGTH', 2)
    monkeypatch.setattr(app, 'HISTORY_MAX_BYTES', 10 ** 6)
    for index in range(4):
        app.record_history(dict(_snapshot(10), index=index))
    assert [entry['index'] for entry in app.aircraft_history] == [2, 3]
    assert len(app.history_bytes) == 2


@pytest.mark.usefixtures('reset_state_fixture')
def test_history_endpoint_serializes_at_most_the_byte_cap(monkeypatch):
    monkeypatch.setattr(app, 'SHOW_HISTORY', True)
    monkeypatch.setattr(app, 'HISTORY_LENGTH', 12)
    data = _snapshot(400)
    size = _serialized_size(data)
    monkeypatch.setattr(app, 'HISTORY_MAX_BYTES', size * 2)
    for _ in range(6):
        app.record_history(data)

    with app.app.test_client() as client:
        response = client.get('/api/history')
        assert response.status_code == 200
        payload = response.get_data()
        assert len(payload) <= app.HISTORY_MAX_BYTES + 64, len(payload)
        assert len(response.get_json()['history']) == 2

        limited = client.get('/api/history?limit=1').get_json()['history']
        assert len(limited) == 1
