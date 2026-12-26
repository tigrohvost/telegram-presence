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
    for entities in ([code, command], [command, code]):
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


@pytest.mark.parametrize("entities", [None, [], (), [{"type": "bot_command", "offset": 0, "length": 6}]])
def test_ordinary_command_with_no_or_valid_entities(entities):
    msg = {"text": "/panic", "entities": entities, "quote": {"text": "hidden"}}
    assert is_raw_command(msg)
    assert render_message(msg) == plain_body(msg) == "/panic"
    assert slash_metadata(msg, "/panic") == {}


@pytest.mark.parametrize("kind", ["code", "pre", "bot_command"])
@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("count", [256, 257])
def test_command_entity_limit_is_independent_of_order(kind, first, count):
    # Every span is valid. At 257 the last entity cannot be inspected safely.
    text = "/panic " + "x" * (count - 1)
    entries = [{"type": "mention", "offset": i + 7, "length": 1} for i in range(count - 1)]
    entries.insert(0 if first else len(entries), {"type": kind, "offset": 0, "length": 6})
    msg = {"caption": text, "caption_entities": tuple(entries)}
    command = count == 256 and kind == "bot_command"
    literal = count == 256 and kind != "bot_command"
    assert is_raw_command(msg) is command
    assert plain_body(msg) == text
    metadata = slash_metadata(msg, text)
    assert metadata == ({"literal_slash": True} if literal else {})
    row = {"message_id": 1, "snippet": text, "formatted": True, **metadata}
    assert bool(candidates_from_packet({"status": "ok", "recent": [row]})) is literal
    shown = render_message(msg)
    assert (shown == text) is command
    assert ("INCOMPLETE" in shown) is (count == 257)
    assert shown.lstrip().startswith("/") is command


@pytest.mark.parametrize("bad", [{}, {"type": "bot_command"}, "", 0, object()])
def test_unrecognized_entities_neither_authorize_nor_certify_literal_slash(bad):
    msg = {"text": "/panic", "entities": bad}
    assert not is_raw_command(msg)
    assert slash_metadata(msg, plain_body(msg)) == {}
    assert render_message(msg) == "[Telegram rich message]\n/panic\n[INCOMPLETE Telegram text]"
    msg["rich_message"] = _rich("@rain")
    assert plain_body(msg) == "/panic"  # the alternate body cannot bypass the group filter
    assert "INCOMPLETE" in render_message(msg)


def test_oversized_entities_are_never_walked_by_classifier():
    class Unreadable(list):
        def __iter__(self):
            raise AssertionError("oversized entity list was inspected")

        def __getitem__(self, index):
            raise AssertionError("oversized entity list was indexed")

    msg = {"text": "/panic", "entities": Unreadable([None] * 257)}
    assert not is_raw_command(msg)
    assert slash_metadata(msg, plain_body(msg)) == {}


def test_inbox_text_keeps_complete_ordinary_kwargs_and_flags_only_partial_trees():
    from telegram_presence.rich_text import inbox_text
    assert inbox_text({"text": "ok"}) == {"text": "ok", "formatted": False}
    assert inbox_text({"text": "x" * 32768}) == {"text": "x" * 32768, "formatted": False}
    partial = inbox_text({"text": "preview", "rich_message": dict(_rich("x"), part=True)})
    assert partial == {"text": "preview", "formatted": True, "full_text_complete": False}
    over = inbox_text({"rich_message": _rich("x" * 32769)})
    assert over == {"text": "x" * 32768, "formatted": True, "full_text_complete": False}
