"""Pure checks for context that an injected composer must retrieve safely."""
from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from .engage_contracts import Candidate
from .inbox import canonical_chat_peer


# A missing attachment parent should not release a quick draft merely because
# the source fell outside the bounded history window. These are evidence cues
# for existing replies only, never a new decision to engage.
_READ_PARENT = re.compile(
    r"\b(?:прочт|прочита|чита|почита|откро|откры|разбер|разбир|изуч|проверь|посмотр|"
    r"что скажешь|что думаешь|оцени|прокомментиру|проанализ|расшифру|файл|вложени|документ|прикрепл|таблиц|цитат|"
    r"read\b|open\b|summari[sz]|review\b|file\b|attachment\b|document\b)", re.I)


def with_parent_request(candidate: Any, history: list, chat: Any) -> Any:
    """Bind a direct parent to this one composition, with live validation in the bridge."""
    if not isinstance(candidate, Candidate):
        return candidate
    mid = candidate.reply_to_message_id
    scope = canonical_chat_peer(chat)
    if (type(mid) is not int or not 0 < mid < candidate.message_id
            or mid == candidate.topic_id or not scope
            or (candidate.chat and canonical_chat_peer(candidate.chat) != scope)):
        return candidate
    found = [row for row in history if isinstance(row, dict) and row.get("message_id") == mid]
    parent = next((row for row in reversed(found)
                   if canonical_chat_peer(row.get("chat")) == scope
                   and row.get("topic_id") == candidate.topic_id), None)
    if parent is None and found:
        return candidate  # A known scope mismatch is not a missing parent.
    row = parent or {}
    length = row.get("original_chars")
    partial = (row.get("truncated") is True or row.get("full_text_complete") is False
               or (type(length) is int and length > len(str(row.get("snippet") or ""))))
    if not partial and row.get("formatted") is not True:
        # Known media has its own reader. A question about a missing parent
        # ("What do you think?") need not name the attachment or ask to read it.
        if row.get("image_present") or row.get("document_metadata") is not None:
            return candidate
        text = candidate.full_text or candidate.snippet or ""
        question = parent is None and candidate.addressed and "?" in text
        if not question and not _READ_PARENT.search(text):
            return candidate
    sender = row.get("sender_id")
    return replace(candidate, parent_text_requested=True,
                   parent_sender_id=sender if type(sender) is int else None)


def _has_direct_parent(candidate):
    """An ordinary topic post can name the topic root without replying to a post."""
    parent = getattr(candidate, "reply_to_message_id", None)
    return (type(parent) is int and parent > 0
            and parent != getattr(candidate, "topic_id", None)
            and parent != getattr(candidate, "message_id", None))


def needs_image_context(candidate, history: list, chat) -> bool:
    """Recognize image evidence only in the selected message's chat and topic."""
    if candidate is None:
        return False
    if getattr(candidate, "image_present", False):
        return True
    parent_id = getattr(candidate, "reply_to_message_id", None)
    if not _has_direct_parent(candidate):
        return False
    for row in history:
        if not isinstance(row, dict) or row.get("message_id") != parent_id:
            continue
        if canonical_chat_peer(row.get("chat", "")) != canonical_chat_peer(chat):
            continue
        if row.get("topic_id") != getattr(candidate, "topic_id", None):
            continue
        if row.get("image_present") is True:
            return True
    return False


def needs_document_context(candidate, history: list, chat) -> bool:
    """Recognize documents on the selected message or its scoped direct parent."""
    if candidate is None:
        return False
    if getattr(candidate, "document_metadata", None) is not None:
        return True
    parent_id = getattr(candidate, "reply_to_message_id", None)
    if not _has_direct_parent(candidate):
        return False
    return any(
        isinstance(row, dict)
        and row.get("message_id") == parent_id
        and canonical_chat_peer(row.get("chat", "")) == canonical_chat_peer(chat)
        and row.get("topic_id") == getattr(candidate, "topic_id", None)
        and row.get("document_metadata") is not None
        for row in history
    )


def needs_text_context(candidate):
    """Detect missing text without persisting the full unaddressed chat."""
    if candidate is None:
        return False
    if (getattr(candidate, "formatted", False) or getattr(candidate, "parent_text_requested", False)
            or getattr(candidate, "full_text_complete", None) is False):
        return True
    visible = str(getattr(candidate, "full_text", "") or
                  getattr(candidate, "snippet", "") or "")
    original_chars = getattr(candidate, "original_chars", 0) or 0
    retained = str(getattr(candidate, "full_text", "") or "")
    members = getattr(candidate, "merged_message_ids", ()) or ()
    if retained and len(members) <= 1 and original_chars > 0 and len(retained) == original_chars:
        return False
    return (bool(getattr(candidate, "truncated", False))
            or original_chars > len(visible) or len(visible) > 4096)
