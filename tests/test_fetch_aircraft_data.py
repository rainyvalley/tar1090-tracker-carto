"""fetch_aircraft_data() against a fake upstream (no network)."""

import json

import pytest

import app


class FakeResponse:
    status_code = 200

    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        yield self.body


class FakeSession:
    def __init__(self, body):
        self.body = body
        self.calls = 0

    def get(self, url, **kwargs):
        self.calls += 1
        return FakeResponse(self.body)


def test_polls_reuse_one_session(monkeypatch):
    session = FakeSession(json.dumps({'now': 1, 'aircraft': [{'hex': 'abc123'}]}).encode())
    monkeypatch.setattr(app, '_session', session)
    for _ in range(3):
        data, error = app.fetch_aircraft_data()
        assert error is None
        assert data['aircraft'] == [{'hex': 'abc123'}]
    assert session.calls == 3


def test_non_aircraft_json_rejected(monkeypatch):
    monkeypatch.setattr(app, '_session', FakeSession(b'[1, 2, 3]'))
    data, error = app.fetch_aircraft_data()
    assert data is None
    assert 'aircraft.json' in error


def test_redirects_are_not_followed(monkeypatch):
    seen = {}

    class RedirectResponse(FakeResponse):
        status_code = 302

    class RedirectSession(FakeSession):
        def get(self, url, **kwargs):
            seen.update(kwargs)
            return RedirectResponse(b'')

    monkeypatch.setattr(app, '_session', RedirectSession(b''))
    data, error = app.fetch_aircraft_data()
    assert data is None
    assert 'redirect' in error
    assert seen['allow_redirects'] is False


@pytest.mark.parametrize('literal', [b'NaN', b'Infinity', b'-Infinity'])
def test_non_finite_constant_rejected(monkeypatch, literal):
    """NaN/Infinity literals are invalid JSON and must fail the poll."""
    body = b'{"now": ' + literal + b', "aircraft": []}'
    monkeypatch.setattr(app, '_session', FakeSession(body))
    data, error = app.fetch_aircraft_data()
    assert data is None
    assert 'non-finite' in error


def test_non_finite_overflow_rejected(monkeypatch):
    """1e309 becomes inf without parse_constant, so the post-parse walk counts."""
    body = b'{"now": 1e309, "aircraft": [{"hex": "a1b2c3"}]}'
    monkeypatch.setattr(app, '_session', FakeSession(body))
    data, error = app.fetch_aircraft_data()
    assert data is None
    assert 'non-finite' in error


def test_non_finite_nested_field_rejected(monkeypatch):
    body = b'{"now": 1, "aircraft": [{"hex": "a1b2c3", "alt_baro": -1e309}]}'
    monkeypatch.setattr(app, '_session', FakeSession(body))
    data, error = app.fetch_aircraft_data()
    assert data is None
    assert 'non-finite' in error


def test_oversized_response_refused(monkeypatch):
    monkeypatch.setattr(app, 'MAX_RESPONSE_BYTES', 16)
    monkeypatch.setattr(app, '_session',
                        FakeSession(b'{"now": 1, "aircraft": [{"hex": "a1b2c3"}]}'))
    data, error = app.fetch_aircraft_data()
    assert data is None
    assert 'larger than 16 bytes' in error
