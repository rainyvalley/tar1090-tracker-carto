"""fetch_aircraft_data() against a fake upstream (no network)."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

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


def test_new_session_ignores_the_proxy_environment():
    """An inherited HTTP_PROXY must not reroute the LAN/loopback poll."""
    session = app._new_session()
    assert session.trust_env is False
    session.close()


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


class FakeRaw:
    """The urllib3 stream behind a real response, exposing read1()."""

    def __init__(self, chunks, eof=True):
        self.chunks = list(chunks)
        self.eof = eof

    def read1(self, amt, decode_content=True):
        if not self.chunks:
            if self.eof:
                return b''
            # No terminating empty chunk: reading past the data must fail the
            # test rather than quietly end the stream.
            raise AssertionError('read1() called past the over-size cap')
        return self.chunks.pop(0)


class RawResponse(FakeResponse):
    def __init__(self, chunks, eof=True):
        super().__init__(b'')
        self.raw = FakeRaw(chunks, eof)


class RawSession(FakeSession):
    def __init__(self, chunks, eof=True):
        super().__init__(b'')
        self.chunks = list(chunks)
        self.eof = eof

    def get(self, url, **kwargs):
        self.calls += 1
        self.last = RawResponse(self.chunks, self.eof)
        return self.last


def test_oversized_response_refused_on_the_read1_stream(monkeypatch):
    """The size cap must apply to read1(), the branch real responses take.

    FakeResponse has no .raw, so the older test only reached the iter_content
    fallback; deleting the read1 cap left the suite green. The fake stream
    has no terminating empty chunk, so over-reading asserts.
    """
    monkeypatch.setattr(app, 'MAX_RESPONSE_BYTES', 16)
    session = RawSession([b'0123456789', b'abcdefghij', b'KLMNOPQRST'], eof=False)
    monkeypatch.setattr(app, '_session', session)
    data, error = app.fetch_aircraft_data()
    assert data is None
    assert 'larger than 16 bytes' in error
    # It stopped at the cap instead of draining (and asserting past) the stream.
    assert len(session.last.raw.chunks) == 1


def test_read1_stream_is_read_to_eof(monkeypatch):
    body = json.dumps(
        {'now': 1, 'aircraft': [{'hex': 'a1b2c3'}]}).encode()
    session = RawSession([body[:10], body[10:]])
    monkeypatch.setattr(app, '_session', session)
    data, error = app.fetch_aircraft_data()
    assert error is None
    assert data['aircraft'] == [{'hex': 'a1b2c3'}]


TRICKLE_BODY = json.dumps(
    {'now': 1, 'aircraft': [{'hex': 'a1b2c3', 'lat': 51.5, 'lon': -0.1}]}
).encode()


class TrickleHandler(BaseHTTPRequestHandler):
    """Send a valid body one byte at a time, never pausing long enough to time out."""

    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(TRICKLE_BODY)))
        self.end_headers()
        try:
            for byte in TRICKLE_BODY:
                self.wfile.write(bytes([byte]))
                self.wfile.flush()
                time.sleep(0.02)
        except OSError:  # the client hung up after the deadline
            pass

    def log_message(self, *args):
        pass


def test_trickling_upstream_is_cut_off_by_the_total_deadline(monkeypatch):
    """A per-read timeout only catches inactivity; a slow drip needs a deadline."""
    server = ThreadingHTTPServer(('127.0.0.1', 0), TrickleHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        session = requests.Session()
        session.trust_env = False  # do not route the loopback probe via a proxy
        monkeypatch.setattr(app, '_session', session)
        monkeypatch.setattr(
            app, 'TAR1090_URL',
            f'http://127.0.0.1:{server.server_address[1]}/data/aircraft.json')
        monkeypatch.setattr(app, 'FETCH_TOTAL_TIMEOUT', 0.3)
        started = time.monotonic()
        data, error = app.fetch_aircraft_data()
        elapsed = time.monotonic() - started
    finally:
        server.shutdown()
        server.server_close()
    assert data is None
    assert 'exceeded' in error
    assert elapsed < 2, f'fetch was not cut off promptly: {elapsed:.2f} s'


HEADER_TRICKLE = (b'HTTP/1.1 200 OK\r\n'
                  b'Content-Type: application/json\r\n'
                  b'Content-Length: 2\r\n\r\n{}')


class HeaderTrickleHandler(BaseHTTPRequestHandler):
    """Trickle the status line and headers, so requests blocks in getresponse()."""

    def do_GET(self):
        try:
            for byte in HEADER_TRICKLE:
                self.wfile.write(bytes([byte]))
                self.wfile.flush()
                time.sleep(0.05)
        except OSError:  # the client hung up at the deadline
            pass

    def log_message(self, *args):
        pass


def test_trickling_headers_are_cut_off_by_the_total_deadline(monkeypatch):
    """The deadline must also cover connect/status/header, not just the body.

    requests.get() returns only once the headers are complete, and its timeout
    is per recv; a header byte every 50 ms kept the poller blocked here for as
    long as the upstream chose.
    """
    server = ThreadingHTTPServer(('127.0.0.1', 0), HeaderTrickleHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # The real session with the tracked adapter: the deadline is enforced
        # by the connection watchdog, which needs the adapter's registration.
        session = app._new_session()
        session.trust_env = False
        monkeypatch.setattr(app, '_session', session)
        monkeypatch.setattr(
            app, 'TAR1090_URL',
            f'http://127.0.0.1:{server.server_address[1]}/data/aircraft.json')
        monkeypatch.setattr(app, 'FETCH_TOTAL_TIMEOUT', 0.3)
        started = time.monotonic()
        data, error = app.fetch_aircraft_data()
        elapsed = time.monotonic() - started
    finally:
        server.shutdown()
        server.server_close()
    assert data is None
    assert 'exceeded' in error
    assert elapsed < 2, f'fetch was not cut off promptly: {elapsed:.2f} s'
