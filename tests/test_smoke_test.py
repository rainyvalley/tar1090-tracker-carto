"""Tests for .github/scripts/smoke_test.py helpers (run in the image by CI)."""

import importlib.util
import os

import importlib.metadata

SCRIPT = os.path.abspath(os.path.join(
    os.path.dirname(__file__), '..', '.github', 'scripts', 'smoke_test.py'))

spec = importlib.util.spec_from_file_location('smoke_test', SCRIPT)
smoke_test = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke_test)

REQUIREMENTS = os.path.join(os.path.dirname(SCRIPT), '..', '..', 'requirements-dev.txt')


def test_version_tuple_parses_numeric_components():
    assert smoke_test.version_tuple('3.1.3') == (3, 1, 3)
    assert smoke_test.version_tuple('2.34.2') == (2, 34, 2)
    assert smoke_test.version_tuple('3.0.2rc1') == (3, 0, 2)
    assert smoke_test.version_tuple('9') == (9,)


def test_version_tuple_stops_at_the_first_non_numeric_component():
    assert smoke_test.version_tuple('1.2.beta.4') == (1, 2)


def test_package_version_reports_installed_packages():
    for name in smoke_test.MIN_VERSIONS:
        assert smoke_test.version_tuple(smoke_test.package_version(name))


def test_min_versions_are_satisfied_by_the_pinned_dev_requirements():
    """The CI image floor and the reproducible test pins must not drift apart."""
    pins = {}
    with open(REQUIREMENTS, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.split('#', 1)[0].strip()
            if '==' in line:
                name, version = line.split('==', 1)
                pins[name.strip().lower()] = version.strip()
    for name, minimum in smoke_test.MIN_VERSIONS.items():
        assert name in pins, name
        assert smoke_test.version_tuple(pins[name]) >= minimum, (name, pins[name])


def test_check_runtime_versions_prints_what_it_asserts(capsys):
    smoke_test.check_runtime_versions()
    out = capsys.readouterr().out
    for name, minimum in smoke_test.MIN_VERSIONS.items():
        assert name in out
        version = importlib.metadata.version(name)
        assert version in out
        assert smoke_test.version_tuple(version) >= minimum
