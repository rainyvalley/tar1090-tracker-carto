#!/usr/bin/env python3
"""Print the Home Assistant base image for one architecture from build.yaml.

ci.yml builds one arch (amd64) as a smoke build. Deriving BUILD_FROM here
instead of hard-coding it in the workflow keeps build.yaml the single source
for the base image, including its pinned tag@sha256 digest.

Uses a deliberately small line parser rather than PyYAML so the workflow's
docker job does not need pip packages installed.

Usage: build_from.py [arch]     (default: amd64)
"""

import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUILD_YAML = os.path.join(REPO_ROOT, 'tar1090', 'build.yaml')


def parse_build_from(text):
    """Return the build_from mapping from build.yaml's text."""
    mapping = {}
    in_section = False
    entry_indent = None
    for raw in text.splitlines():
        line = raw.split('#', 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        stripped = line.strip()
        if indent == 0:
            in_section = stripped == 'build_from:'
            entry_indent = None
            continue
        if not in_section:
            continue
        if entry_indent is None:
            entry_indent = indent
        if indent != entry_indent:
            continue
        key, sep, value = stripped.partition(':')
        if not sep:
            continue
        mapping[key.strip()] = value.strip().strip('"\'')
    return mapping


def build_from(arch, path=BUILD_YAML):
    with open(path, 'r', encoding='utf-8') as f:
        mapping = parse_build_from(f.read())
    if arch not in mapping:
        sys.exit(f'::error::no build_from entry for {arch!r} in {path} '
                 f'(known: {", ".join(sorted(mapping)) or "none"})')
    image = mapping[arch]
    if not image:
        sys.exit(f'::error::build_from entry for {arch!r} in {path} is empty')
    return image


def main():
    if len(sys.argv) > 2:
        sys.exit(f'usage: {sys.argv[0]} [arch]')
    arch = sys.argv[1] if len(sys.argv) == 2 else 'amd64'
    print(build_from(arch))
    return 0


if __name__ == '__main__':
    sys.exit(main())
