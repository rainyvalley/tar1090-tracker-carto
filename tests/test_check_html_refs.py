"""Tests for .github/scripts/check_html_refs.py."""

import importlib.util
import os

SCRIPT = os.path.abspath(os.path.join(
    os.path.dirname(__file__), '..', '.github', 'scripts', 'check_html_refs.py'))

spec = importlib.util.spec_from_file_location('check_html_refs', SCRIPT)
check_html_refs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_html_refs)


def test_collects_all_quoting_styles_and_attribute_orders():
    html = ('<img src="a.png"><script SRC=\'b.js\'></script>'
            '<link href=c.css rel=stylesheet><a href = "d.html">d</a>')
    assert check_html_refs.collect_refs(html) == ['a.png', 'b.js', 'c.css', 'd.html']


def test_decodes_character_entities():
    html = '<link href="st&#121;le.css"><a href="a&amp;b.html">x</a>'
    assert check_html_refs.collect_refs(html) == ['style.css', 'a&b.html']


def test_ignores_attributes_without_a_value():
    html = '<a href>x</a><img src>'
    assert check_html_refs.collect_refs(html) == []


def test_collects_both_src_and_href_from_one_tag():
    html = '<a href="one.html" src="two.png">x</a>'
    assert check_html_refs.collect_refs(html) == ['one.html', 'two.png']


def test_resolve_strips_fragment_and_query(tmp_path):
    expected = str(tmp_path / 'style.css')
    assert check_html_refs.resolve('style.css?v=2#top', str(tmp_path)) == expected


def test_resolve_skips_offsite_and_non_fetchable_schemes(tmp_path):
    for ref in ('https://example.com/x.js', 'http://example.com/x.js',
                '//cdn.example.com/x.js', 'data:image/png;base64,AAAA',
                'blob:http://example.com/uuid', 'mailto:a@example.com',
                'javascript:void(0)', 'tel:+100', '#section', '', '   '):
        assert check_html_refs.resolve(ref, str(tmp_path)) is None, ref


def test_resolve_treats_absolute_paths_as_static_root(tmp_path):
    assert check_html_refs.resolve('/vendor/leaflet.js', str(tmp_path)) == \
        str(tmp_path / 'vendor' / 'leaflet.js')


def test_resolve_rejects_references_that_escape_the_static_root(tmp_path):
    for ref in ('../secrets.txt', '../../etc/passwd', 'vendor/../../x.js'):
        assert check_html_refs.resolve(ref, str(tmp_path)) is None, ref


def test_find_missing_reports_an_escaping_reference(tmp_path):
    """A file that exists outside the root must not count as resolved."""
    site = tmp_path / 'site'
    site.mkdir()
    (tmp_path / 'outside.css').write_text('', encoding='utf-8')
    missing = check_html_refs.find_missing('<link href="../outside.css">', str(site))
    assert len(missing) == 1
    assert missing[0][0] == '../outside.css'


def test_find_missing_reports_only_absent_files(tmp_path):
    (tmp_path / 'present.css').write_text('', encoding='utf-8')
    html = ('<link href="present.css"><script src="missing.js"></script>'
            '<img src="present.css?v=1">')
    missing = check_html_refs.find_missing(html, str(tmp_path))
    assert len(missing) == 1
    assert missing[0][0] == 'missing.js'
    assert missing[0][1] == str(tmp_path / 'missing.js')


def test_real_index_html_resolves():
    assert check_html_refs.main() == 0
