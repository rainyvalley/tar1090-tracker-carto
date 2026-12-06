"""The bounded plain-HTTP server used for the unauthenticated direct port.

app.py used to hand this port to waitress. Its defaults (100 connections, an
inactivity-only channel timeout) let about a hundred slow clients wedge the
server until the Supervisor watchdog restarted the add-on, and a slow reader
made it spool multi-MB /api/history or /api/trails responses through /tmp.
Plain HTTP now uses the same stdlib wsgiref server as the HTTPS listener: a
connection cap, an absolute per-connection deadline, and responses streamed
straight to the socket.
"""

import http.client
import os
import pathlib
import socket
import subprocess
import sys
import threading
import time
import wsgiref.simple_server

import app

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_PY = ROOT / 'tar1090' / 'rootfs' / 'app' / 'app.py'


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


def _start_plain(server_app=app.app, **kwargs):
    port = _free_port()
    server = app.make_bounded_server(server_app, '127.0.0.1', port, **kwargs)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port, thread


def test_plain_server_is_the_bounded_stdlib_server():
    """No waitress: its outbuf is what spooled large responses to /tmp."""
    server = app.make_bounded_server(app.app, '127.0.0.1', 0)
    try:
        assert isinstance(server, wsgiref.simple_server.WSGIServer)
        assert server.connection_slots._value == app.MAX_CONNECTIONS
    finally:
        server.server_close()


def test_plain_server_serves_requests():
    server, port, thread = _start_plain()
    try:
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
        try:
            conn.request('GET', '/ping')
            response = conn.getresponse()
            assert response.status == 200
            assert response.read() == b'pong'
        finally:
            conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_plain_server_refuses_connections_over_the_cap():
    """A slow client must not be able to take more than max_connections."""
    started = threading.Event()
    release = threading.Event()

    def blocking_app(environ, start_response):
        started.set()
        release.wait(10)
        start_response('200 OK', [('Content-Type', 'text/plain')])
        return [b'ok']

    server, port, thread = _start_plain(
        blocking_app, max_connections=1)
    holder = socket.create_connection(('127.0.0.1', port), timeout=5)
    try:
        holder.sendall(b'GET / HTTP/1.1\r\nHost: x\r\n\r\n')
        assert _wait_until(lambda: server.connection_slots._value == 0), \
            'the stalled request did not take the only slot'
        assert started.wait(5), 'the request never reached the app'
        extra = socket.create_connection(('127.0.0.1', port), timeout=5)
        try:
            extra.settimeout(5)
            # Closed at once rather than queued or served thread-per-connection.
            assert extra.recv(1) == b''
        finally:
            extra.close()
    finally:
        release.set()
        holder.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_trickling_client_is_closed_at_the_connection_budget():
    """A partial request line must not hold a slot past the absolute budget.

    settimeout(10) is per recv, so a client sending one byte every few seconds
    resets it forever; with the cap reached, real clients are then refused.
    """
    budget = 1.0
    server, port, thread = _start_plain(
        max_connections=1, connection_budget=budget)
    sock = socket.create_connection(('127.0.0.1', port), timeout=5)
    stop = threading.Event()

    def trickle():
        try:
            sock.sendall(b'GET /ping HTT')
            while not stop.wait(0.2):
                sock.send(b'T')
        except OSError:
            pass

    trickler = threading.Thread(target=trickle, daemon=True)
    trickler.start()
    try:
        assert _wait_until(lambda: server.connection_slots._value == 0,
                           timeout=2), \
            'the trickling connection never took the only slot'
        assert _wait_until(lambda: server.connection_slots._value == 1,
                           timeout=budget + 4), \
            'the trickling connection outlived the absolute connection budget'
        # The freed slot serves a real client again.
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
        try:
            conn.request('GET', '/ping')
            assert conn.getresponse().read() == b'pong'
        finally:
            conn.close()
    finally:
        stop.set()
        try:
            sock.close()
        except OSError:
            pass
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_module_starts_the_plain_http_server_without_waitress():
    """Run app.py as __main__ and reach it over HTTP.

    The old waitress path was reachable only through the module; this checks
    the real entry point now serves the direct port with the bounded server.
    """
    port = _free_port()
    env = dict(os.environ,
               BIND_HOST='127.0.0.1',
               WEB_PORT=str(port),
               TAR1090_HOST='127.0.0.1',
               TAR1090_PORT='1')
    env.pop('WEB_TLS_CERT', None)
    env.pop('WEB_TLS_KEY', None)
    proc = subprocess.Popen([sys.executable, str(APP_PY)], env=env,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    try:
        def ping():
            try:
                conn = http.client.HTTPConnection(
                    '127.0.0.1', port, timeout=1)
                try:
                    conn.request('GET', '/ping')
                    return conn.getresponse().read() == b'pong'
                finally:
                    conn.close()
            except OSError:
                return False

        assert _wait_until(ping, timeout=15), \
            'the plain HTTP server never answered /ping'
    finally:
        proc.terminate()
        try:
            output, _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            output, _ = proc.communicate()
    assert 'Starting web server (HTTP)' in output
    assert 'waitress' not in output.lower()
