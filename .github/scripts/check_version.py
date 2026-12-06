#!/usr/bin/env python3
"""Deliverability check for tar1090/config.yaml (AGENTS.md "already-shipped trap").

The Home Assistant Supervisor compares the version *string* in config.yaml;
commits below the last bump are invisible to it. This check verifies, per
situation:

- tag push:      the config version equals the pushed tag, and both CHANGELOG.md
                 files have a `## [<version>]` section for it.
- push to main:  the add-on sources under tar1090/rootfs must not have changed
                 since the last config.yaml bump (the deliverability rule), and
                 a bump in the checked-out commit must carry a version newer
                 than every existing v* tag.
- pull request:  same as push, evaluated on the merge commit.

Runs in ci.yml (push + pull_request) and in release.yml before the release.
Exits 1 with `::error::` annotations; never touches the working tree.
"""

import os
import re
import subprocess
import sys

CONFIG = 'tar1090/config.yaml'
ROOTFS = 'tar1090/rootfs'
CHANGELOGS = ('CHANGELOG.md', 'tar1090/CHANGELOG.md')
SEMVER_RE = re.compile(r'^(\d+)\.(\d+)\.(\d+)$')


def parse_semver(text):
    """Return (major, minor, patch) for an x.y.z string, else None.

    Also the CLI for scripts/release.sh (`--is-semver`, `--semver-gt`,
    `--newest-tag`), so both callers compare versions the same way.
    """
    match = SEMVER_RE.match(str(text))
    return tuple(map(int, match.groups())) if match else None


def semver_gt(newer, older):
    """True when version newer is strictly greater than version older."""
    a, b = parse_semver(newer), parse_semver(older)
    return a is not None and b is not None and a > b


def git(*args):
    result = subprocess.run(['git', *args], capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"::error::git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def config_version():
    with open(CONFIG, 'r', encoding='utf-8') as f:
        match = re.search(r'^version: "([^"]+)"', f.read(), re.MULTILINE)
    if not match:
        sys.exit(f"::error::{CONFIG} has no 'version: \"x.y.z\"' line")
    return match.group(1)


def tag_versions(exclude_head=True):
    """Return [(version_tuple, version_string)] for every v* SemVer tag."""
    # A tag that points at HEAD is the commit under test; it must not count as
    # the version to beat.
    at_head = set(git('tag', '--points-at', 'HEAD').split()) if exclude_head else set()
    found = []
    for tag in git('tag', '--list').splitlines():
        if tag in at_head or not tag.startswith('v'):
            continue
        parsed = parse_semver(tag[1:])
        if parsed is not None:
            found.append((parsed, tag[1:]))
    return found


def newest_tag(exclude_head=True):
    versions = tag_versions(exclude_head)
    return max(versions)[1] if versions else None


def head_touched_config():
    # Diff against the first parent: `git show` lists nothing for a merge
    # commit (combined diff), and a pull request is checked out as one.
    parents = git('rev-list', '--parents', '-n', '1', 'HEAD').split()[1:]
    if not parents:
        return CONFIG in git('show', '--name-only', '--pretty=format:', 'HEAD').splitlines()
    return CONFIG in git('diff', '--name-only', parents[0], 'HEAD').splitlines()


def config_version_at(rev):
    """Return the config.yaml version at rev, or None if it is not there."""
    result = subprocess.run(['git', 'show', f'{rev}:{CONFIG}'],
                            capture_output=True, text=True)
    if result.returncode != 0:
        return None
    match = re.search(r'^version: "([^"]+)"', result.stdout, re.MULTILINE)
    return match.group(1) if match else None


def first_parent(rev):
    parents = git('rev-list', '--parents', '-n', '1', rev).split()[1:]
    return parents[0] if parents else None


def version_changed_in_head():
    """True when HEAD changes the version value itself, not just config.yaml.

    A commit that edits another config.yaml key (the map schema, say) is not a
    version bump: any rootfs change it also carries would still ship under the
    old version number, which HA never offers.
    """
    parent = first_parent('HEAD')
    before = config_version_at(parent) if parent else None
    return config_version() != before


def last_version_bump_commit():
    """Hash of the newest commit that changed the version value, or None."""
    for commit in git('log', '--format=%H', '--', CONFIG).splitlines():
        parent = first_parent(commit)
        before = config_version_at(parent) if parent else None
        after = config_version_at(commit)
        if after is not None and after != before:
            return commit
    return None


def fail(*messages):
    for message in messages:
        print(f'::error::{message}')
    sys.exit(1)


def tag_mode(ref_name):
    version = config_version()
    tag_version = ref_name[1:]  # 'v1.3.1' -> '1.3.1'
    if version != tag_version:
        fail(f'{CONFIG} says version {version} but the pushed tag is v{tag_version}. '
             f'Tag push rejected: re-tag only after ./scripts/release.sh bumped the version.')

    for changelog in CHANGELOGS:
        if f'## [{version}]' not in git('show', f'HEAD:{changelog}'):
            fail(f'{changelog} has no "## [{version}]" section; releases carry their notes')
    print(f'version {version} matches tag v{tag_version} with changelog sections')
    return 0


def push_mode():
    version = config_version()
    if parse_semver(version) is None:
        fail(f'{CONFIG} version {version!r} is not x.y.z')

    # Only a commit that changes the version value is a bump. Touching
    # config.yaml for any other key must not mask rootfs changes that would
    # still ship under the old version number.
    bumped_in_head = version_changed_in_head()
    bump_commit = last_version_bump_commit()

    # Deliverability: sources changed after the last bump are unreachable.
    # Compare trees, not commit timestamps: a branch forked before a release
    # and merged after it carries an older-dated rootfs change that a date
    # comparison would wrongly call deliverable.
    if bump_commit:
        rootfs_changed = bool(git('diff', '--name-only', bump_commit, 'HEAD',
                                  '--', ROOTFS))
    else:
        rootfs_changed = bool(git('ls-tree', '--name-only', 'HEAD', '--', ROOTFS))
    if rootfs_changed and not bumped_in_head:
        fail(f'{CONFIG} still says {version}, but code under {ROOTFS} changed after '
             f'the last version bump; HA would keep serving {version}. Bump the '
             f'version (./scripts/release.sh) before pushing.')

    newest = newest_tag()
    if bumped_in_head and newest is not None:
        if not semver_gt(version, newest):
            fail(f'{CONFIG} is changed in this commit but {version} is not newer than '
                 f'the newest tag {newest}; a bump must raise the version so HA '
                 f'sees an update.')

    for changelog in CHANGELOGS:
        if f'## [{version}]' not in git('show', f'HEAD:{changelog}'):
            fail(f'{changelog} has no "## [{version}]" section for the shipped version')
    if newest and not semver_gt(version, newest) and not bumped_in_head:
        print(f'note: {CONFIG} ({version}) equals/ships below newest tag {newest}; '
              f'{ROOTFS} is unchanged since the bump, so this is deliverable')
    print(f'config version {version} is deliverable (rootfs unchanged since '
          f'the config bump, changelog sections present)')
    return 0


def main():
    args = sys.argv[1:]
    if args and args[0] == '--tag':
        # Explicit tag mode for release.yml: the default GITHUB_* variables
        # cannot be overridden for a workflow_dispatch run, which would
        # otherwise fall through to push mode.
        if len(args) != 2 or not args[1].startswith('v') \
                or not parse_semver(args[1][1:]):
            print(f'::error::--tag expects a tag like v1.2.3, got: {args[1:]!r}')
            return 1
        return tag_mode(args[1])
    if args and args[0] == '--is-semver':
        return 0 if len(args) == 2 and parse_semver(args[1]) else 1
    if args and args[0] == '--semver-gt':
        if len(args) != 3 or not semver_gt(args[1], args[2]):
            return 1
        return 0
    if args and args[0] == '--newest-tag':
        if len(args) != 1:
            return 2
        print(newest_tag(exclude_head=False) or '')
        return 0

    event = os.environ.get('GITHUB_EVENT_NAME', '')
    ref_name = os.environ.get('GITHUB_REF_NAME', '')
    tag_version = ref_name[1:] if ref_name.startswith('v') else ref_name
    if event == 'push' and os.environ.get('GITHUB_REF_TYPE') == 'tag' \
            and parse_semver(tag_version):
        return tag_mode(ref_name)
    return push_mode()


if __name__ == '__main__':
    sys.exit(main())