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


def test_simple_start_works_through_a_symlink(tmp_path):
    """A symlink in ~/bin must still find the checkout's app directory.

    `cd "$(dirname "$0")/..."` followed the symlink's directory instead of its
    target, so the script exited 1 before starting the app.
    """
    link = tmp_path / 'simple-start'
    link.symlink_to(ROOT / 'simple-start.sh')
    stub_dir = tmp_path / 'bin'
    stub_dir.mkdir()
    stub = stub_dir / 'python3'
    stub.write_text('#!/bin/sh\nprintf "%s\\n" "$PWD"\n')
    stub.chmod(0o755)
    env = dict(os.environ)
    env.update(PATH=f'{stub_dir}{os.pathsep}{env.get("PATH", "")}')
    result = subprocess.run([str(link)], cwd=str(tmp_path), env=env,
                            capture_output=True, text=True, check=True)
    assert result.stdout.splitlines()[-1] == str(ROOT / 'tar1090' / 'rootfs' / 'app')


def test_simple_start_rejects_a_non_numeric_web_port(tmp_path):
    env = dict(os.environ)
    env.update(WEB_PORT='not-a-port')
    result = subprocess.run([str(ROOT / 'simple-start.sh')], cwd=ROOT,
                            env=env, capture_output=True, text=True)
    assert result.returncode == 1
    assert 'WEB_PORT must be a number' in result.stderr


def test_simple_start_rejects_an_out_of_range_web_port(tmp_path):
    for bad in ('0', '65536', '999999'):
        env = dict(os.environ)
        env.update(WEB_PORT=bad)
        result = subprocess.run([str(ROOT / 'simple-start.sh')], cwd=ROOT,
                                env=env, capture_output=True, text=True)
        assert result.returncode == 1, bad
        assert 'WEB_PORT must be between 1 and 65535' in result.stderr, bad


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
    with pytest.raises((ConnectionResetError, ConnectionAbortedError,
                        http.client.RemoteDisconnected, ssl.SSLError)):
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
def test_each_connection_serves_one_request_and_closes(tmp_path):
    """The stdlib WSGI handler is HTTP/1.0 with no keep-alive.

    A previous version asserted `conn.sock is sock`, which was vacuously true:
    the HTTP/1.0 response had already closed the socket, so both were None.
    http.client then transparently reconnected for the second request. The
    real contract is one request per connection, so every poll pays a fresh
    TCP/TLS handshake.
    """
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
        assert first.version == 10  # HTTP/1.0
        assert first.read() == b'pong'
        # The server closed after one response; http.client drops the socket.
        assert conn.sock is None
        # A second poll still works, but on a new connection.
        conn.request('GET', '/api/health')
        second = conn.getresponse()
        assert second.status == 200
        assert json.loads(second.read())['status'] in ('healthy', 'degraded')
        assert second.version == 10
    finally:
        conn.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.skipif(not shutil.which('openssl'), reason='openssl missing')
def test_trickling_client_is_closed_at_the_connection_budget(tmp_path):
    """A byte trickle must not hold a slot past the absolute budget.

    settimeout(10) is per recv, so without an absolute deadline a client that
    sends one byte every few seconds keeps its slot and thread forever; with
    max_connections taken, every real client is then refused.
    """
    cert, key = _make_cert(tmp_path)
    port = _free_port()
    budget = 1.0
    server = app.make_tls_server(app.app, '127.0.0.1', port, cert, key,
                                 max_connections=1, connection_budget=budget)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    ctx = ssl.create_default_context(cafile=cert)
    ctx.check_hostname = False
    tls = ctx.wrap_socket(socket.create_connection(('127.0.0.1', port), timeout=5),
                          server_hostname='localhost')
    stop = threading.Event()

    def trickle():
        try:
            # A partial request line: the handler blocks in readline waiting
            # for the newline, and each byte resets the 10 s per-recv timeout.
            tls.sendall(b'GET /ping HTT')
            while not stop.wait(0.2):
                tls.send(b'T')
        except OSError:
            pass

    trickler = threading.Thread(target=trickle, daemon=True)
    trickler.start()
    try:
        assert _wait_until(lambda: server.connection_slots._value == 0, timeout=2), \
            'the trickling connection never took the only slot'
        assert _wait_until(lambda: server.connection_slots._value == 1,
                           timeout=budget + 4), \
            'the trickling connection outlived the absolute connection budget'
        # The freed slot serves a real client again.
        with urllib.request.urlopen(f'https://localhost:{port}/ping',
                                    context=ctx, timeout=5) as resp:
            assert resp.read() == b'pong'
    finally:
        stop.set()
        try:
            tls.close()
        except OSError:
            pass
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_generated_tls_private_key_is_gitignored():
    """make-cert.sh writes into the checkout; its key must not be committable."""
    patterns = {line.strip() for line in (ROOT / '.gitignore').read_text().splitlines()}
    assert 'certs/' in patterns
    assert '*.key' in patterns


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


def test_simple_start_redacts_host_credentials(tmp_path):
    """TAR1090_HOST may carry userinfo; the standalone startup line must not
    echo the password to stdout/Supervisor logs."""
    stub_dir = tmp_path / 'bin'
    stub_dir.mkdir()
    stub = stub_dir / 'python3'
    stub.write_text('#!/bin/sh\nexit 0\n')
    stub.chmod(0o755)
    env = dict(os.environ)
    env.update(PATH=f'{stub_dir}{os.pathsep}{env.get("PATH", "")}',
               TAR1090_HOST='http://user:hunter2@example.test')
    result = subprocess.run([str(ROOT / 'simple-start.sh')], cwd=ROOT, env=env,
                            capture_output=True, text=True, check=True)
    assert 'hunter2' not in result.stdout
    assert 'Connecting to tar1090 at example.test' in result.stdout
