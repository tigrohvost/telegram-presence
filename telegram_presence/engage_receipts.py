"""Durable engagement evidence shared by planning and delivery."""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any
from telegram_presence.inbox import canonical_chat_peer

log = logging.getLogger(__name__)
ACTION_LOG_REL = Path("state") / "telegram_engage_actions.jsonl"
DECISION_LOG_REL = Path("state") / "telegram_engage_decisions.jsonl"


def _append_action_log(drive_root: Any, row: dict[str, Any]) -> None:
    try:
        path = Path(drive_root) / ACTION_LOG_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        log.warning("telegram_engage: action log write failed", exc_info=True)


def _append_decision_log(drive_root: Any, row: dict[str, Any]) -> None:
    """Audit trail of decider plans vs what actually survived policy+validation
    — makes under-delegation and want-drops observable instead of silent."""
    try:
        path = Path(drive_root) / DECISION_LOG_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        log.warning("telegram_engage: decision log write failed", exc_info=True)


def _action_key(chat: Any, message_id: int, action: str) -> tuple[str, int, str]:
    return (canonical_chat_peer(chat), int(message_id), str(action or ""))


def _completed_action_keys(drive_root: Any, chat: Any) -> set[tuple[str, int, str]]:
    from telegram_presence.engage_receipt_index import receipt_index
    from telegram_presence.engage_budget import completed_delivery_keys
    want = canonical_chat_peer(chat)
    with receipt_index(drive_root) as conn:
        keys = {_action_key(row[0] or want, row[1], row[2]) for row in conn.execute(
            'SELECT chat,mid,action FROM completed WHERE chat IN (?, ?)', (want, ''))}
    return keys | completed_delivery_keys(drive_root, want)


def _own_reply_rows(drive_root: Any, chat: Any, limit: int = 30) -> list[dict]:
    """Last folded sent replies, in original journal order."""
    if limit <= 0:
        return []
    from telegram_presence.engage_receipt_index import receipt_index
    with receipt_index(drive_root) as conn:
        rows = conn.execute('SELECT value FROM own WHERE chat=? ORDER BY seq DESC LIMIT ?',
                            (canonical_chat_peer(chat), limit)).fetchall()
    return [json.loads(row[0]) for row in reversed(rows)]


def _recent_own_replies(drive_root: Any, chat: Any, limit: int = 5) -> list:
    """the agent's own recent reply texts in this chat — read-only decider context."""
    return [str(r["text"]).strip() for r in _own_reply_rows(drive_root, chat, limit=limit)]


def _thought_receipt(thought: str) -> dict[str, Any]:
    """Audit candidate-thought presence without persisting private prose."""
    value = str(thought or "")
    return {
        "inner_thought_present": bool(value.strip()),
        "inner_thought_chars": len(value),
        "inner_thought_sha256": hashlib.sha256(value.encode("utf-8")).hexdigest(),
    }


def reply_receipt(p, _c, chat, now, delivery, delivered_text, is_addressed) -> dict:
    _log_row = {"ts": now, "chat": canonical_chat_peer(chat),
                "action": "reply",
                "message_id": p.message_id, "text": delivered_text,
                "action_id": delivery["record"].action_id,
                "telegram_message_ids": list(delivery["record"].telegram_message_ids),
                "topic_id": getattr(_c, "topic_id", None), "reply_to_message_id": getattr(_c, "reply_to_message_id", None),
                "addressed": is_addressed, "reply_to_username": getattr(_c, "reply_to_username", None),
                "addressed_kind": getattr(_c, "addressed_kind", "none"), "reply_to_me": getattr(_c, "reply_to_me", False),
                "mentions_other": getattr(_c, "mentions_other", False),
                "addressed_to": p.addressed_to,
                "addressed_to_entity": p.addressed_to_entity,
                "self_is_addressee": p.self_is_addressee,
                "self_is_referent": p.self_is_referent,
                "address_confidence": p.address_confidence,
                "context_sufficient": p.context_sufficient,
                "referent": p.referent,
                "motivation": p.motivation,
                "reason": p.reason}
    if p.delegated:
        _log_row["delegated"] = True
    return _log_row
