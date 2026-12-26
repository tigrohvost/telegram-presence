"""Repeatable reader checks. No account, user data, model or outgoing messages."""
from __future__ import annotations

from . import rich_text as reader
from .discovery import _BASELINE, _probe
from .engage import candidates_from_packet


def _case(msg, expected, display, eligible):
    body = reader.plain_body(msg)
    shown = reader.render_message(msg)
    row = {"message_id": 1, "sender_id": 2, "snippet": " ".join(body.split()),
           "formatted": reader.has_formatting(msg), **reader.slash_metadata(msg, body)}
    candidates = candidates_from_packet({"status": "ok", "recent": [row]})
    return (body == expected and display in shown and bool(candidates) == eligible
            and ("QUOTE" in shown if eligible else shown == expected)
            and "QUOTE" not in body and "hidden.invalid" not in body)


def _entity_limit():
    msg = {"caption": "/help", "caption_entities": [
        {"type": "bot_command", "offset": 0, "length": 5}] * 256
        + [{"type": "code", "offset": 0, "length": 5}]}
    shown = reader.render_message(msg)
    fields = reader.inbox_text(msg)
    return (not reader.is_raw_command(msg) and "literal_slash" not in fields
            and "INCOMPLETE" in shown and not shown.lstrip().startswith("/"))


def _cutoff():
    raw = "x" + "\u200b" * 32768 + "tail"
    fields = reader.inbox_text({"text": raw})
    return (fields.get("full_text_complete") is False
            and fields.get("original_chars_hint") == len(raw) and fields["formatted"])


def self_check() -> dict:
    """Exercise known shapes and boundaries. Emit only stable diagnostic IDs."""
    failed, checked = [], 0

    def check(name, func, *args):
        nonlocal checked
        checked += 1
        try:
            if func(*args):
                return
        except Exception:
            pass  # Neither provider objects nor exception text belong in a report.
        failed.append(name)

    for family, variants in _BASELINE.items():
        for wire, fields in variants.items():
            check(f"{family}.{wire}", _probe, family, wire, fields.split())

    check("entity_limit", _entity_limit)
    check("source_cutoff", _cutoff)
    quote = {"text": "QUOTE"}
    for label, raw in (("path", "/tmp/a"), ("root", "/"), ("slashes", "//host"),
                       ("inside", "a/b"), ("rich_only", ""), ("raw_command", "/help@ExampleBot x")):
        visible = raw or "/status"
        blocks = [{"type": "paragraph", "text": visible},
                  {"type": "paragraph", "text": {"type": "bold", "text": "more"}}]
        msg = {"text": raw, "quote": quote, "rich_message": {"blocks": blocks}}
        command = label == "raw_command"
        check(label, _case, msg, raw if command else visible + "\nmore",
              raw if command else "**more**", not command)
    check("literal_code", _case, {"caption": "/start", "quote": quote,
          "caption_entities": [{"type": "code", "offset": 0, "length": 6}]},
          "/start", "`/start`", True)
    check("utf16", _case, {"text": "🚀 a/b", "quote": quote, "entities": [
          {"type": "text_link", "offset": 3, "length": 3, "url": "https://hidden.invalid/"}]},
          "🚀 a/b", "a/b [link: https://hidden.invalid/]", True)
    return {"status": "review" if failed else "ok", "checked": checked, "failed": failed}


def main():
    import argparse
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--discover", action="store_true", help="also fetch the official Bot API schema")
    args = parser.parse_args()
    report = {"local": self_check()}
    if args.discover:
        from .discovery import discover
        report["official"] = discover()
    print(json.dumps(report, sort_keys=True))
    return int(any(item["status"] != "ok" for item in report.values()))


if __name__ == "__main__":
    raise SystemExit(main())
