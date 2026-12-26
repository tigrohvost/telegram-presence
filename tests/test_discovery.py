"""Offline fixtures for the rich reader's documentation and probe boundaries."""
import io
import json
import urllib.error
from email.message import Message
from types import SimpleNamespace

import pytest

from telegram_presence import discovery as d


def _heading(name):
    return f'<h4><a class="anchor" href="#{name.lower()}"></a>{name}</h4>'


def _page(*extra):
    rows = [("RichTextBold", "bold", "text"), ("RichBlockParagraph", "paragraph", "text"), *extra]
    html = ""
    for family in ("RichText", "RichBlock"):
        html += _heading(family) + "<ul>"
        for name, _, _ in rows:
            if name.startswith(family):
                html += f'<li><a href="#{name.lower()}">{name}</a></li>'
        html += "</ul>"
    for name, wire, fields in rows:
        what = "rich text" if name.startswith("RichText") else "block"
        html += _heading(name) + "<table><tr><th>Field</th></tr>"
        html += f"<tr><td>type</td><td>String</td><td>Type of the {what}, always “{wire}”</td></tr>"
        html += "".join(f"<tr><td>{field}</td><td>String</td><td>ignored</td></tr>" for field in fields.split())
        html += "</table>"
    return html


@pytest.fixture
def page(monkeypatch):
    monkeypatch.setattr(d, "_BASELINE", {"RichText": {"bold": "text"}, "RichBlock": {"paragraph": "text"}})
    return _page()


def test_all_documented_fixtures_are_locally_readable():
    for family, variants in d._BASELINE.items():
        for wire, fields in variants.items():
            assert d._probe(family, wire, fields.split()), wire


def test_new_wire_names_are_reviewed_even_if_generic_text_survives(page):
    assert d.inspect_html(page)["status"] == "ok"
    report = d.inspect_html(_page(("RichBlockNew", "new", "text"), ("RichTextNew", "new", "opaque")))
    assert report["status"] == "review" and report["checked"] == 4
    assert report["unknown"] == ["RichBlockNew", "RichTextNew"]
    assert report["failed"] == ["RichTextNew"]
    assert report["fingerprint"] != d.inspect_html(page)["fingerprint"]


def test_field_changes_and_renderer_regressions_are_distinct(page, monkeypatch):
    html = page.replace("</table>", "<tr><td>optional</td></tr></table>", 1)
    report = d.inspect_html(html)
    assert report["changed"] == ["RichTextBold"] and report["status"] == "review"
    monkeypatch.setattr(d, "render_message", lambda msg: d.plain_body(msg))
    broken = d.inspect_html(page)
    assert broken["status"] == "review" and len(broken["failed"]) == 2
    assert broken["fingerprint"] != report["fingerprint"]


def test_untrusted_descriptions_and_errors_do_not_enter_reports(page, monkeypatch):
    assert d.inspect_html(page.replace("ignored", "PRIVATE")) == d.inspect_html(page)
    monkeypatch.setattr(d, "plain_body", lambda msg: 1 / 0)
    result = d.inspect_html(page)
    assert len(result["failed"]) == 2 and "zero" not in json.dumps(result)


def test_incomplete_stale_or_invalid_markup_is_not_success(page):
    for html in ("", page[:-8], page.replace("Bold", "Other", 1), page.replace("bold”", "strong”"),
                 page.replace("paragraph”", "<script>private</script>”"), _page(("RichTextBad", "bold", "text"))):
        report = d.inspect_html(html)
        assert report["status"] == "unavailable" and report["checked"] == 0
        assert report["fingerprint"] is None and "private" not in json.dumps(report)


def test_explicit_fetch_uses_fixed_origin_and_bounds(page, monkeypatch):
    def fetch(url, timeout):
        assert url == "https://core.telegram.org/bots/api" and timeout == 3
        response = io.BytesIO(page.encode())
        response.status = 200
        response.headers = Message()
        response.headers["Content-type"] = "text/html; charset=utf-8"
        return response

    def opener(handler):
        assert handler().redirect_request(None) is None
        return SimpleNamespace(open=fetch)

    monkeypatch.setattr(d.urllib.request, "build_opener", opener)
    assert d.discover(timeout=3) == d.inspect_html(page)
    monkeypatch.setattr(d, "_MAX_BYTES", 10)
    assert d.discover(timeout=3)["error"] == "oversized"


def test_network_failure_is_not_a_clean_result(monkeypatch):
    def fail(*args):
        raise urllib.error.URLError("PRIVATE")

    monkeypatch.setattr(d.urllib.request, "build_opener", fail)
    report = d.discover()
    assert report["status"] == "unavailable" and "PRIVATE" not in json.dumps(report)
    with pytest.raises(ValueError):
        d.discover(timeout=0)


def test_catalog_is_opt_in_bounded_and_does_not_copy_prose(page):
    assert d.inspect_html(page, catalog=True)["status"] == "unavailable"
    extras = ["getMe", "Message", "Game", "sendAnotherKind"] + [f"Thing{i}" for i in range(200)]
    html = page + "".join(_heading(name) for name in extras) + "UNTRUSTED PROSE"
    report = d.inspect_html(html, catalog=True)
    assert report["status"] == "ok" and set(extras) <= set(report["catalog"])
    assert "UNTRUSTED" not in str(report)
    assert "catalog" not in d.inspect_html(html)
