"""Tests for the stale-data logic: data_age, data_is_stale."""

import time

import pytest

import app


@pytest.mark.usefixtures('reset_state_fixture')
def test_no_data_ever_is_stale():
    assert app.last_success is None
    assert app.data_age() is None
    assert app.data_is_stale() is True


@pytest.mark.usefixtures('reset_state_fixture')
def test_recent_data_is_fresh():
    app.last_success = time.monotonic()
    assert app.data_age() is not None
    assert app.data_age() <= app.STALE_AFTER
    assert app.data_is_stale() is False


@pytest.mark.usefixtures('reset_state_fixture')
def test_old_data_is_stale():
    app.last_success = time.monotonic() - (app.STALE_AFTER + 1)
    assert app.data_is_stale() is True


@pytest.mark.usefixtures('reset_state_fixture')
def test_boundary_age_is_not_stale(monkeypatch):
    # Strictly-greater comparison: exactly STALE_AFTER seconds is still fresh.
    now = 1000.0
    monkeypatch.setattr(app.time, 'monotonic', lambda: now)
    app.last_success = now - app.STALE_AFTER
    assert app.data_is_stale() is False
    app.last_success = now - app.STALE_AFTER - 0.001
    assert app.data_is_stale() is True


def test_stale_after_tracks_update_interval():
    # max(10, 3 * UPDATE_INTERVAL + 5): 1 s poll gives the 10 s floor.
    assert app.STALE_AFTER >= 10
    assert app.STALE_AFTER == max(10, 3 * app.UPDATE_INTERVAL + 5)


@pytest.mark.usefixtures('reset_state_fixture')
def test_frozen_upstream_payload_is_stale_although_polls_succeed():
    """readsb can die while tar1090 keeps serving the last aircraft.json.

    Every poll then parses, so last_success stays fresh; the payload's `now`
    is what shows the aircraft are frozen. The corrected contract is based on
    the value no longer advancing, not on a comparison with our wall clock.
    """
    app.last_success = time.monotonic()
    app.payload_now = 1_700_000_000
    app.payload_progress_at = time.monotonic() - (app.STALE_AFTER + 1)
    assert app.data_is_stale() is True


@pytest.mark.usefixtures('reset_state_fixture')
def test_fixed_upstream_clock_offset_is_not_stale():
    """A clock offset alone must not report a healthy, advancing feed stale.

    The old check compared payload `now` with time.time(); an upstream clock
    an hour slow kept the feed permanently "degraded".
    """
    app.last_success = time.monotonic()
    app.payload_now = time.time() - 3600
    app.payload_progress_at = time.monotonic()
    assert app.data_is_stale() is False
    app.payload_now = time.time() + 600  # and an upstream clock ahead
    assert app.data_is_stale() is False


@pytest.mark.usefixtures('reset_state_fixture')
def test_upstream_clock_ahead_does_not_mask_a_frozen_payload():
    """A payload `now` in the future must not hide a frozen feed."""
    app.last_success = time.monotonic()
    app.payload_now = time.time() + 600
    app.payload_progress_at = time.monotonic() - (app.STALE_AFTER + 1)
    assert app.data_is_stale() is True


@pytest.mark.usefixtures('reset_state_fixture')
def test_payload_progress_boundary_is_not_stale(monkeypatch):
    now = 1000.0
    monkeypatch.setattr(app.time, 'monotonic', lambda: now)
    app.last_success = now
    app.payload_progress_at = now - app.STALE_AFTER
    assert app.data_is_stale() is False
    app.payload_progress_at = now - app.STALE_AFTER - 0.001
    assert app.data_is_stale() is True


@pytest.mark.usefixtures('reset_state_fixture')
def test_note_payload_progress_resets_only_when_now_changes():
    seen = time.monotonic()
    assert app.note_payload_progress({'now': 100}, seen) is True
    assert app.payload_now == 100
    assert app.payload_progress_at == seen
    # The same `now` on a later poll means the feed did not advance.
    assert app.note_payload_progress({'now': 100}, seen + 1) is False
    assert app.payload_progress_at == seen
    assert app.note_payload_progress({'now': 101}, seen + 2) is True
    assert app.payload_now == 101
    assert app.payload_progress_at == seen + 2


@pytest.mark.usefixtures('reset_state_fixture')
@pytest.mark.parametrize('now', [None, 0, -1, 'yesterday', True])
def test_invalid_payload_now_does_not_count_as_progress(now):
    app.last_success = time.monotonic()
    data = {} if now is None else {'now': now}
    assert app.note_payload_progress(data, time.monotonic()) is False
    assert app.payload_progress_at is None
    assert app.data_is_stale() is False


@pytest.mark.usefixtures('reset_state_fixture')
@pytest.mark.parametrize('now', [None, 0, -1, 'yesterday'])
def test_missing_or_invalid_payload_now_falls_back_to_local_age(now):
    app.last_success = time.monotonic()
    app.aircraft_data = {"aircraft": [], "messages": 1}
    if now is not None:
        app.aircraft_data['now'] = now
    assert app.data_is_stale() is False
