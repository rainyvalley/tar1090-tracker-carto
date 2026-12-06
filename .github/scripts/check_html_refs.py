#!/usr/bin/env python3
"""CI check: every src= or href= in index.html resolves to a file in the tree.

Relative URLs are resolved against tar1090/rootfs/var/www/tar1090/, the same
way Flask's static serving does. Off-site URLs and non-fetchable schemes
(https:, data:, mailto:, javascript:, ...) are skipped.

The HTML is parsed with html.parser rather than a regex, so quoting styles,
character entities, upper-case attribute names and attribute order cannot
hide a reference from this check. Exits 1 with a ::error:: annotation for
each unresolved reference.
"""

import os
import sys
from html.parser import HTMLParser
from urllib.parse import urlsplit

HTML_SOURCE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'tar1090', 'rootfs', 'var', 'www', 'tar1090')


class ReferenceParser(HTMLParser):
    """Collect the raw src/href attribute values in document order."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name in ('src', 'href') and value is not None:
                self.refs.append(value)

    # <img src=...> and friends are start tags; <template> content is parsed
    # as data, so no handle_startendtag override is needed beyond this alias.
    handle_startendtag = handle_starttag


def collect_refs(html):
    """Every src/href value in html, entities decoded and names lower-cased."""
    parser = ReferenceParser()
    parser.feed(html)
    parser.close()
    return parser.refs


def _candidate(ref, source=HTML_SOURCE):
    """Normalised path for a relative URL, or None when the ref is skipped.

    No containment check here: callers decide whether a path outside the
    static root is ignored (resolve) or an error (find_missing).
    """
    ref = ref.strip().split('#', 1)[0].split('?', 1)[0]
    if not ref:
        return None
    if ref.startswith('//'):
        return None
    if urlsplit(ref).scheme:
        return None
    # An absolute path is relative to the static root, not the filesystem root.
    if ref.startswith('/'):
        ref = ref.lstrip('/')
    return os.path.normpath(os.path.join(source, *ref.split('/')))


def _within(path, source=HTML_SOURCE):
    """True when path is the static root itself or a descendant of it."""
    root = os.path.abspath(source)
    candidate = os.path.abspath(path)
    return candidate == root or candidate.startswith(root + os.sep)


def resolve(ref, source=HTML_SOURCE):
    """Absolute in-tree path for a relative URL, or None when it is skipped.

    A ref that climbs out of the static root (e.g. ../../etc/passwd) is skipped
    here and reported as missing by find_missing, never served from outside.
    """
    path = _candidate(ref, source)
    if path is None or not _within(path, source):
        return None
    return path


def find_missing(html, source=HTML_SOURCE):
    """Return [(ref, path)] for refs that are absent or escape the root."""
    missing = []
    seen = set()
    for ref in collect_refs(html):
        path = _candidate(ref, source)
        if path is None or path in seen:
            continue
        seen.add(path)
        if not _within(path, source) or not os.path.isfile(path):
            missing.append((ref, path))
    return missing


def main():
    html_path = os.path.join(HTML_SOURCE, 'index.html')
    with open(html_path, 'r', encoding='utf-8') as f:
        html = f.read()

    missing = find_missing(html)
    if missing:
        for ref, path in missing:
            print(f"::error::index.html references {ref!r} -> {path}, which is not in the tree")
        return 1
    checked = {resolve(ref) for ref in collect_refs(html)} - {None}
    print(f"OK: {len(checked)} referenced file(s) resolve in-tree")
    return 0


if __name__ == '__main__':
    sys.exit(main())
