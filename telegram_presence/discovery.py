"""Opt-in Bot API schema check for rich message readers.

Only discover() performs I/O. Never poll from the delivery path. Probes use
synthetic values, never Telegram credentials, real messages or remote examples.
A successful probe demonstrates a local reader property, not send permission
or end-to-end compatibility. The caller owns scheduling and report storage.
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.request
from http.client import HTTPException

from .rich_text import plain_body, render_message

SOURCE = "https://core.telegram.org/bots/api"
_MAX_BYTES = 2 * 1024 * 1024
# Expected wire discriminants and field names, excluding the common "type".
# Keep this baseline independent of the renderer so regressions are visible.
_BASELINE = {
    "RichText": {
        **dict.fromkeys("bold italic underline strikethrough spoiler subscript superscript marked code".split(), "text"),
        "date_time": "text unix_time date_time_format", "text_mention": "text user",
        "custom_emoji": "custom_emoji_id alternative_text", "mathematical_expression": "expression",
        "url": "text url", "email_address": "text email_address", "phone_number": "text phone_number",
        "bank_card_number": "text bank_card_number", "ton_address": "text address", "mention": "text username",
        "hashtag": "text hashtag", "cashtag": "text cashtag", "bot_command": "text bot_command",
        "button": "button", "anchor": "name", "anchor_link": "text anchor_name",
        "reference": "text name", "reference_link": "text reference_name",
    },
    "RichBlock": {
        "paragraph": "text", "heading": "text size", "pre": "text language", "footer": "text", "divider": "",
        "mathematical_expression": "expression", "anchor": "name", "list": "items", "blockquote": "blocks credit",
        "expandable_blockquote": "blocks credit", "pullquote": "text credit", "collage": "blocks caption",
        "slideshow": "blocks caption", "table": "cells is_bordered is_striped is_compact caption",
        "details": "summary blocks is_open", "map": "location zoom width height caption",
        "buttons": "buttons align", "animation": "animation has_spoiler caption", "audio": "audio caption",
        "document": "document caption", "photo": "photo has_spoiler caption", "video": "video has_spoiler caption",
        "voice_note": "voice_note caption", "thinking": "text",
    },
}
_HEADING = re.compile(r'<a [^>]{1,256}href="#([a-z0-9]{1,80})"[^>]{0,64}>.{0,128}?</a>(Rich(?:Text|Block)[A-Za-z0-9]{0,64})</h4>')
_MEMBER = re.compile(r'<li><a href="#([a-z0-9]{1,80})">(Rich(?:Text|Block)[A-Z][A-Za-z0-9]{0,63})</a></li>')
_FIELD = re.compile(r'<tr>\s*<td>([a-z][a-z0-9_]{0,63})</td>')
_WIRE = re.compile(r'<td>type</td>\s*<td>String</td>\s*<td>Type of the (?:rich text|block), always “([a-z][a-z0-9_]{0,63})”</td>')


def _schema(html):
    # Recognise just the two union lists and their linked definition tables.
    # A missing list, truncated table or markup change cannot attest success.
    sections = {}
    for section in html.split("<h4>"):
        match = _HEADING.match(section)
        if match:
            anchor, name = match.groups()
            if name in sections or anchor != name.lower() or len(sections) >= 128:
                raise ValueError
            sections[name] = section
    schema = {}
    for family, baseline in _BASELINE.items():
        listing, end, _ = sections[family].partition("</ul>")
        members = _MEMBER.findall(listing)
        if not end or len(members) != listing.count("<li>") or not members:
            raise ValueError
        seen = set()
        for anchor, name in members:
            table, end, _ = sections[name].partition("</table>")
            wires, fields = _WIRE.findall(table), _FIELD.findall(table)
            if (anchor != name.lower() or not name.startswith(family) or not end or len(wires) != 1
                    or "type" not in fields or len(fields) > 64 or len(set(fields)) != len(fields)
                    or table.count("<tr>") != len(fields) + 1 or wires[0] in seen):
                raise ValueError
            seen.add(wires[0])
            schema[name] = (family, wires[0], sorted(set(fields) - {"type"}))
        if not baseline.keys() <= seen:
            raise ValueError
    return schema


_MARKERS = {
    "bold": "**", "italic": "_", "underline": "<u>", "strikethrough": "~~", "spoiler": "[spoiler]",
    "subscript": "<sub>", "superscript": "<sup>", "marked": "==", "code": "`", "pre": "```",
    "date_time": "[unix_time=123]", "url": "[link: https://example.invalid/]", "heading": "#",
    "mathematical_expression": "$", "blockquote": "[quote]", "expandable_blockquote": "[collapsed quote]",
    "pullquote": "[quote]", "divider": "---", "thinking": "[thinking]", "details": "[details]",
}


def _probe(family, wire, fields):
    # Project fixed fixtures onto documented fields. An unknown type that
    # preserves its text still requires review of the missing semantics.
    sample = "/status 🚀"
    paragraph = {"type": "paragraph", "text": sample}
    button = {"text": sample, "callback_data": "PRIVATE"}
    caption = "Caption" if "cells" in fields or "blocks" in fields else sample
    examples = {
        "text": sample, "name": "PRIVATE", "url": "https://example.invalid/", "unix_time": 123,
        "alternative_text": sample, "expression": sample, "blocks": [paragraph], "summary": "More",
        "items": [{"blocks": [paragraph]}], "cells": [[{"text": sample}]], "buttons": [button],
        "button": button, "caption": {"text": caption} if wire != "table" else caption,
    }
    node = {"type": wire, **{k: examples[k] for k in fields if k in examples}}
    block = {"type": "paragraph", "text": node} if family == "RichText" else node
    msg = {"rich_message": {"blocks": [block]}, "quote": {"text": "OTHER"}}
    plain, shown = plain_body(msg), render_message(msg)
    if wire in ("anchor", "divider"):
        retained = not plain.strip()
    else:
        retained = sample in plain and sample in shown
    if "caption" in fields:
        retained = retained and caption in plain and caption in shown and "[caption]" in shown
    return (retained and _MARKERS.get(wire, "") in shown and "INCOMPLETE" not in shown
            and "PRIVATE" not in plain + shown and "OTHER" not in plain and "OTHER" in shown
            and "example.invalid" not in plain and not shown.lstrip().startswith("/"))


def _unavailable(error):
    return dict(status="unavailable", source=SOURCE, fingerprint=None, checked=0,
                unknown=[], changed=[], failed=[], error=error)


_API = re.compile(r'<h4><a [^>]{1,256}href="#([a-z0-9]{1,80})"[^>]{0,64}>.{0,128}?</a>([a-zA-Z][a-zA-Z0-9]{1,63})</h4>')


def _catalog(html):
    names = {name for anchor, name in _API.findall(html) if anchor == name.lower()}
    # Missing sentinels imply a partial/changed documentation layout.
    if not 200 <= len(names) <= 1500 or not {"getMe", "Message", "RichText", "RichBlock", "Game"} <= names:
        raise ValueError
    return sorted(names)


def inspect_html(html: str, *, catalog=False) -> dict:
    """Check a bounded documentation snapshot without network or state."""
    if not isinstance(html, str) or len(html) > _MAX_BYTES:
        return _unavailable("invalid_input")
    try:
        schema = _schema(html)
        extra = {"catalog": _catalog(html)} if catalog else {}
    except (ValueError, KeyError):
        return _unavailable("invalid_schema")
    digest = hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()
    unknown, changed, failed = [], [], []
    for name, (family, wire, fields) in sorted(schema.items()):
        expected = _BASELINE[family].get(wire)
        if expected is None:
            unknown.append(name)
        elif sorted(expected.split()) != fields:
            changed.append(name)
        try:
            passed = _probe(family, wire, fields)
        except Exception:  # Isolate one broken constructor. Do not record arbitrary error text.
            passed = False
        if not passed:
            failed.append(name)
    return dict(status="review" if unknown or changed or failed else "ok", source=SOURCE,
                fingerprint=digest, checked=len(schema), unknown=unknown, changed=changed, failed=failed, **extra)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def discover(*, timeout: float = 8, catalog=False) -> dict:
    """GET the official Bot API page once. The socket timeout is in seconds."""
    if not 0 < timeout <= 30:
        raise ValueError("Use a timeout in (0, 30] seconds")
    try:
        with urllib.request.build_opener(_NoRedirect).open(SOURCE, timeout=timeout) as response:
            if response.status != 200 or response.headers.get_content_type() != "text/html":
                return _unavailable("invalid_response")
            data = response.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES:
            return _unavailable("oversized")
        return inspect_html(data.decode("utf-8"), catalog=catalog)
    except (OSError, ValueError, HTTPException):
        return _unavailable("fetch_failed")
