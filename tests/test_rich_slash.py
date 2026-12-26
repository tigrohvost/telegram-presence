"""Raw Telegram commands and slash-prefixed content must stay separate."""
from types import SimpleNamespace as NS

import pytest

from telegram_presence.engage import candidates_from_packet
from telegram_presence.rich_text import (
    is_raw_command, is_slash_command, plain_body, render_message, slash_metadata,
)


def _rich(first):
    return {"blocks": [
        {"type": "paragraph", "text": first},
        {"type": "paragraph", "text": {"type": "bold", "text": "more"}},
    ]}


@pytest.mark.parametrize("text", [
    "/", "//host/share", "  /var/log/rain", "/status/data", "/etc/app.cfg",
    "/api-v1", "/Пример", "https://example.org/a/b", "A/B", "/" + "x" * 33,
])
def test_paths_and_slashes_keep_blocks_and_quotes(text):
    msg = {"text": text, "rich_message": _rich(text), "quote": {"text": "@rain"}}
    assert not is_raw_command(msg)
    assert plain_body(msg) == text + "\nmore"
    assert slash_metadata(msg, plain_body(msg)) == {}
    shown = render_message(msg)
    assert text in shown and "**more**" in shown and "@rain" in shown
    assert not shown.lstrip().startswith("/")


@pytest.mark.parametrize("text", [
    " /status", "/start@ExampleBot arg", "\n/help_2\nnext", "/" + "x" * 32,
])
def test_raw_command_beats_hidden_text_and_quotes(text):
    msg = NS(message=text, rich_message=_rich("/other"), reply_to=NS(quote_text="hidden"))
    assert is_raw_command(msg)
    assert render_message(msg) == plain_body(msg) == text
    assert slash_metadata(msg, text) == {}


def test_caption_path_keeps_entity_offsets_and_quote_out_of_addressing():
    msg = {"caption": "/a/b 🚀 ok", "caption_entities": [
        {"type": "bold", "offset": 8, "length": 2}],
        "quote": {"text": "@rain"}}
    assert plain_body(msg) == msg["caption"]
    shown = render_message(msg)
    assert "/a/b 🚀 **ok**" in shown and "@rain" in shown


@pytest.mark.parametrize(("kind", "marker"), [("code", "`/foo`"), ("pre", "```\n/foo\n```")])
def test_explicit_code_in_caption_is_content(kind, marker):
    msg = {"caption": " /foo details", "caption_entities": [
        {"type": kind, "offset": 1, "length": 4}], "quote": {"text": "quoted"}}
    assert not is_raw_command(msg)
    assert slash_metadata(msg, plain_body(msg)) == {"literal_slash": True}
    assert marker in render_message(msg) and "quoted" in render_message(msg)


def test_only_valid_complete_code_spans_opt_out_of_command_filter():
    text = " /foo 🚀"
    code = {"_": "MessageEntityCode", "offset": 1, "length": 7}
    command = {"_": "MessageEntityBotCommand", "offset": 1, "length": 4}
    assert not is_slash_command(text, [code])
    for bad in (dict(code, length=3), dict(code, length=6), dict(code, length=99),
                dict(code, offset=True), dict(code, offset=2), dict(code, length="4")):
        assert is_slash_command(text, [bad])
    for entities in ([code, command], [command, code], [code] * 257):
        assert is_slash_command(text, entities)


def test_synthetic_command_preserves_display_without_authorizing_it():
    for preview in ("", "Telegram preview"):
        msg = {"text": preview, "rich_message": _rich("/status")}
        assert not is_raw_command(msg)
        assert plain_body(msg) == "/status\nmore"
        assert slash_metadata(msg, plain_body(msg)) == {"literal_slash": True}
        shown = render_message(msg)
        assert shown.startswith("[Telegram rich message]\n/status\n**more**")
        assert len(render_message(msg, limit=16)) <= 16


def test_partial_tree_keeps_original_preview_and_marks_omission():
    msg = {"text": "/tmp/a", "rich_message": dict(_rich("other"), is_partial=True)}
    assert plain_body(msg) == "/tmp/a"
    shown = render_message(msg)
    assert "/tmp/a" in shown and "**more**" in shown and "INCOMPLETE" in shown


def test_legacy_rows_use_token_boundary_and_require_explicit_provenance():
    rows = [
        {"message_id": 1, "snippet": "/start@ExampleBot arg", "formatted": True},
        {"message_id": 2, "snippet": " /status"},
        {"message_id": 3, "snippet": " /status", "literal_slash": True},
        {"message_id": 4, "snippet": "/foo", "literal_slash": 1, "formatted": True},
        {"message_id": 5, "snippet": "/var/log/rain"},
        {"message_id": 6, "snippet": "//host"},
        {"message_id": 7, "snippet": "/foo", "literal_slash": True, "formatted": True},
    ]
    candidates = candidates_from_packet({"status": "ok", "recent": rows})
    assert [c.message_id for c in candidates] == [5, 6, 7]
