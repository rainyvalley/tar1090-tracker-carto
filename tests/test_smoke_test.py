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
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
WORKFLOW = os.path.join(REPO_ROOT, '.github', 'workflows', 'ci.yml')
DEPENDABOT = os.path.join(REPO_ROOT, '.github', 'dependabot.yml')


def _requirement_blocks(path):
    """Split a pip-tools hashed requirements file into logical requirements.

    A requirement starts on an unindented line; its --hash lines and the
    "# via ..." note are indented continuations. Blank lines and comments
    outside a block (the file header) are ignored.
    """
    blocks = []
    current = []
    with open(path, 'r', encoding='utf-8') as f:
        for raw in f:
            line = raw.rstrip('\n')
            stripped = line.strip()
            if not stripped:
                if current:
                    blocks.append(current)
                    current = []
                continue
            if stripped.startswith('#'):
                continue
            entry = stripped.rstrip('\\').strip()
            if not line[0].isspace():
                if current:
                    blocks.append(current)
                current = [entry]
            else:
                current.append(entry)
    if current:
        blocks.append(current)
    return blocks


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


def test_every_requirement_is_pinned_and_hashed():
    """CI installs with --require-hashes, so every line must be exact + hashed.

    Before this lock CI installed requirements-dev.txt with only the four
    direct dependencies pinned; every transitive dependency came from the
    index at whatever version was current, and nothing checked its hash.
    """
    blocks = _requirement_blocks(REQUIREMENTS)
    assert blocks, 'no requirements parsed'
    for block in blocks:
        first = block[0]
        assert '==' in first and not first.startswith('-'), first
        assert any(part.startswith('--hash=sha256:') for part in block), \
            f'{first} has no sha256 hash'


def test_ci_installs_the_lock_with_require_hashes():
    with open(WORKFLOW, 'r', encoding='utf-8') as f:
        workflow = f.read()
    assert 'pip install --require-hashes -r requirements-dev.txt' in workflow


def _dependabot_entries(path):
    entries = []
    current = None
    with open(path, 'r', encoding='utf-8') as f:
        for raw in f:
            line = raw.split('#', 1)[0].rstrip()
            stripped = line.strip()
            if stripped.startswith('- package-ecosystem:'):
                if current is not None:
                    entries.append(current)
                current = {'ecosystem': stripped.split(':', 1)[1].strip()}
            elif current is not None and ':' in stripped:
                key, _, value = stripped.partition(':')
                current[key.strip()] = value.strip()
    if current is not None:
        entries.append(current)
    return entries


def test_dependabot_watches_the_pip_test_requirements():
    """requirements-dev.txt stays stale unless Dependabot watches pip."""
    entries = _dependabot_entries(DEPENDABOT)
    assert any(entry['ecosystem'] == 'pip'
               and entry.get('directory') == '"/"' for entry in entries), entries


def test_check_runtime_versions_prints_what_it_asserts(capsys):
    smoke_test.check_runtime_versions()
    out = capsys.readouterr().out
    for name, minimum in smoke_test.MIN_VERSIONS.items():
        assert name in out
        version = importlib.metadata.version(name)
        assert version in out
        assert smoke_test.version_tuple(version) >= minimum
