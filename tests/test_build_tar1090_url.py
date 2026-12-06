"""Tests for app.build_tar1090_url against actual behavior."""

import logging
import os
import subprocess
import sys

import pytest

import app

APP_DIR = os.path.abspath(os.path.join(
    os.path.dirname(__file__), '..', 'tar1090', 'rootfs', 'app'))


def test_bare_ipv4_host():
    assert app.build_tar1090_url('192.0.2.100', 8080) == \
        'http://192.0.2.100:8080/data/aircraft.json'


def test_bare_hostname():
    assert app.build_tar1090_url('tar1090.local', 8080) == \
        'http://tar1090.local:8080/data/aircraft.json'


def test_whitespace_is_stripped():
    assert app.build_tar1090_url(' 192.0.2.100 ', '8080') == \
        'http://192.0.2.100:8080/data/aircraft.json'


def test_scheme_in_host_is_normalized():
    assert app.build_tar1090_url('http://192.0.2.100', 8080) == \
        'http://192.0.2.100:8080/data/aircraft.json'


def test_scheme_with_path_is_dropped():
    assert app.build_tar1090_url('http://192.0.2.100/data/aircraft.json', 8080) == \
        'http://192.0.2.100:8080/data/aircraft.json'


def test_port_in_host_wins():
    result = app.build_tar1090_url('http://192.0.2.100:9001', 8080)
    assert result == 'http://192.0.2.100:9001/data/aircraft.json'


def test_port_in_host_plain():
    result = app.build_tar1090_url('192.0.2.100:9001', 8080)
    assert result == 'http://192.0.2.100:9001/data/aircraft.json'


def test_port_in_host_same_as_port_is_no_change(caplog):
    # Same port spelled in the host: no override warning.
    with caplog.at_level(logging.WARNING):
        result = app.build_tar1090_url('192.0.2.100:8080', 8080)
    assert result == 'http://192.0.2.100:8080/data/aircraft.json'
    assert 'instead of tar1090_port' not in caplog.text


def test_port_in_host_differing_port_warns(caplog):
    with caplog.at_level(logging.WARNING):
        result = app.build_tar1090_url('192.0.2.100:9001', 8080)
    assert result == 'http://192.0.2.100:9001/data/aircraft.json'
    assert 'Using port 9001 from tar1090_host instead of tar1090_port 8080' in caplog.text


def test_ipv6_bare_literal_is_bracketed():
    result = app.build_tar1090_url('2001:db8::1', 8080)
    assert result == 'http://[2001:db8::1]:8080/data/aircraft.json'


def test_ipv6_bracketed_literal():
    result = app.build_tar1090_url('[2001:db8::1]', 8080)
    assert result == 'http://[2001:db8::1]:8080/data/aircraft.json'


def test_invalid_host_falls_back_to_raw_value(caplog):
    # Unparseable: used verbatim after the error log, brackets skipped.
    with caplog.at_level(logging.ERROR):
        result = app.build_tar1090_url('not a host!', 8080)
    assert result == 'http://not a host!:8080/data/aircraft.json'
    assert 'is not a valid host name or IP address' in caplog.text


def test_empty_host_falls_back_to_raw_value():
    result = app.build_tar1090_url('', 8080)
    assert result == 'http://:8080/data/aircraft.json'


def test_none_host_falls_back_to_raw_value():
    result = app.build_tar1090_url(None, 8080)
    assert result == 'http://:8080/data/aircraft.json'


def test_https_host_is_honoured(caplog):
    with caplog.at_level(logging.WARNING):
        result = app.build_tar1090_url('https://feeder.local', 8080)
    assert result == 'https://feeder.local:443/data/aircraft.json'
    assert 'using 443 instead of tar1090_port 8080' in caplog.text


def test_https_host_with_port_uses_that_port(caplog):
    with caplog.at_level(logging.WARNING):
        result = app.build_tar1090_url('https://feeder.local:8443', 8080)
    assert result == 'https://feeder.local:8443/data/aircraft.json'
    assert 'instead of tar1090_port' in caplog.text


def test_https_host_with_explicit_443_does_not_warn_about_port(caplog):
    with caplog.at_level(logging.WARNING):
        result = app.build_tar1090_url('https://feeder.local:443', 443)
    assert result == 'https://feeder.local:443/data/aircraft.json'
    assert 'instead of tar1090_port' not in caplog.text


def test_https_host_keeps_tls_and_drops_path(caplog):
    with caplog.at_level(logging.WARNING):
        result = app.build_tar1090_url('https://feeder.local/data/aircraft.json', 8080)
    assert result == 'https://feeder.local:443/data/aircraft.json'
    assert 'includes a path' in caplog.text


def test_https_host_does_not_downgrade_to_http():
    assert app.build_tar1090_url('https://feeder.local:443', 8080).startswith('https://')


def test_non_numeric_port_falls_back_to_configured_port(caplog):
    # SplitResult.port raises ValueError lazily; it must not escape.
    with caplog.at_level(logging.ERROR):
        result = app.build_tar1090_url('192.0.2.100:8080abc', 8080)
    assert result == 'http://192.0.2.100:8080/data/aircraft.json'
    assert 'invalid or out-of-range port' in caplog.text


def test_out_of_range_port_falls_back_to_configured_port(caplog):
    with caplog.at_level(logging.ERROR):
        result = app.build_tar1090_url('192.0.2.100:99999', 8080)
    assert result == 'http://192.0.2.100:8080/data/aircraft.json'
    assert 'invalid or out-of-range port' in caplog.text


@pytest.mark.parametrize('host', ['192.0.2.100:8080abc', '192.0.2.100:99999'])
def test_import_with_invalid_port_in_host_does_not_crash(host):
    # The module builds TAR1090_URL at import time, before __main__.
    env = dict(os.environ, TAR1090_HOST=host)
    result = subprocess.run(
        [sys.executable, '-c', 'import app; print(app.TAR1090_URL)'],
        cwd=APP_DIR, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert 'http://192.0.2.100:8080/data/aircraft.json' in result.stdout


def test_unsupported_scheme_falls_back_to_http(caplog):
    with caplog.at_level(logging.ERROR):
        result = app.build_tar1090_url('ftp://feeder.local', 8080)
    assert result == 'http://feeder.local:8080/data/aircraft.json'
    assert "unsupported scheme 'ftp'" in caplog.text


def test_credentials_in_host_are_dropped_with_a_warning(caplog):
    """tar1090 has no basic auth: the credentials never reach the URL."""
    with caplog.at_level(logging.WARNING):
        result = app.build_tar1090_url('http://user:hunter2@feeder.local', 8080)
    assert result == 'http://feeder.local:8080/data/aircraft.json'
    assert 'credentials' in caplog.text
    assert 'hunter2' not in caplog.text


def test_https_without_port_log_redacts_credentials(caplog):
    """The port-override warning on the https path must not leak userinfo.

    Every other tar1090_host log line redacts; this branch logged the raw
    value, so a pasted https URL put the password in the Supervisor log.
    """
    with caplog.at_level(logging.WARNING):
        result = app.build_tar1090_url('https://user:hunter2@feeder.local', 8080)
    assert result == 'https://feeder.local:443/data/aircraft.json'
    assert 'using 443 instead of tar1090_port 8080' in caplog.text
    assert 'hunter2' not in caplog.text
    assert '***' in caplog.text


def test_invalid_host_log_and_fallback_drop_credentials(caplog):
    with caplog.at_level(logging.ERROR):
        result = app.build_tar1090_url('http://user:hunter2@bad host!', 8080)
    assert 'hunter2' not in caplog.text
    assert 'hunter2' not in result
