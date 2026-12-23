"""Minimal semantic collisions with Bot API RichBlock and MTProto PageBlock."""
from types import SimpleNamespace as NS

from telegram_presence.rich_text import plain_body, render_message


def show(*blocks):
    return render_message({"rich_message": {"blocks": list(blocks)}})


def para(text):
    return {"type": "paragraph", "text": text}


def test_quote_credit_is_not_the_author_next_paragraph():
    quote = {"type": "expandable_blockquote", "blocks": [para("503")]}
    attributed = show(dict(quote, credit="Author A"))
    separate = show(quote, para("Author A"))
    assert "[collapsed quote]503[/quote]" in attributed
    assert "Author A" in attributed and "Author A" in separate
    assert attributed != separate


def test_document_caption_is_not_following_user_text():
    document = {"type":"document", "document":{"file_id":"not_for_display"}}
    captioned = show(dict(document, caption={"text":"Прогноз", "credit":"Author B"}))
    plain = show(document, para("Прогноз"), para("Author B"))
    assert "Прогноз" in captioned and "Author B" in captioned and "not_for_display" not in captioned
    assert captioned != plain


def test_merged_column_header_survives_both_adapters():
    bot = {"type":"table","cells":[[{"text":"Year"}],[{"text":"Q1"},{"text":"Q2"}]]}
    tl = {"_":"PageBlockTable","rows":[{"_":"PageTableRow","cells":[{"_":"PageTableCell",
          "text":{"_":"TextPlain","text":"Year"},"header":True,"colspan":2}]},
          {"_":"PageTableRow","cells":[{"text":"Q1"},{"text":"Q2"}]}]}
    merged = {"type":"table","cells":[[{"text":"Year","is_header":True,"colspan":2}], bot["cells"][1]]}
    assert show(bot) != show(merged)
    assert show(tl) == show(merged)
    assert "colspan=2" in show(merged) and "header" in show(merged)


def test_rows_are_not_flattened_to_first_row():
    table = {"type":"table","cells":[[{"text":"region","rowspan":2},{"text":"east"}],[{"text":"west"}]]}
    assert "rowspan=2" in show(table)
    assert show(table).index("east") < show(table).index("west")


def test_child_list_is_not_the_next_sibling():
    inner = {"_":"PageBlockList","items":[{"_":"PageListItemText","text":"child"}]}
    nested = {"_":"PageBlockList","items":[{"_":"PageListItemBlocks","blocks":[para("root"),inner]}]}
    flat = {"_":"PageBlockList","items":[{"_":"PageListItemText","text":"root"},*inner["items"]]}
    assert show(nested) != show(flat)
    assert "child" in show(nested) and "root" in show(nested)


def test_bot_structured_object_uses_wire_type_for_collapsed_quote():
    cls = type("RichBlockExpandableBlockQuotation", (NS,), {})
    quote = {"type": "expandable_blockquote", "blocks": [para("503")]}
    assert show(cls(**quote)) == show(quote)
    assert "collapsed quote" in show(cls(**quote))


def test_semantics_never_trigger_addressing():
    msg = {"rich_message":{"blocks":[{"type":"table","cells":[[{"text":"x","colspan":2,"is_header":True}]]},
         {"type":"photo","caption":{"text":"title","credit":"name"}}]}}
    assert plain_body(msg).split()==["x","title","name"]


def test_nonempty_alternate_preview_cannot_hide_rich_address():
    for raw in ("   ", "Rich message", "Рейн, 📎"):
        msg = {"message": raw, "rich_message": {"blocks": [para("Рейн, 📎")]},
               "quote": {"text": "@other"}}
        assert plain_body(msg) == "Рейн, 📎"
        assert "@other" in render_message(msg)


def test_cutoff_after_astral_character_preserves_utf8_and_marks_omission():
    for n in (32767, 32768, 32769):
        body = "🚀" * n
        out = render_message({"text": body})
        assert len(out) <= 32768 and out.encode("utf-8").decode("utf-8") == out
        assert ("INCOMPLETE" in out) == (n > 32768)
