"""Engagement ledger transitions; persistence belongs to the cycle adapter."""
from __future__ import annotations

import time as _time
from typing import Any, Optional
from telegram_presence.engage_contracts import Candidate, DeliveryResult
from telegram_presence.inbox import canonical_chat_peer
from telegram_presence.engage_limits import (ENGAGE_TOPIC_INVALID_MAX_ATTEMPTS,
    ENGAGE_THROTTLE_SECONDS, ENGAGE_RETRY_BACKOFF_BASE_SECONDS)


def _day_key(now: float) -> str:
    return _time.strftime("%Y-%m-%d", _time.gmtime(now))


def _normalize_per_chat_ledger(led: dict[str, Any]) -> None:
    """Merge legacy alias spellings into one canonical per-chat state key."""
    raw = led.get("per_chat")
    if not isinstance(raw, dict):
        led["per_chat"] = {}
        return
    merged: dict[str, dict[str, Any]] = {}
    additive = {"reply_count", "addressed_count"}
    monotonic = {
        "spool_consumed_ts", "spool_consumed_seq",
        "retry_not_before_ts", "retry_failure_count",
    }
    for raw_chat, raw_entry in raw.items():
        if not isinstance(raw_entry, dict):
            continue
        chat = canonical_chat_peer(raw_chat) or str(raw_chat)
        entry = merged.setdefault(chat, {})
        for key, value in raw_entry.items():
            if key in additive:
                try:
                    entry[key] = int(entry.get(key) or 0) + int(value or 0)
                except (TypeError, ValueError):
                    entry.setdefault(key, 0)
            elif key in monotonic:
                try:
                    entry[key] = max(float(entry.get(key) or 0), float(value or 0))
                    if key in {"spool_consumed_seq", "retry_failure_count"}:
                        entry[key] = int(entry[key])
                except (TypeError, ValueError):
                    pass
            elif key == "topics" and isinstance(value, dict):
                merged_topics = entry.setdefault("topics", {})
                if not isinstance(merged_topics, dict):
                    merged_topics = {}
                    entry["topics"] = merged_topics
                topic_monotonic = {
                    "spool_consumed_ts", "spool_consumed_seq",
                    "retry_not_before_ts", "retry_failure_count", "updated_ts",
                }
                for topic_key, topic_value in value.items():
                    if not isinstance(topic_value, dict):
                        continue
                    merged_topic = merged_topics.setdefault(str(topic_key), {})
                    if not isinstance(merged_topic, dict):
                        merged_topic = {}
                        merged_topics[str(topic_key)] = merged_topic
                    for topic_field, topic_field_value in topic_value.items():
                        if topic_field in topic_monotonic:
                            try:
                                merged_topic[topic_field] = max(
                                    float(merged_topic.get(topic_field) or 0),
                                    float(topic_field_value or 0),
                                )
                                if topic_field in {
                                    "spool_consumed_seq", "retry_failure_count",
                                }:
                                    merged_topic[topic_field] = int(
                                        merged_topic[topic_field]
                                    )
                            except (TypeError, ValueError):
                                pass
                        else:
                            merged_topic.setdefault(topic_field, topic_field_value)
            else:
                entry.setdefault(key, value)
    led["per_chat"] = merged


def _chat_cursor(led: dict, chat: Any) -> float:
    """Spool cursor for one chat; falls back to the legacy global cursor."""
    per_chat = led.get("per_chat") if isinstance(led.get("per_chat"), dict) else {}
    entry = per_chat.get(canonical_chat_peer(chat)) if isinstance(per_chat, dict) else None
    if isinstance(entry, dict) and entry.get("spool_consumed_ts") is not None:
        try:
            return float(entry["spool_consumed_ts"])
        except (TypeError, ValueError):
            pass
    try:
        return float(led.get("spool_consumed_ts") or 0)
    except (TypeError, ValueError):
        return 0.0


def _chat_seq_cursor(led: dict, chat: Any) -> Optional[int]:
    """Monotonic spool cursor; None keeps legacy timestamp filtering active."""
    per_chat = led.get("per_chat") if isinstance(led.get("per_chat"), dict) else {}
    entry = per_chat.get(canonical_chat_peer(chat)) if isinstance(per_chat, dict) else None
    value = entry.get("spool_consumed_seq") if isinstance(entry, dict) else None
    if value is None:
        value = led.get("spool_consumed_seq")
    if value is None:
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def _chat_retry_not_before(led: dict, chat: Any) -> float:
    """Retry deadline for one chat, with a read-only legacy-global fallback."""
    per_chat = led.get("per_chat") if isinstance(led.get("per_chat"), dict) else {}
    entry = per_chat.get(canonical_chat_peer(chat)) if isinstance(per_chat, dict) else None
    value = entry.get("retry_not_before_ts") if isinstance(entry, dict) else None
    if value is None:
        value = led.get("retry_not_before_ts")
    try:
        return max(0.0, float(value or 0))
    except (TypeError, ValueError):
        return 0.0


def _topic_key(topic_id: Optional[int]) -> str:
    return "main" if topic_id is None else f"topic:{int(topic_id)}"


def _topic_state(pcd: dict[str, Any], topic_id: Optional[int]) -> dict[str, Any]:
    topics = pcd.setdefault("topics", {})
    if not isinstance(topics, dict):
        topics = {}
        pcd["topics"] = topics
    key = _topic_key(topic_id)
    entry = topics.get(key)
    if not isinstance(entry, dict):
        entry = {}
        for cursor_key in ("spool_consumed_ts", "spool_consumed_seq"):
            if pcd.get(cursor_key) is not None:
                entry[cursor_key] = pcd[cursor_key]
        topics[key] = entry
    return entry


def _advance_topic_cursor(entry: dict[str, Any], candidates: list[Candidate], now: float,
                          *, clear_failure: bool = True) -> None:
    seqs = [int(c.spool_seq) for c in candidates if c.spool_seq is not None]
    timestamps = [float(c.ts) for c in candidates]
    if seqs:
        entry["spool_consumed_seq"] = max(
            int(entry.get("spool_consumed_seq") or 0), max(seqs)
        )
    if timestamps:
        entry["spool_consumed_ts"] = max(
            float(entry.get("spool_consumed_ts") or 0), max(timestamps)
        )
    entry["updated_ts"] = float(now)
    if clear_failure:
        entry["retry_failure_count"] = 0
        entry.pop("retry_not_before_ts", None)


def _topic_retry_active(entry: dict[str, Any], now: float) -> bool:
    try:
        return float(entry.get("retry_not_before_ts") or 0) > float(now)
    except (TypeError, ValueError):
        return False


def _note_topic_failure(entry: dict[str, Any], now: float) -> tuple[int, bool]:
    """Record one topic-local failure; return (attempts, quarantined)."""
    attempts = min(
        ENGAGE_TOPIC_INVALID_MAX_ATTEMPTS,
        int(entry.get("retry_failure_count") or 0) + 1,
    )
    entry["retry_failure_count"] = attempts
    entry["updated_ts"] = float(now)
    if attempts >= ENGAGE_TOPIC_INVALID_MAX_ATTEMPTS:
        entry.pop("retry_not_before_ts", None)
        return attempts, True
    delay = min(
        ENGAGE_THROTTLE_SECONDS,
        ENGAGE_RETRY_BACKOFF_BASE_SECONDS * (2 ** (attempts - 1)),
    )
    entry["retry_not_before_ts"] = float(now) + float(delay)
    return attempts, False


def prepare_cycle_ledger(st: dict, now: float) -> dict:
    led = st.get("telegram_engage") if isinstance(st.get("telegram_engage"), dict) else {}
    _normalize_per_chat_ledger(led)
    today = _day_key(now)
    if led.get("day_key") != today:
        # Day roll resets budgets but must keep per-chat spool cursors, or
        # every chat would re-see (and re-judge) its whole recent spool window.
        old_per_chat = led.get("per_chat") if isinstance(led.get("per_chat"), dict) else {}
        kept_per_chat = {}
        for chat_key, entry in old_per_chat.items():
            if isinstance(entry, dict) and (
                entry.get("spool_consumed_ts") is not None
                or entry.get("spool_consumed_seq") is not None
                or entry.get("retry_not_before_ts") is not None
                or isinstance(entry.get("topics"), dict)
            ):
                kept = {
                    "day_key": today, "reply_count": 0, "addressed_count": 0,
                }
                if entry.get("spool_consumed_ts") is not None:
                    kept["spool_consumed_ts"] = entry["spool_consumed_ts"]
                if entry.get("spool_consumed_seq") is not None:
                    kept["spool_consumed_seq"] = entry["spool_consumed_seq"]
                if entry.get("retry_not_before_ts") is not None:
                    kept["retry_not_before_ts"] = entry["retry_not_before_ts"]
                    kept["retry_failure_count"] = int(
                        entry.get("retry_failure_count") or 0
                    )
                if isinstance(entry.get("topics"), dict):
                    kept["topics"] = entry["topics"]
                kept_per_chat[chat_key] = kept
        led = {"day_key": today, "reply_count_today": 0, "react_count_today": 0,
               "per_chat": kept_per_chat,
               "addressed_reply_count_today": 0,
               "last_action_ts": led.get("last_action_ts", 0),
               "spool_consumed_ts": led.get("spool_consumed_ts", 0),
               "spool_consumed_seq": led.get("spool_consumed_seq"),
               # Preserve lifecycle state across daily budget rollover.
               "scene_holds": (led.get("scene_holds") if
                               isinstance(led.get("scene_holds"), dict) else {})}
    led.setdefault("reply_count_today", 0)
    led.setdefault("react_count_today", 0)
    led.setdefault("addressed_reply_count_today", 0)
    led["last_cycle_ts"] = now

    return led


def migrate_retry_ledger(led: dict, chats: list) -> None:
    per_chat = led.setdefault("per_chat", {})
    # One-version migration from the old global retry ledger.  Preserve its
    # deadline, but copy it into each configured chat so the first recovered
    # lane cannot continue blocking every unrelated lane.
    legacy_retry_deadline = float(led.get("retry_not_before_ts") or 0)
    legacy_retry_count = int(led.get("retry_failure_count") or 0)
    if legacy_retry_deadline:
        for chat in chats:
            pcd = per_chat.setdefault(
                canonical_chat_peer(chat),
                {"day_key": led.get("day_key", ""), "reply_count": 0,
                 "addressed_count": 0},
            )
            pcd.setdefault("retry_not_before_ts", legacy_retry_deadline)
            pcd.setdefault("retry_failure_count", legacy_retry_count)
    led.pop("retry_not_before_ts", None)
    led.pop("retry_failure_count", None)




def apply_delivery_result(
    led: dict, pcd: dict, completed_actions: set, deferred_message_ids: set[int],
    result: DeliveryResult, *, chat: Any, now: float,
) -> dict:
    """Commit observed effects once; deferrals and terminal failures carry no charge."""
    from telegram_presence.engage_receipts import _action_key

    if result.reset_chat_day and pcd.get("day_key") != led.get("day_key", ""):
        pcd.update(day_key=led.get("day_key", ""), reply_count=0, addressed_count=0)
    for action in result.actions:
        key = _action_key(chat, action.message_id, action.action)
        if action.effect_applied and key not in completed_actions:
            completed_actions.add(key)
            if action.action == "reply" and not action.budget_already_charged:
                counter = "addressed_reply_count_today" if action.addressed else "reply_count_today"
                led[counter] += 1
                pcd["addressed_count" if action.addressed else "reply_count"] += 1
                led["last_action_ts"] = now
            elif action.action == "react" and not action.budget_already_charged:
                led["react_count_today"] += 1
                led["last_action_ts"] = now
        if action.status == "deferred":
            deferred_message_ids.add(action.message_id)
    return {"acted": result.acted, "applied_side_effects": result.applied_side_effects,
            "delivery_failed_ids": result.delivery_failed_ids}
