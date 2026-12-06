"""Tests for the build.yaml base-image pinning and its CI resolver.

Covers: base images pinned as tag@sha256 (SEC), build_from.py parsing used by
ci.yml (so the workflow never hard-codes a base), and OCI labels living only
in the Dockerfile.
"""

import importlib.util
import os
import re
import subprocess

import pytest

SCRIPT = os.path.abspath(os.path.join(
    os.path.dirname(__file__), '..', '.github', 'scripts', 'build_from.py'))

spec = importlib.util.spec_from_file_location('build_from', SCRIPT)
build_from = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_from)

REPO_ROOT = build_from.REPO_ROOT
CONFIG_YAML = os.path.join(REPO_ROOT, 'tar1090', 'config.yaml')
BUILD_YAML = os.path.join(REPO_ROOT, 'tar1090', 'build.yaml')
DOCKERFILE = os.path.join(REPO_ROOT, 'tar1090', 'Dockerfile')
CI_WORKFLOW = os.path.join(REPO_ROOT, '.github', 'workflows', 'ci.yml')

ARCHES = ('aarch64', 'amd64', 'armhf', 'armv7', 'i386')
PIN_RE = re.compile(
    r'^ghcr\.io/home-assistant/(aarch64|amd64|armhf|armv7|i386)-base:'
    r'\d+\.\d+(?:\.\d+)?@sha256:[0-9a-f]{64}$')


def read(path):
    with open(path, 'r', encoding='utf-8') as f:
        return f.read()


def test_parse_handles_quotes_comments_and_other_sections():
    text = (
        '---\n'
        'build_from:\n'
        '  amd64: "ghcr.io/x/amd64-base:3.24@sha256:' + 'a' * 64 + '"\n'
        '  armhf: ghcr.io/x/armhf-base:3.22  # inline comment\n'
        'args: {}\n'
        'labels:\n'
        '  some.key: value\n'
    )
    assert build_from.parse_build_from(text) == {
        'amd64': 'ghcr.io/x/amd64-base:3.24@sha256:' + 'a' * 64,
        'armhf': 'ghcr.io/x/armhf-base:3.22',
    }


def test_parse_returns_empty_mapping_without_build_from():
    assert build_from.parse_build_from('args: {}\n') == {}


@pytest.mark.parametrize('arch', ARCHES)
def test_every_arch_is_pinned_by_digest(arch):
    image = build_from.build_from(arch)
    assert PIN_RE.match(image), image
    assert f'/{arch}-base:' in image


def test_all_five_arches_present():
    mapping = build_from.parse_build_from(read(BUILD_YAML))
    assert sorted(mapping) == sorted(ARCHES)


def test_cli_defaults_to_amd64():
    result = subprocess.run(['python3', SCRIPT], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == build_from.build_from('amd64')


def test_cli_rejects_unknown_arch():
    result = subprocess.run(['python3', SCRIPT, 'mips'], capture_output=True, text=True)
    assert result.returncode != 0
    assert '::error::no build_from entry for' in result.stderr


def test_empty_value_is_an_error(tmp_path):
    path = tmp_path / 'build.yaml'
    path.write_text('build_from:\n  amd64: ""\n', encoding='utf-8')
    with pytest.raises(SystemExit):
        build_from.build_from('amd64', str(path))


def test_oci_labels_only_in_the_dockerfile():
    """build.yaml duplicates of the Dockerfile's LABELs are gone (one source)."""
    build_yaml = read(BUILD_YAML)
    dockerfile = read(DOCKERFILE)
    assert 'labels:' not in build_yaml
    assert 'org.opencontainers.image.title' not in build_yaml
    assert 'org.opencontainers.image.title' in dockerfile
    assert 'org.opencontainers.image.source' in dockerfile


def test_ci_derives_build_from_instead_of_hard_coding_it():
    workflow = read(CI_WORKFLOW)
    assert 'ghcr.io/home-assistant/' not in workflow
    assert '.github/scripts/build_from.py amd64' in workflow
    assert 'steps.base_image.outputs.BUILD_FROM' in workflow


def test_ci_checks_vendor_files_against_sha256sums():
    """sha256sum -c alone ignores a vendor file missing from SHA256SUMS."""
    workflow = read(CI_WORKFLOW)
    assert 'sha256sum -c SHA256SUMS' in workflow
    assert 'find . -type f ! -name SHA256SUMS ! -name README.md' in workflow
    assert 'diff -u "$listed" "$present"' in workflow


def config_arches():
    """Read config.yaml's top-level `arch:` list without a YAML parser."""
    arches = []
    in_arch = False
    for raw in read(CONFIG_YAML).splitlines():
        line = raw.split('#', 1)[0].rstrip()
        if not line.strip():
            continue
        if not line[0].isspace():
            in_arch = line.strip() == 'arch:'
            continue
        if in_arch:
            item = line.strip()
            if item.startswith('- '):
                arches.append(item[2:].strip())
            else:
                in_arch = False
    return arches


def test_every_config_arch_has_a_pinned_build_from_entry():
    """CI builds only amd64, so the declared five-arch matrix needs its own check.

    config.yaml is what the Supervisor uses to pick an arch; a listed arch
    without a build.yaml entry fails the image build on that platform.
    """
    arches = config_arches()
    assert sorted(arches) == sorted(ARCHES)
    for arch in arches:
        image = build_from.build_from(arch)
        assert PIN_RE.match(image), (arch, image)
