"""Opt-in HTTPS for standalone runs: warnings, TLS round trip and limits."""

import http.client
import json
import os
import pathlib
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.request

import pytest

import app

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP = ROOT / 'tar1090' / 'rootfs' / 'app' / 'app.py'


def _free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _wait_until(predicate, timeout=10.0, interval=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def _make_cert(tmp_path):
    subprocess.run([str(ROOT / 'scripts' / 'make-cert.sh'), str(tmp_path)],
                   check=True, capture_output=True)
    return str(tmp_path / 'tracker.crt'), str(tmp_path / 'tracker.key')



def test_no_warning_on_loopback_or_tls_or_addon():
    assert app.tls_warnings('127.0.0.1', '', '') == []
    assert app.tls_warnings('0.0.0.0', '/c', '/k') == []
    assert app.tls_warnings('0.0.0.0', '', '', addon=True) == []


def test_warns_on_exposed_plain_http():
    out = app.tls_warnings('0.0.0.0', '', '')
    assert len(out) == 1 and 'plain HTTP' in out[0]


def test_half_set_is_reported():
    assert 'both' in app.tls_warnings('127.0.0.1', '/c', '')[0]


def test_simple_start_resolves_relative_tls_paths(tmp_path):
    """The README's relative cert paths must survive the script's cd into app/."""
    stub_dir = tmp_path / 'bin'
    stub_dir.mkdir()
    stub = stub_dir / 'python3'
    stub.write_text('#!/bin/sh\nprintf "%s\\n%s\\n" "$WEB_TLS_CERT" "$WEB_TLS_KEY"\n')
    stub.chmod(0o755)
    env = dict(os.environ)
    env.update(PATH=f'{stub_dir}{os.pathsep}{env.get("PATH", "")}',
               WEB_TLS_CERT='certs/tracker.crt',
               WEB_TLS_KEY='certs/tracker.key')
    result = subprocess.run([str(ROOT / 'simple-start.sh')], cwd=ROOT, env=env,
                            capture_output=True, text=True, check=True)
    assert result.stdout.splitlines()[-2:] == [
        str(ROOT / 'certs/tracker.crt'), str(ROOT / 'certs/tracker.key')]


@pytest.mark.skipif(not shutil.which('openssl'), reason='openssl missing')
def test_serves_https_with_generated_cert(tmp_path):
    subprocess.run([str(ROOT / 'scripts' / 'make-cert.sh'), str(tmp_path)],
                   check=True, capture_output=True)
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    threading.Thread(
        target=app.serve_https,
        args=(app.app, '127.0.0.1', port,
              str(tmp_path / 'tracker.crt'), str(tmp_path / 'tracker.key')),
        daemon=True).start()
    ctx = ssl.create_default_context(cafile=str(tmp_path / 'tracker.crt'))
    for _ in range(50):
        try:
            with urllib.request.urlopen(f'https://localhost:{port}/ping',
                                        context=ctx, timeout=2) as r:
                assert r.read().decode() == 'pong'
            break
        except (urllib.error.URLError, ConnectionError):
            time.sleep(0.1)
    else:
        pytest.fail('HTTPS server never answered')
    # a plain HTTP request to the TLS port must not be served
    with pytest.raises(Exception):
        urllib.request.urlopen(f'http://127.0.0.1:{port}/ping', timeout=3)


@pytest.mark.skipif(not shutil.which('openssl'), reason='openssl missing')
def test_refuses_connections_over_the_cap_and_recovers(tmp_path):
    """SEC-3: at most max_connections threads; a freed slot serves again."""
    cert, key = _make_cert(tmp_path)
    port = _free_port()
    server = app.make_tls_server(app.app, '127.0.0.1', port, cert, key,
                                 max_connections=1)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    # Hold the only slot with a connection that never completes a handshake.
    holder = socket.create_connection(('127.0.0.1', port), timeout=5)
    try:
        assert _wait_until(lambda: server.connection_slots._value == 0), \
            'the handshake-stalling connection did not take the only slot'
        extra = socket.create_connection(('127.0.0.1', port), timeout=5)
        try:
            extra.settimeout(5)
            # Closed at once rather than queued or thread-per-connection.
            assert extra.recv(1) == b''
        finally:
            extra.close()
    finally:
        holder.close()

    assert _wait_until(lambda: server.connection_slots._value == 1), \
        'the slot was not released when the stalled client went away'
    try:
        ctx = ssl.create_default_context(cafile=cert)
        with urllib.request.urlopen(f'https://localhost:{port}/ping',
                                    context=ctx, timeout=5) as resp:
            assert resp.read() == b'pong'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(not shutil.which('openssl'), reason='openssl missing')
def test_one_connection_serves_several_requests(tmp_path):
    """EFF-4: HTTP/1.1 keep-alive means one TLS handshake for many polls."""
    cert, key = _make_cert(tmp_path)
    port = _free_port()
    server = app.make_tls_server(app.app, '127.0.0.1', port, cert, key)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    ctx = ssl.create_default_context(cafile=cert)
    ctx.check_hostname = False  # the test cert may name localhost only
    conn = http.client.HTTPSConnection('127.0.0.1', port, context=ctx, timeout=5)
    try:
        conn.request('GET', '/ping')
        first = conn.getresponse()
        assert first.status == 200
        assert first.read() == b'pong'
        sock = conn.sock
        conn.request('GET', '/api/health')
        second = conn.getresponse()
        assert second.status == 200
        assert json.loads(second.read())['status'] in ('healthy', 'degraded')
        # Same socket: the second request reused the TLS session.
        assert conn.sock is sock
    finally:
        conn.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_tls_start_failure_exits_one_without_plain_http(tmp_path):
    """SEC-4: a broken cert must stop the server, never expose the page."""
    env = dict(os.environ)
    env.pop('TRACKER_ADDON', None)
    env.update({
        'BIND_HOST': '127.0.0.1',
        'WEB_PORT': str(_free_port()),
        'WEB_TLS_CERT': str(tmp_path / 'missing.crt'),
        'WEB_TLS_KEY': str(tmp_path / 'missing.key'),
        'TAR1090_HOST': '127.0.0.1',
        'TAR1090_PORT': '1',
    })
    result = subprocess.run([sys.executable, str(APP)], cwd=str(APP.parent),
                            env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 1, result.stdout + result.stderr
    output = result.stdout + result.stderr
    assert 'refusing to fall back to plain HTTP' in output
    assert 'Starting web server (waitress)' not in output
    assert 'Serving plain HTTP' not in output
