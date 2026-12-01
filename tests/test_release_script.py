"""Tests for scripts/release.sh against a throwaway repo with a bare remote."""

import os
import shutil
import subprocess

SCRIPT = os.path.abspath(os.path.join(
    os.path.dirname(__file__), '..', 'scripts', 'release.sh'))
CHECK_VERSION = os.path.abspath(os.path.join(
    os.path.dirname(__file__), '..', '.github', 'scripts', 'check_version.py'))

CHANGELOG = '# Changelog\n\n## [Unreleased]\n\n### Fixed\n- thing\n\n## [1.0.0] - 2026-01-01\n'


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True)


def make_repo(tmp_path, config_version='1.0.0', changelog=CHANGELOG):
    """Build a throwaway main branch with a bare origin, ready for release.sh."""
    remote = tmp_path / 'remote.git'
    work = tmp_path / 'work'
    git(tmp_path, 'init', '--bare', '-b', 'main', str(remote))
    (work / 'tar1090').mkdir(parents=True)
    (work / 'scripts').mkdir()
    (work / '.github' / 'scripts').mkdir(parents=True)
    shutil.copy(SCRIPT, work / 'scripts' / 'release.sh')
    shutil.copy(CHECK_VERSION, work / '.github' / 'scripts' / 'check_version.py')
    (work / 'tar1090' / 'config.yaml').write_text(f'version: "{config_version}"\n')
    for name in ('CHANGELOG.md', 'tar1090/CHANGELOG.md'):
        (work / name).write_text(changelog)
    git(work, 'init', '-b', 'main')
    git(work, 'config', 'user.email', 't@example.com')
    git(work, 'config', 'user.name', 'T')
    git(work, 'add', '.')
    git(work, 'commit', '-m', 'init')
    git(work, 'remote', 'add', 'origin', str(remote))
    return work


def run_release(work, version, summary=None):
    command = ['bash', 'scripts/release.sh', version]
    if summary is not None:
        command.append(summary)
    return subprocess.run(command, cwd=work, capture_output=True, text=True)


def test_summary_backslashes_are_kept_literally(tmp_path):
    work = make_repo(tmp_path)

    summary = r'Fix C:\new\table and a\tb'
    result = run_release(work, '1.0.1', summary)
    assert result.returncode == 0, result.stderr

    for name in ('CHANGELOG.md', 'tar1090/CHANGELOG.md'):
        text = (work / name).read_text()
        assert '\n' + summary + '\n' in text
        assert '## [Unreleased]' in text and '- thing' in text
    assert 'version: "1.0.1"' in (work / 'tar1090/config.yaml').read_text()
    assert 'v1.0.1' in git(work, 'tag', '--list').stdout


def test_rejects_version_older_than_config(tmp_path):
    work = make_repo(tmp_path, config_version='1.3.7')

    result = run_release(work, '1.3.2')
    assert result.returncode != 0
    assert "must be newer than config.yaml's 1.3.7" in result.stdout
    assert 'version: "1.3.7"' in (work / 'tar1090/config.yaml').read_text()
    assert 'v1.3.2' not in git(work, 'tag', '--list').stdout


def test_rejects_version_equal_to_config(tmp_path):
    work = make_repo(tmp_path, config_version='1.0.0')

    result = run_release(work, '1.0.0')
    assert result.returncode != 0
    assert 'must be newer than config.yaml' in result.stdout


def test_rejects_malformed_config_version(tmp_path):
    # The shared comparison helper parses x.y.z, so a malformed manifest
    # version must fail with a message rather than an arithmetic error.
    work = make_repo(tmp_path, config_version='1.0')

    result = run_release(work, '1.0.1')
    assert result.returncode != 0
    assert 'version 1.0 is not x.y.z' in result.stdout


def test_rejects_version_older_than_newest_tag(tmp_path):
    work = make_repo(tmp_path, config_version='1.0.0')
    git(work, 'tag', 'v1.2.0')

    result = run_release(work, '1.1.0')
    assert result.returncode != 0
    assert 'must be newer than the newest tag v1.2.0' in result.stdout


def test_rejects_version_with_existing_changelog_section(tmp_path):
    changelog = CHANGELOG + '\n## [1.0.1] - 2026-01-02\n\n### Fixed\n- already there\n'
    work = make_repo(tmp_path, config_version='1.0.0', changelog=changelog)

    result = run_release(work, '1.0.1')
    assert result.returncode != 0
    assert "already has a '## [1.0.1]' section" in result.stdout
    assert 'version: "1.0.0"' in (work / 'tar1090/config.yaml').read_text()


def test_compares_tags_numerically(tmp_path):
    """1.10.0 is newer than 1.9.0, not older as a string comparison says."""
    work = make_repo(tmp_path, config_version='1.9.0')
    git(work, 'tag', 'v1.9.0')

    result = run_release(work, '1.10.0')
    assert result.returncode == 0, result.stderr
    assert 'version: "1.10.0"' in (work / 'tar1090/config.yaml').read_text()
