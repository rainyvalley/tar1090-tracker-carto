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


def resolve(ref, source=HTML_SOURCE):
    """Absolute in-tree path for a relative URL, or None when it is skipped."""
    ref = ref.strip().split('#', 1)[0].split('?', 1)[0]
    if not ref:
        return None
    if ref.startswith('//'):
        return None
    if urlsplit(ref).scheme:
        return None
    return os.path.join(source, *ref.split('/'))


def find_missing(html, source=HTML_SOURCE):
    """Return [(ref, path)] for in-tree references that do not exist."""
    missing = []
    seen = set()
    for ref in collect_refs(html):
        path = resolve(ref, source)
        if path is None or path in seen:
            continue
        seen.add(path)
        if not os.path.isfile(path):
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
