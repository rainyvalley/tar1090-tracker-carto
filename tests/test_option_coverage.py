"""One option set, four places it must appear in lockstep.

config.yaml declares the options; run.sh translates them from options.json
into environment variables; app.py is the only reader (get_config_value);
simple-start.sh supplies the same defaults for standalone use. A key added to
one place and forgotten in another silently falls back to a default, so these
tests fail on any missing key rather than trusting review.
"""

import os
import re

import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
CONFIG = os.path.join(REPO_ROOT, 'tar1090', 'config.yaml')
RUN_SH = os.path.join(REPO_ROOT, 'tar1090', 'rootfs', 'usr', 'bin', 'run.sh')
APP = os.path.join(REPO_ROOT, 'tar1090', 'rootfs', 'app', 'app.py')
SIMPLE_START = os.path.join(REPO_ROOT, 'simple-start.sh')
SCRIPT_JS = os.path.join(REPO_ROOT, 'tar1090', 'rootfs', 'var', 'www', 'tar1090', 'script.js')

# Environment variables app.py reads that are not add-on options: standalone
# server settings, the ingress marker, and the CSP header.
NON_OPTION_ENV = {'BIND_HOST', 'WEB_PORT', 'WEB_TLS_CERT', 'WEB_TLS_KEY',
                  'FRAME_ANCESTORS'}


def read(path):
    with open(path, 'r', encoding='utf-8') as f:
        return f.read()


def top_level_mapping(text, name):
    """Parse a simple two-level ``name:`` mapping of scalars from YAML text."""
    mapping = {}
    in_section = False
    for line in text.splitlines():
        if line.startswith(' '):
            if not in_section:
                continue
            stripped = line.strip()
            if not stripped or stripped.startswith('#'):
                continue
            key, sep, value = stripped.partition(':')
            if sep and not line.startswith('    '):
                mapping[key.strip()] = value.split('  #', 1)[0].strip().strip('"\'')
            continue
        in_section = line.rstrip() == f'{name}:'
    return mapping


def config_options(text=None):
    return top_level_mapping(read(CONFIG) if text is None else text, 'options')


def config_schema(text=None):
    return top_level_mapping(read(CONFIG) if text is None else text, 'schema')


def run_sh_keys(text=None):
    """Option keys in run.sh's single jq pass, in file order."""
    body = read(RUN_SH) if text is None else text
    match = re.search(r"jq -r '\[(.*?)\] \| map", body, re.S)
    assert match, 'run.sh no longer has the one-pass jq reader'
    return re.findall(r'\.([a-z0-9_]+)', match.group(1))


def run_sh_exports(text=None):
    body = read(RUN_SH) if text is None else text
    return re.findall(r'^export ([A-Z0-9_]+)(?:=|$)', body, re.M)


def app_option_keys(text=None):
    body = read(APP) if text is None else text
    return re.findall(r"get_config_value\('([A-Z0-9_]+)'", body)


def env_name(option):
    return option.upper()


def test_options_are_declared_once_and_match_the_schema():
    options = config_options()
    schema = config_schema()
    assert options, 'config.yaml has no options block'
    assert set(options) == set(schema), (
        f'options without schema: {sorted(set(options) - set(schema))}; '
        f'schema without option: {sorted(set(schema) - set(options))}')


def test_run_sh_reads_every_option_in_one_pass():
    options = config_options()
    keys = run_sh_keys()
    assert len(keys) == len(set(keys)), 'run.sh jq reads a key twice'
    missing = [key for key in options if key not in keys]
    extra = [key for key in keys if key not in options]
    assert not missing, f'run.sh jq does not read: {missing}'
    assert not extra, f'run.sh jq reads unknown option(s): {extra}'


def test_run_sh_exports_every_option():
    expected = {env_name(option) for option in config_options()}
    exported = set(run_sh_exports())
    missing = sorted(expected - exported)
    assert not missing, f'run.sh does not export: {missing}'
    assert exported - expected == {'TRACKER_ADDON'}, (
        f'run.sh exports unexpected variables: {sorted(exported - expected)}')


def test_app_reads_every_exported_option():
    expected = {env_name(option) for option in config_options()}
    read_by_app = set(app_option_keys())
    missing = sorted(expected - read_by_app)
    assert not missing, f'app.py never reads: {missing}'
    assert read_by_app - expected == NON_OPTION_ENV, (
        f'app.py reads unexpected environment variables: '
        f'{sorted(read_by_app - expected - NON_OPTION_ENV)}')


@pytest.mark.parametrize('option', ['map_center_lat', 'map_center_lon', 'map_zoom'])
def test_map_defaults_agree_across_entry_points(option):
    """The standalone script, app fallback, JS fallback and README agree."""
    key = env_name(option)
    config_default = float(config_options()[option])
    app_default = float(re.search(
        rf"get_config_value\('{key}', ([-\d.]+), (?:float|int)\)", read(APP)).group(1))
    standalone = float(re.search(
        rf'{key}=\$\{{{key}:-"([^"]+)"\}}', read(SIMPLE_START)).group(1))
    js_name = option
    js_default = float(re.search(
        rf'{js_name}:\s*([-\d.]+)', read(SCRIPT_JS)).group(1))
    assert config_default == app_default == standalone == js_default, (
        f'{option}: config={config_default}, app={app_default}, '
        f'simple-start={standalone}, script.js={js_default}')
