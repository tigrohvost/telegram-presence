"""Bounded, display-only Telegram text for MTProto and Bot API messages.

Addressing always uses visible text. Formatting, carried link targets and reply
quotes are evidence only: never pass the decorated form to a command router.
No Telegram dependency, network, URL resolution, HTML parser or media download.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime

_MAX_CHARS = 32768
_MAX_ENTITIES = 256
_MAX_NODES = 2048
_MAX_DEPTH = 28
_INCOMPLETE = "[INCOMPLETE Telegram text]"
_SEQUENCE = (list, tuple)
_SURROGATE = re.compile(r"[\ud800-\udfff]")
_COMMAND = re.compile(r"\s*(/[A-Za-z0-9_]{1,32}(?:@[A-Za-z0-9_]{1,32})?)(?=\s|$)")
_WRAPS = {
    "bold": ("**", "**"), "italic": ("_", "_"), "underline": ("<u>", "</u>"),
    "strike": ("~~", "~~"), "strikethrough": ("~~", "~~"),
    "code": ("`", "`"), "fixed": ("`", "`"), "marked": ("==", "=="),
    "spoiler": ("[spoiler]", "[/spoiler]"), "subscript": ("<sub>", "</sub>"),
    "superscript": ("<sup>", "</sup>"), "diffinsert": ("[insert]", "[/insert]"),
    "diffdelete": ("[delete]", "[/delete]"), "thinking": ("[thinking]", "[/thinking]"),
}
_QUOTES = {"blockquote", "expandableblockquote", "blockquoteblocks", "pullquote"}
_MEDIA = {"photo", "document", "video", "audio", "animation", "voicenote", "map", "embed"}
_HEADINGS = {"title": 1, "header": 2, "subtitle": 2, "subheader": 3,
             **{f"heading{n}": n for n in range(1, 7)}}


def _get(obj, name, default=None):
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _field(obj, name):
    # Older python-telegram-bot releases preserve unknown JSON under api_kwargs.
    value = _get(obj, name)
    return value if value is not None else _get(_get(obj, "api_kwargs"), name)


def _kind(node):
    name = _get(node, "_") or type(node).__name__
    if isinstance(name, str):
        if name[:96] in ("PageButton", "RichMessageButton"):
            return "button"
        if name[:96] == "InlineButtonTypeUrl":
            return "url"
        if name.startswith(("RichText", "RichBlock")):
            # Bot API structured class names need not match their wire discriminant.
            wire = _get(node, "type")
            wire = getattr(wire, "value", wire)
            if isinstance(wire, str) and wire:
                return wire[:96].lower().replace("_", "")
        for prefix in ("MessageEntity", "PageBlock", "Text", "RichText", "RichBlock"):
            if name[:len(prefix)].lower() == prefix.lower() and len(name) > len(prefix):
                return name[len(prefix):96].lower().replace("_", "")
    name = _get(node, "type")
    name = getattr(name, "value", name)
    return name[:96].lower().replace("_", "") if isinstance(name, str) else ""


def _body_pair(msg):
    for key in ("message", "text", "caption"):
        text = _get(msg, key)
        if isinstance(text, str) and text:
            return text, _get(msg, "caption_entities" if key == "caption" else "entities")
    return "", None


def _utf16_positions(text):
    positions = {0: 0}
    units = 0
    for index, char in enumerate(text, 1):
        units += 2 if ord(char) > 0xFFFF else 1
        positions[units] = index
    return positions


def _uncheckable(entities):
    return entities is not None and (
        not isinstance(entities, _SEQUENCE) or len(entities) > _MAX_ENTITIES
    )


def is_slash_command(text: str, entities=None) -> bool:
    """Recognize a whole leading command token, never a prefix of a path.

    A code/pre span covering that token makes it an example. An explicit
    command takes precedence over conflicting formatting. Entity offsets are
    UTF-16 units. The leading whitespace and command token are all BMP.
    A supplied entity collection must be checkable in full before routing.
    """
    if not isinstance(text, str):
        return False
    match = _COMMAND.match(text, 0, _MAX_CHARS + 1)
    if not match or match.end() > _MAX_CHARS:
        return False
    if entities is None:
        return True
    if _uncheckable(entities):
        return False
    left, right = match.span(1)
    positions = None
    literal = False
    for entity in entities:
        start, size = _get(entity, "offset"), _get(entity, "length")
        if type(start) is not int or type(size) is not int:
            continue
        end = start + size
        if not 0 <= start <= left < right <= end:
            continue
        kind = _kind(entity)
        if kind == "botcommand" and start == left and end == right:
            return True
        if kind in ("code", "pre"):
            if positions is None:
                positions = _utf16_positions(text[:_MAX_CHARS])
            literal |= end in positions
    return not literal


def is_raw_command(msg) -> bool:
    """Classify only the original message or caption, never rich or quoted text."""
    return is_slash_command(*_body_pair(msg))


def _keep_command_preview(raw, entities):
    # Unverifiable formatting cannot authorize execution or prove a literal
    # example. Preserve a command-shaped preview for the group filter.
    return is_slash_command(raw, None if _uncheckable(entities) else entities)


def slash_metadata(msg, visible: str) -> dict[str, bool]:
    """Keep provenance only when flattening would invent a command."""
    if is_slash_command(visible) and not _keep_command_preview(*_body_pair(msg)):
        return {"literal_slash": True}
    return {}


def _quote(msg):
    header, quote = _get(msg, "reply_to"), _field(msg, "quote")
    return (_get(header, "quote_text") or _get(quote, "text"),
            _get(header, "quote_entities") or _get(quote, "entities"),
            _get(header, "quote_rich") or _field(quote, "rich_texts"))


def has_formatting(msg) -> bool:
    """True if a normalized preview could lose structure or a quoted fragment."""
    if _field(msg, "rich_message") is not None:
        return True
    raw, entities = _body_pair(msg)
    quote, _, rich_quote = _quote(msg)
    return bool(len(raw) > _MAX_CHARS or _uncheckable(entities) or entities
                or quote or rich_quote or re.search(r"[\r\n\t]| {2}", raw[:_MAX_CHARS]))


def _link(node):
    url = _get(node, "url")
    if url is None and _kind(_get(node, "type")) == "url":
        url = _get(_get(node, "type"), "url")
    if not isinstance(url, str) or not url:
        return ""
    if len(url) > 2048 or not url.isprintable():
        return " [link omitted]"
    return " [link: " + url + "]"


def _wrap(node, kind):
    if kind in _WRAPS:
        return _WRAPS[kind]
    if kind in _QUOTES:
        collapsed = kind == "expandableblockquote" or _get(node, "collapsed")
        return ("[collapsed quote]" if collapsed else "[quote]", "[/quote]")
    if kind in {"texturl", "textlink", "url", "button"}:
        return "", _link(node)
    if kind in {"pre", "preformatted"}:
        language = _get(node, "language")
        hint = language if isinstance(language, str) and re.fullmatch(r"[\w+.#-]{1,40}", language) else ""
        return "```" + hint + "\n", "\n```"
    if kind in {"datetime", "formatteddate", "date"}:
        stamp = _get(node, "unix_time", _get(node, "date"))
        if isinstance(stamp, datetime):
            return "", f" [date={stamp.isoformat()}]"
        if type(stamp) is int and abs(stamp) < 2**63:
            return "", f" [unix_time={stamp}]"
    return "", ""


class _LimitReached(Exception):
    pass


class _Writer:
    def __init__(self, limit, decorate):
        self.limit = min(max(0, limit), _MAX_CHARS)
        self.decorate = decorate
        self.remaining = self.limit
        self.nodes = 0
        self.list_depth = 0
        self.parts = []
        self.partial = False

    def put(self, text):
        if not isinstance(text, str):
            self.partial = True
            return
        if text:
            self.parts.append(text[:self.remaining])
            self.remaining -= len(text)
            if self.remaining < 0:
                raise _LimitReached

    def mark(self, text):
        if self.decorate:
            self.put(text)

    def finish(self):
        value = "".join(self.parts)
        if self.partial and self.decorate:
            suffix = ("\n" if value and self.limit > len(_INCOMPLETE) else "") + _INCOMPLETE
            value = value[:max(0, self.limit - len(suffix))] + suffix[:self.limit]
        return _SURROGATE.sub("\ufffd", value)

    def tick(self, depth):
        self.nodes += 1
        if self.nodes > _MAX_NODES or depth > _MAX_DEPTH:
            raise _LimitReached

    def entities(self, text, entities):
        """Insert markers only at exact UTF-16 boundaries, before any whitespace cleanup."""
        self.partial |= _uncheckable(entities)
        if not isinstance(text, str) or not isinstance(entities, _SEQUENCE) or not entities:
            self.put(text)
            return
        positions = _utf16_positions(text[:self.remaining])
        events = []
        for order, entity in enumerate(entities[:_MAX_ENTITIES]):
            start, length = _get(entity, "offset"), _get(entity, "length")
            if (type(start) is not int or type(length) is not int or length <= 0
                    or start not in positions or start + length not in positions):
                self.partial = True
                continue
            left, right = _wrap(entity, _kind(entity))
            if left or right:
                # Close adjacent runs before opening. Nest equal spans in wire order.
                events.append((positions[start], 1, -length, order, left))
                events.append((positions[start + length], 0, length, -order, right))
        cursor = 0
        for point, _, _, _, marker in sorted(events):
            self.put(text[cursor:point])
            self.put(marker)
            cursor = point
        self.put(text[cursor:self.remaining + cursor + 1])

    def children(self, items, sep, depth):
        if not isinstance(items, _SEQUENCE):
            self.partial = True
            return
        for i, child in enumerate(items):
            if i:
                self.put(sep)
            self.node(child, depth + 1)

    def listing(self, block, depth, ordered):
        items = _get(block, "items")
        if not isinstance(items, _SEQUENCE):
            self.partial = True
            return
        reverse = bool(_get(block, "reversed"))
        index = _get(block, "start")
        if type(index) is not int or abs(index) > 2**31:
            index = len(items) if reverse else 1
        for pos, item in enumerate(items):
            self.tick(depth)
            if pos:
                self.put("\n")
            value = _get(item, "value")
            if type(value) is int and abs(value) < 2**31:
                index = value
            self.mark("  " * self.list_depth)
            label = _get(item, "label") or _get(item, "num")
            if isinstance(label, str) and label:
                self.put(label)
                self.put(" ")
            else:
                self.mark(f"{index}. " if ordered else "- ")
            if _get(item, "checkbox") or _get(item, "has_checkbox"):
                self.mark("[x] " if _get(item, "checked") or _get(item, "is_checked") else "[ ] ")
            if _get(item, "blocks") is not None:
                self.list_depth += 1
                self.children(_get(item, "blocks"), "\n", depth)
                self.list_depth -= 1
            else:
                self.node(_get(item, "text", item), depth + 1)
            index += -1 if reverse else 1

    def buttons(self, items, depth):
        if not isinstance(items, _SEQUENCE):
            self.partial = True
            return
        for i, button in enumerate(items):
            if i:
                self.put(" ")
            self.node(_get(button, "text"), depth + 1)
            self.mark(_link(button))

    def table(self, table, depth):
        rows = _get(table, "rows") or _get(table, "cells")
        if not isinstance(rows, _SEQUENCE):
            self.partial = True
            return
        if _get(table, "title"):
            self.node(_get(table, "title"), depth + 1)
            self.put("\n")
        for i, row in enumerate(rows):
            self.tick(depth)
            if i:
                self.put("\n")
            cells = row if isinstance(row, _SEQUENCE) else _get(row, "cells")
            if not isinstance(cells, _SEQUENCE):
                self.partial = True
                continue
            for j, cell in enumerate(cells):
                if j:
                    self.put(" | " if self.decorate else "\t")
                flags = ["header"] if _get(cell, "header") or _get(cell, "is_header") else []
                for axis in ("colspan", "rowspan"):
                    count = _get(cell, axis)
                    if type(count) is int and 1 < count < 2**31:
                        flags.append(f"{axis}={count}")
                if flags:
                    self.mark("[" + " ".join(flags) + "] ")
                value = _get(cell, "text", cell if isinstance(cell, str) else "")
                self.node(value or "", depth + 1)

    def node(self, item, depth=0):
        """Visit only known text-bearing fields. Never stringify a provider object."""
        self.tick(depth)
        if isinstance(item, str):
            self.put(item)
            return
        if isinstance(item, _SEQUENCE):
            self.children(item, "", depth)
            return
        kind = _kind(item)
        text = _get(item, "text")
        blocks = _get(item, "blocks")
        if kind in ("empty", "anchor") and text is None:
            return
        if kind == "concat":
            self.children(_get(item, "texts"), "", depth)
        elif kind in ("list", "orderedlist"):
            self.listing(item, depth + 1, kind == "orderedlist")
        elif kind == "table":
            self.table(item, depth + 1)
        elif kind in ("math", "mathematicalexpression"):
            self.mark("$")
            self.put(_get(item, "expression") or _get(item, "source"))
            self.mark("$")
        elif kind == "customemoji":
            self.put(_get(item, "alternative_text") or _get(item, "alt") or "")
        elif kind == "divider":
            self.mark("---")
        elif kind == "cover":
            self.node(_get(item, "cover"), depth + 1)
        elif kind in {"buttons", "buttonrow"}:
            self.buttons(_get(item, "buttons"), depth)
        elif kind == "button" and _get(item, "button") is not None:
            self.buttons([_get(item, "button")], depth)
        elif kind in ("collage", "slideshow"):
            self.children(blocks if blocks is not None else _get(item, "items"), "\n", depth)
        elif kind in _MEDIA or kind == "image":
            self.mark(f"[Telegram {kind}, media not read]")
        else:
            if kind == "authordate":
                text = _get(item, "author")
            if kind == "details":
                text = _get(item, "summary") or _get(item, "title")
                self.mark("[details] ")
            if kind in _HEADINGS or kind == "heading":
                size = _get(item, "size", _HEADINGS.get(kind, 1))
                self.mark("#" * (size if type(size) is int and 1 <= size <= 6 else 1) + " ")
            left, right = _wrap(item, kind)
            self.mark(left)
            if text is not None:
                self.node(text, depth + 1)
            if blocks is not None:
                if text is not None:
                    self.put("\n")
                self.children(blocks, "\n", depth)
            if blocks is None and text is None:
                self.partial = True
            self.mark(right)
            if kind == "details":
                self.mark(" [/details]")
        for key in ("caption", "credit"):
            value = _get(item, key)
            if value is not None and _kind(value) != "empty":
                self.put("\n")
                label = "credit" if kind in _QUOTES else key
                self.mark("[" + label + "]")
                self.node(value, depth + 1)
                self.mark("[/" + label + "]")

    def rich(self, rich):
        self.partial |= bool(_get(rich, "part") or _get(rich, "is_partial"))
        blocks = _get(rich, "blocks")
        if not blocks:
            self.partial = True
        self.children(blocks, "\n", 0)


def _visible_body(msg) -> tuple[str, bool]:
    """Return visible text and signal missing source material before normalization."""
    original, entities = _body_pair(msg)
    raw = _SURROGATE.sub("\ufffd", original[:_MAX_CHARS])
    rich = _field(msg, "rich_message")
    incomplete = len(original) > _MAX_CHARS or _uncheckable(entities)
    if rich is None or _keep_command_preview(original, entities):
        return raw, incomplete
    # A partial block tree may omit the opening sentence of the visible preview.
    if raw.strip() and (_get(rich, "part") or _get(rich, "is_partial")):
        return raw, True
    out = _Writer(_MAX_CHARS, False)
    try:
        out.rich(rich)
    except _LimitReached:
        out.partial = True
    body = out.finish()
    return (body if body.strip() else raw), incomplete or out.partial


def plain_body(msg) -> str:
    """Visible message text only, without reply headers, hidden targets or display markers."""
    return _visible_body(msg)[0]


def inbox_text(msg) -> dict:
    """Build GroupInbox text kwargs before whitespace cleanup can hide a cutoff."""
    visible, incomplete = _visible_body(msg)
    fields = {"text": visible, "formatted": has_formatting(msg), **slash_metadata(msg, visible)}
    if incomplete:
        fields["full_text_complete"] = False
        raw, _ = _body_pair(msg)
        if len(raw) > _MAX_CHARS:
            fields["original_chars_hint"] = len(raw)
    return fields


def render_message(msg, *, limit=32768) -> str:
    """Read bounded untrusted text for display. Partial reads are marked in-band."""
    raw, entities = _body_pair(msg)
    rich = _field(msg, "rich_message")
    out = _Writer(limit, True)
    out.partial = _uncheckable(entities)
    command = is_slash_command(raw, entities)
    try:
        if command:
            out.put(raw)
        else:
            if rich is not None:
                out.rich(rich)
                if raw and raw not in "".join(out.parts):
                    out.put("\n")
                    out.entities(raw, entities)
            else:
                out.entities(raw, entities)
            quote, quote_entities, rich_quote = _quote(msg)
            if rich_quote or quote:
                out.put("\n[Quoted Telegram fragment, not the sender's own words]\n")
                if rich_quote:
                    out.children(rich_quote, "\n", 0)
                else:
                    out.entities(quote, quote_entities)
    except _LimitReached:
        out.partial = True
    value = out.finish()
    if (not command and value.lstrip().startswith("/")
            and (rich is not None or is_slash_command(value))):
        # A synthetic or ambiguous slash must never render as a raw command.
        protected = _Writer(limit, True)
        try:
            protected.put("[Telegram rich message]\n")
            protected.put(value)
        except _LimitReached:
            protected.partial = True
        return protected.finish()
    return value
