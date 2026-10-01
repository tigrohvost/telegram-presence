"""Pure transport-evidence helpers shared by Telegram scenes and memory.

No text-based identity guesses; a reply intent is not a delivered utterance.
"""
from __future__ import annotations

import re
from typing import Any


def chat_key(value: Any) -> str:
    raw = str(value or "").strip().lstrip("@").lower()
    return raw if re.fullmatch(r"(?:[a-z0-9_]+|-\d+)", raw) else ""


def positive_id(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
        return number if number > 0 and str(value).strip() == str(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def sent_reply_rows(rows: Any) -> list[dict]:
    """Fold ACK + engage observation, without conflating independent sends."""
    out: list[dict] = []
    by_id: dict[tuple[str, str], int] = {}
    legacy: dict[tuple, int] = {}
    for row in rows or []:
        if not isinstance(row, dict) or row.get("action") not in ("reply", "reply_sent"):
            continue
        chat = chat_key(row.get("chat"))
        if not chat or not str(row.get("text") or "").strip():
            continue
        action_id = str(row.get("action_id") or "")
        key = (chat, row.get("message_id"), str(row["text"]))
        index = by_id.get((chat, action_id)) if action_id else None
        prior_index = legacy.get(key)
        if index is None and prior_index is not None:
            prior = out[prior_index]
            if (prior["action"] != row["action"]
                    and not (action_id and prior.get("action_id"))):
                index = prior_index
        if index is None:
            index = len(out)
            out.append(dict(row))
        else:
            prior = out[index]
            merged = {**prior, **row}
            # Delivery time and real Telegram ids come from the ACK; topic
            # identity may also be present on the engage observation.
            for field in ("telegram_message_ids", "topic_id"):
                if field not in row and field in prior:
                    merged[field] = prior[field]
            if prior["action"] == "reply_sent":
                merged["ts"] = prior["ts"]
            out[index] = merged
        legacy[key] = index
        if action_id:
            by_id[(chat, action_id)] = index
    return out


def message_meta(row: dict) -> dict:
    return {key: row[key] for key in (
        "chat", "topic_id", "message_id", "sender_id", "sender_username",
        "action_id", "telegram_message_ids",
    ) if key in row}


def in_lane(meta: dict, chat: str, topic_id: int | None, *, roots: set[int] = frozenset()) -> bool:
    if not chat_key(chat) or chat_key(meta.get("chat")) != chat_key(chat):
        return False
    # Missing is unknown, not general chat. No inference from prose.
    if "topic_id" not in meta:
        return False
    raw = meta["topic_id"]
    topic = positive_id(raw)
    if raw is not None and topic is None:
        return False
    mid = positive_id(meta.get("message_id"))
    if topic_id is None:
        return raw is None and mid not in roots
    return topic == topic_id or (raw is None and mid == topic_id)
