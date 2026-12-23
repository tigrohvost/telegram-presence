"""No network or session. Constructors follow MTProto layer 233 and Bot API RichMessage."""
from enum import Enum
from types import SimpleNamespace as NS

import pytest

from telegram_presence.rich_text import has_formatting, plain_body, render_message


def tl(name, **fields):
    return type(name, (NS,), {})(**fields)


def rich(*blocks, part=False):
    return NS(message="", rich_message=tl("RichMessage", blocks=list(blocks), part=part))


def test_real_constructor_names_and_utf16_spans():
    msg = NS(message="⚡🚀 Рейн, ссылка!", text="ignored markdown", entities=[
        tl("MessageEntityBold", offset=4, length=4),
        tl("MessageEntityTextUrl", offset=10, length=6, url="https://example.com/цель"),
        tl("MessageEntityItalic", offset=10, length=6),
    ])
    assert has_formatting(msg)
    assert plain_body(msg) == msg.message
    assert render_message(msg) == "⚡🚀 **Рейн**, _ссылка_ [link: https://example.com/цель]!"


def test_raw_caption_links_keep_label_and_command_route_separate():
    msg = {"caption": "  📎 файл", "caption_entities": [
        {"type": "text_link", "offset": 5, "length": 4, "url": "https://example.org/@Rain"}],
        "quote": {"text": "@Rain, ответь"}}
    assert plain_body(msg) == "  📎 файл"
    assert "файл [link: https://example.org/@Rain]" in render_message(msg)
    assert "Quoted Telegram fragment" in render_message(msg)
    assert "@Rain, ответь" in render_message(msg)


def test_plain_command_never_rewritten_with_hidden_material():
    msg = NS(message=" /status", entities=[tl("MessageEntityBold", offset=1, length=7)],
             reply_to=NS(quote_text="other"), rich_message={"blocks": [{"type": "paragraph", "text": "hidden"}]})
    assert plain_body(msg) == render_message(msg) == " /status"


def test_entity_offsets_must_not_bisect_astral_characters():
    msg = {"text": "🚀AB", "entities": [
        {"type": "text_link", "offset": 1, "length": 1, "url": "https://wrong.invalid"},
        {"type": "bold", "offset": 2, "length": 1}]}
    result = render_message(msg)
    assert "🚀**A**B" in result and "wrong.invalid" not in result
    assert "INCOMPLETE" in result


def test_enumerations_adjacent_and_nested_entities():
    class Kind(str, Enum):
        BOLD = "bold"
    msg = NS(text="abcd", entities=[NS(type=Kind.BOLD, offset=0, length=3),
                                    NS(type="italic", offset=0, length=2),
                                    NS(type="underline", offset=3, length=1)])
    assert render_message(msg) == "**_ab_c**<u>d</u>"


@pytest.mark.parametrize("msg", [NS(message="a\n    b"), {"text": "a\tb"}, {"caption": "a  b"}])
def test_lost_whitespace_requests_full_render(msg):
    assert has_formatting(msg)
    assert render_message(msg) == plain_body(msg)


def test_expandable_formatted_quote_and_media_caption():
    msg = rich(
        tl("PageBlockHeading2", text=tl("TextBold", text=tl("TextPlain", text="Heading"))),
        tl("PageBlockBlockquoteBlocks", collapsed=True, blocks=[
            tl("PageBlockParagraph", text=tl("TextConcat", texts=[
                tl("TextPlain", text="See "), tl("TextUrl", text=tl("TextPlain", text="details"),
                                                 url="https://example.net/@rain")]))],
           caption=tl("TextPlain", text="author")),
        tl("PageBlockPreformatted", text=tl("TextPlain", text="if x:\n    x += 1"), language="python"),
        tl("PageBlockDocument", document_id=1234, caption=tl("PageCaption",
           text=tl("TextPlain", text="caption"), credit=tl("TextItalic", text="credit"))))
    assert has_formatting(msg)
    rendered = render_message(msg)
    for part in ("## **Heading**", "[collapsed quote]", "See details", "https://example.net/@rain",
                 "author", "```python\nif x:\n    x += 1", "media not read", "caption", "_credit_"):
        assert part in rendered
    assert "@rain" not in plain_body(msg)
    assert "See details" in plain_body(msg)
    assert "INCOMPLETE" not in rendered


def test_partial_flag_is_preserved_with_alternate_fallback():
    msg = rich(tl("PageBlockParagraph", text=tl("TextPlain", text="Rich body")), part=True)
    msg.message = "Preview"
    assert plain_body(msg) == "Preview"
    result = render_message(msg)
    assert "Rich body" in result and "Preview" in result and "INCOMPLETE" in result


def test_quote_does_not_trigger_addressing_and_retains_style():
    msg = NS(message="reply", reply_to=NS(quote_text="🚀 @Rain", quote_entities=[
        tl("MessageEntityBlockquote", offset=3, length=5, collapsed=True)]))
    assert has_formatting(msg)
    assert plain_body(msg) == "reply"
    assert "🚀 [collapsed quote]@Rain[/quote]" in render_message(msg)
    msg.reply_to.quote_rich = [tl("TextItalic", text=tl("TextPlain", text="quotation"))]
    assert "_quotation_" in render_message(msg)
    assert plain_body(msg) == "reply"


def test_bot_api_unknown_fields_and_rich_text_quotes():
    msg = NS(text=None, api_kwargs={"rich_message": {"blocks": [
        {"type": "heading", "size": 3, "text": "Title"},
        {"type": "details", "summary": "Click", "blocks": [
            {"type": "paragraph", "text": ["Test ", {"type": "bold", "text": "bold"},
                {"type": "custom_emoji", "alternative_text": "👌", "custom_emoji_id": "hidden_id"}]},
            {"type": "expandable_blockquote", "blocks": [{"type": "paragraph",
                "text": {"type": "mathematical_expression", "expression": "f(n) = n²"}}], "credit": "Author"},
            {"type": "pre", "text": "def f():\n    pass", "language": "py"}]}]}},
        quote=NS(text="", api_kwargs={"rich_texts": [["Hello ", {"type": "italic", "text": "@Rain"}]]}))
    value = render_message(msg)
    for expected in ("### Title", "Click", "Test **bold**👌", "[collapsed quote]", "f(n) = n²",
                     "Author", "def f():\n    pass", "Hello _@Rain_"):
        assert expected in value
    assert "hidden_id" not in value and "INCOMPLETE" not in value
    assert "@Rain" not in plain_body(msg)
    assert "Test bold👌" in plain_body(msg)


def test_tl_list_table_numbers_and_checkbox():
    msg = rich(tl("PageBlockOrderedList", start=2, items=[
        tl("PageListOrderedItemText", text=tl("TextPlain", text="First")),
        tl("PageListOrderedItemBlocks", checkbox=True, checked=True, blocks=[
            tl("PageBlockParagraph", text=tl("TextPlain", text="Second"))])]),
        tl("PageBlockTable", title=tl("TextPlain", text="Results"), rows=[
            tl("PageTableRow", cells=[tl("PageTableCell", text=tl("TextPlain", text="x")),
                                     tl("PageTableCell", text=tl("TextPlain", text="y"))])]))
    assert render_message(msg) == "2. First\n3. [x] Second\nResults\nx | y"


def test_bot_api_list_table_and_nonexecutable_button():
    msg = {"rich_message": {"blocks": [
        {"type": "list", "items": [{"label": "a)", "has_checkbox": True, "is_checked": True,
                                   "blocks": [{"type": "paragraph", "text": "Task"}]}]},
        {"type": "table", "cells": [[{"text": "x"}, {"text": "y"}], [{"text": "z"}, {"text": "w"}]],
         "caption": "Table caption"},
        {"type": "buttons", "buttons": [{"text": "Submit", "callback_data": "/do-not-send"}]},
    ]}}
    value = render_message(msg)
    assert "a) [x] Task" in value and "x | y\nz | w" in value and "Table caption" in value
    assert "Submit" in value and "/do-not-send" not in value and "INCOMPLETE" not in value


def test_untrusted_html_and_provider_fields_never_stringified():
    msg = rich(tl("PageBlockEmbed", html="HIDDEN", caption=tl("PageCaption", text="Caption")),
               tl("PageBlockUnsupported", data="HIDDEN"))
    value = render_message(msg)
    assert "HIDDEN" not in value and "Caption" in value and "INCOMPLETE" in value


def test_bounded_nested_and_cyclic_inputs():
    a = {"type": "details", "summary": "x"}
    a["blocks"] = [a]
    for msg in (rich(a), rich(*[tl("PageBlockParagraph", text="")]*9000), rich(None)):
        assert "INCOMPLETE" in render_message(msg)
        assert len(plain_body(msg)) <= 32768


@pytest.mark.parametrize("limit", [0, 1, 20, 80, 32768])
def test_length_limit_is_inclusive_of_notice(limit):
    value = render_message({"text": "x"*65536}, limit=limit)
    assert len(value) <= limit
    if limit >= 80:
        assert value.endswith("[INCOMPLETE Telegram text]")


def test_simple_plain_message_stays_identical():
    assert render_message({}) == "" and plain_body(None) == ""
    assert not has_formatting(NS(message="Как дела?"))
    assert render_message({"message": "Спасибо!"}) == "Спасибо!"


def test_synthetic_command_keeps_visual_text_but_not_command_prefix():
    msg = rich(tl("PageBlockParagraph", text=tl("TextPlain", text=" /status")))
    assert plain_body(msg) == " /status"
    assert not render_message(msg).lstrip().startswith("/")
    assert "/status" in render_message(msg)
    assert len(render_message(msg, limit=16)) <= 16


def test_buttons_keep_visible_anchors_and_url_targets_separate():
    msg = rich(tl("PageBlockButtonRow", buttons=[
        tl("PageButton", text=tl("TextPlain", text="Details"),
           type=tl("InlineButtonTypeUrl", url="https://example.com/@Rain"))]))
    assert plain_body(msg) == "Details"
    assert "https://example.com/@Rain" in render_message(msg)
    api = {"rich_message":{"blocks":[{"type":"paragraph", "text":{"type":"button", "button":{
        "text":"More", "url":"https://example.org", "callback_data":"secret_callback"
    }}}]}}
    assert plain_body(api) == "More"
    assert render_message(api) == "More [link: https://example.org]"


def test_date_raw_and_nested_tl_constructors():
    from datetime import datetime, timezone
    epoch = datetime(2026, 12, 16, 9, tzinfo=timezone.utc)
    msg = NS(message="then", entities=[tl("MessageEntityFormattedDate", offset=0, length=4, date=epoch)])
    assert "2026-12-16T09:00" in render_message(msg)
    assert "unix_time=1234" in render_message({"text":"this", "entities":[
        {"type":"date_time","offset":0,"length":4,"unix_time":1234}]})
