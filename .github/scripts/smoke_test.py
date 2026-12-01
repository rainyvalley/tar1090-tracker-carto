#!/usr/bin/env python3
"""Container smoke test, run inside the built add-on image (ci.yml docker job).

Asserts the app comes up through its real run.sh entrypoint with a mounted
options.json and answers on the ingress port, and that the image carries the
runtime packages the Dockerfile installs (Flask, Requests, Waitress) at the
expected major versions. tar1090 is unreachable here, so the API must report
degraded and serve no aircraft.
"""

import importlib.metadata
import json
import sys
import urllib.request

BASE = 'http://127.0.0.1:5000'

# The Dockerfile installs these from Alpine (py3-*), so the exact patch level
# follows the base image. Check the major floor the app needs, and print the
# exact versions into the CI log for the record.
MIN_VERSIONS = {
    'flask': (3,),
    'requests': (2,),
    'waitress': (3,),
}


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=5) as response:
        return response.status, json.loads(response.read().decode())


def version_tuple(text):
    """Numeric leading components of a version string, e.g. 3.1.2rc1 -> (3, 1, 2)."""
    parts = []
    for part in str(text).split('.'):
        digits = ''
        for char in part:
            if not char.isdigit():
                break
            digits += char
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def package_version(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        sys.exit(f'::error::the image does not install {name} (py3-{name} package missing)')


def check_runtime_versions():
    """Print and assert the Flask/Requests/Waitress versions inside the image."""
    for name, minimum in MIN_VERSIONS.items():
        version = package_version(name)
        assert version_tuple(version) >= minimum, \
            f'{name} {version} is older than the required {minimum}'
        print(f'{name} {version}')


def main():
    check_runtime_versions()

    status, health = get('/api/health')
    assert status == 200, status
    assert health['status'] == 'degraded', health
    assert health['tar1090_reachable'] is False, health
    assert health['aircraft_count'] == 0, health

    status, aircraft = get('/api/aircraft')
    assert status == 200, status
    assert aircraft['stale'] is True and aircraft['aircraft'] == [], aircraft

    status, config = get('/api/config')
    assert status == 200, status
    assert 'tar1090_host' not in config and 'tar1090_port' not in config, config
    assert config['map_provider'], config

    with urllib.request.urlopen(BASE + '/', timeout=5) as response:
        index = response.read().decode()
        assert response.status == 200 and 'Aircraft Tracker' in index, index[:200]

    status, trails = get('/api/trails')
    assert status == 200 and trails['stale'] is True, trails

    with urllib.request.urlopen(BASE + '/ping', timeout=5) as response:
        assert response.read().decode() == 'pong'

    print('container smoke test OK (degraded until tar1090 answers)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
