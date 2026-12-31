"""Tests for scripts/release.sh against a throwaway repo with a bare remote."""

import os
import re
import shutil
import subprocess

SCRIPT = os.path.abspath(os.path.join(
    os.path.dirname(__file__), '..', 'scripts', 'release.sh'))
CHECK_VERSION = os.path.abspath(os.path.join(
    os.path.dirname(__file__), '..', '.github', 'scripts', 'check_version.py'))
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
CHANGELOGS = [os.path.join(REPO_ROOT, name)
              for name in ('CHANGELOG.md', 'tar1090/CHANGELOG.md')]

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


def test_release_pushes_main_and_tag_to_the_bare_remote(tmp_path):
    """The release must reach the remote, not only the local checkout.

    Without this, deleting the pushes in release.sh leaves every other test
    green while HA never sees the release.
    """
    work = make_repo(tmp_path)
    result = run_release(work, '1.0.1', 'Fix things')
    assert result.returncode == 0, result.stderr

    remote = git(work, 'remote', 'get-url', 'origin').stdout.strip()
    local_tag = git(work, 'rev-parse', 'v1.0.1').stdout.strip()
    remote_tag = git(remote, 'rev-parse', 'v1.0.1').stdout.strip()
    assert remote_tag == local_tag

    local_main = git(work, 'rev-parse', 'main').stdout.strip()
    remote_main = git(remote, 'rev-parse', 'refs/heads/main').stdout.strip()
    assert remote_main == local_main
    remote_config = git(remote, 'show', 'refs/heads/main:tar1090/config.yaml').stdout
    assert 'version: "1.0.1"' in remote_config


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


def test_release_replaces_tracked_files_atomically(tmp_path):
    """Every renamed file gets a new inode.

    A truncate-then-cat (or cp) write keeps the original inode, so a crash or
    full disk mid-write leaves a tracked file empty or half-written. The fix
    writes beside the target and renames over it, which only ever swaps in a
    complete file.
    """
    work = make_repo(tmp_path)
    targets = ['tar1090/config.yaml', 'CHANGELOG.md', 'tar1090/CHANGELOG.md']
    before = {name: os.stat(work / name).st_ino for name in targets}

    result = run_release(work, '1.0.1', 'Fix things')
    assert result.returncode == 0, result.stderr

    for name in targets:
        assert os.stat(work / name).st_ino != before[name], name
    assert 'version: "1.0.1"' in (work / 'tar1090/config.yaml').read_text()


def test_release_leaves_no_temporary_files_behind(tmp_path):
    """Temp files live beside their target and are renamed or cleaned up."""
    work = make_repo(tmp_path)

    result = run_release(work, '1.0.1', 'Fix things')
    assert result.returncode == 0, result.stderr

    leftovers = [
        p for p in work.rglob('.*')
        if p.is_file() and p.name not in ('.gitignore',)
        and '.git' not in p.parts
    ]
    assert leftovers == []
    # The rename left nothing for git to report as untracked.
    assert git(work, 'status', '--porcelain', '--untracked-files=all').stdout == ''


def test_refuses_an_empty_unreleased_section_without_a_summary(tmp_path):
    """An empty Unreleased plus no summary would tag a release with no notes.

    release.yml fails the Release job when the extracted section is
    whitespace-only, so the tag would exist with no Release page. The script
    must refuse before committing or tagging.
    """
    empty = '# Changelog\n\n## [Unreleased]\n\n## [1.0.0] - 2026-01-01\n'
    work = make_repo(tmp_path, changelog=empty)

    result = run_release(work, '1.0.1')
    assert result.returncode != 0
    assert 'has no entries under' in result.stdout
    assert 'version: "1.0.0"' in (work / 'tar1090/config.yaml').read_text()
    assert 'v1.0.1' not in git(work, 'tag', '--list').stdout


def test_an_empty_unreleased_section_is_allowed_with_a_summary(tmp_path):
    empty = '# Changelog\n\n## [Unreleased]\n\n## [1.0.0] - 2026-01-01\n'
    work = make_repo(tmp_path, changelog=empty)

    result = run_release(work, '1.0.1', 'Standalone summary')
    assert result.returncode == 0, result.stderr
    text = (work / 'CHANGELOG.md').read_text()
    assert '## [1.0.1]' in text
    assert 'Standalone summary' in text


def _version_key(value):
    if not re.fullmatch(r'\d+(?:\.\d+)*', value):
        return None
    return tuple(int(part) for part in value.split('.'))


def _check_link_definitions(path):
    with open(path, 'r', encoding='utf-8') as f:
        text = f.read()
    links = {m.group(1): m.group(2)
             for m in re.finditer(r'^\[([^\]]+)\]:\s*(\S+)', text, re.M)}
    headings = [m.group(1)
                for m in re.finditer(r'^## \[([^\]]+)\]', text, re.M)]
    versioned = [h for h in headings if _version_key(h)]
    defined = [v for v in links if _version_key(v)]
    assert defined, f'{path}: no version link definitions'
    oldest = min(defined, key=_version_key)
    missing = [h for h in versioned
               if _version_key(h) >= _version_key(oldest)
               and h not in links]
    assert missing == [], f'{path}: headings without a link definition: {missing}'
    newest = max(versioned, key=_version_key)
    assert links['Unreleased'].endswith(f'/compare/v{newest}...HEAD'), (
        f'{path}: [Unreleased] should compare from v{newest}')


def test_changelog_recent_sections_have_link_definitions():
    """Recent release headings must link, and Unreleased must start at the newest.

    [1.3.7] and [1.3.8] were added without their reference definitions, so they
    rendered as plain text while [Unreleased] still compared from v1.3.6.
    """
    for path in CHANGELOGS:
        _check_link_definitions(path)


def test_release_push_is_atomic_and_cleans_up_local_tag_on_failure(tmp_path):
    """A rejected tag push must not leave main advanced on the remote nor a
    stale local tag blocking a retry."""
    work = make_repo(tmp_path)
    remote = tmp_path / 'remote.git'
    hook = remote / 'hooks' / 'pre-receive'
    hook.write_text('#!/bin/sh\nwhile read old new ref; do\n'
                    '  case "$ref" in refs/tags/*) echo "tag push rejected" >&2; exit 1;; esac\n'
                    'done\nexit 0\n')
    hook.chmod(0o755)
    def remote_main_exists():
        return subprocess.run(['git', 'rev-parse', '--verify', '-q', 'refs/heads/main'],
                              cwd=remote, capture_output=True).returncode == 0

    assert not remote_main_exists()
    result = run_release(work, '1.0.1', 'Fix things')
    assert result.returncode != 0
    assert not remote_main_exists(), 'main advanced despite the rejected tag'
    assert 'v1.0.1' not in git(work, 'tag', '--list').stdout
    assert 'removed local tag' in result.stderr
