"""Pure checks for context that an injected composer must retrieve safely."""
from __future__ import annotations

def needs_image_context(candidate, history: list, chat) -> bool:
    """Recognize image evidence only in the selected message's chat and topic."""
    from telegram_presence.inbox import canonical_chat_peer

    if candidate is None:
        return False
    if getattr(candidate, "image_present", False):
        return True
    parent_id = getattr(candidate, "reply_to_message_id", None)
    if parent_id is None:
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
    from telegram_presence.inbox import canonical_chat_peer

    if candidate is None:
        return False
    if getattr(candidate, "document_metadata", None) is not None:
        return True
    parent_id = getattr(candidate, "reply_to_message_id", None)
    if parent_id is None:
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
    visible = str(getattr(candidate, "full_text", "") or
                  getattr(candidate, "snippet", "") or "")
    original_chars = getattr(candidate, "original_chars", 0) or 0
    retained = str(getattr(candidate, "full_text", "") or "")
    members = getattr(candidate, "merged_message_ids", ()) or ()
    if retained and len(members) <= 1 and original_chars > 0 and len(retained) == original_chars:
        return False
    return (bool(getattr(candidate, "truncated", False))
            or original_chars > len(visible) or len(visible) > 4096)
