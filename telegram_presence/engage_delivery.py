"""Perform actions and return outcomes without mutating the caller's ledger.

Local counter copies project earlier successes for same-batch admission.
Only engage_ledger applies the returned outcomes to the cycle state.
"""
from __future__ import annotations

from typing import Any, Callable

import logging

from telegram_presence.engage_contracts import ActionDelivery, DeliveryResult
from telegram_presence.engage_limits import ENGAGE_REACT_DAILY_CAP
from telegram_presence.engage import _chat_caps, _global_caps
from telegram_presence.engage_receipts import _action_key, _append_action_log, reply_receipt
from telegram_presence.inbox import canonical_chat_peer

log = logging.getLogger(__name__)


def apply_action_plans(
    drive_root: Any,
    *,
    plans: list,
    chat: Any,
    st: dict,
    led: dict,
    pcd: dict,
    now: float,
    owner: int,
    completed_actions: set,
    cand_by_id: dict,
    addressed_ids: set,
    do_reply: Callable[[Any, int, str], bool],
    do_react: Callable[[Any, int, str], bool],
    notify: Callable[[str], Any],
) -> DeliveryResult:
    """Deliver validated plans; durable receipts and caller state stay distinct."""
    led, pcd = dict(led), dict(pcd)
    completed_actions = set(completed_actions)
    outcomes: list[ActionDelivery] = []
    reset_chat_day = False
    for p in plans:
        status, effect_applied = "ignored", False
        budget_already_charged = False
        try:
            if p.action == "reply":
                key = _action_key(chat, p.message_id, "reply")
                if key in completed_actions:
                    status = "already_done"
                    continue
                # Per-chat budget check
                if pcd.get('day_key') != led.get('day_key', ''):
                    reset_chat_day = True
                    pcd['day_key'] = led.get('day_key', '')
                    pcd['reply_count'] = 0
                    pcd['addressed_count'] = 0
                is_addressed = p.message_id in addressed_ids
                _reply_cap, _addressed_cap = _chat_caps(st, chat)
                _g_reply_cap, _g_addressed_cap = _global_caps(st)
                if is_addressed:
                    if pcd['addressed_count'] >= _addressed_cap:
                        status = "deferred"
                        continue
                    if led["addressed_reply_count_today"] >= _g_addressed_cap:
                        status = "deferred"
                        continue
                else:
                    if led["reply_count_today"] >= _g_reply_cap:
                        status = "deferred"
                        continue
                    if pcd['reply_count'] >= _reply_cap:
                        status = "deferred"
                        continue
                from telegram_presence.group_delivery import deliver_group_action
                delivery = deliver_group_action(
                    drive_root, chat=chat, msg_id=p.message_id,
                    action="reply", payload=p.text, sender=do_reply,
                    return_record=True,
                    accounting_day=led['day_key'], addressed=is_addressed,
                )
                if delivery:
                    delivered_text = str(delivery["record"].payload)
                    completed_actions.add(key)
                    effect_applied = True
                    status = "acknowledged"
                    budget_already_charged = bool(delivery.get('budget_already_charged'))
                    counter = "addressed_reply_count_today" if is_addressed else "reply_count_today"
                    if not budget_already_charged:
                        led[counter] += 1
                        if is_addressed:
                            pcd['addressed_count'] += 1
                        else:
                            pcd['reply_count'] += 1
                    led["last_action_ts"] = now

                    _append_action_log(drive_root, reply_receipt(
                        p, cand_by_id.get(p.message_id), chat, now, delivery, delivered_text, is_addressed,
                    ))
                else:
                    status = "failed"
            elif p.action == "react":
                key = _action_key(chat, p.message_id, "react")
                if key in completed_actions:
                    status = "already_done"
                    continue
                if led["react_count_today"] >= ENGAGE_REACT_DAILY_CAP:
                    status = "deferred"
                    continue
                from telegram_presence.group_delivery import deliver_group_action
                delivery = deliver_group_action(
                    drive_root, chat=chat, msg_id=p.message_id,
                    action="react", payload=p.emoji, sender=do_react,
                    return_record=True,
                    accounting_day=led['day_key'],
                )
                if delivery:
                    delivered_emoji = str(delivery["record"].payload)
                    completed_actions.add(key)
                    effect_applied = True
                    status = "acknowledged"
                    budget_already_charged = bool(delivery.get('budget_already_charged'))
                    if not budget_already_charged:
                        led["react_count_today"] += 1
                    led["last_action_ts"] = now

                    _c = cand_by_id.get(p.message_id)
                    _append_action_log(drive_root, {"ts": now,
                                                    "chat": canonical_chat_peer(chat),
                                                    "action": "react",
                                                    "message_id": p.message_id, "emoji": delivered_emoji,
                                                    "topic_id": getattr(_c, "topic_id", None),
                                                    "addressed_kind": getattr(_c, "addressed_kind", "none"),
                                                    "mentions_other": getattr(_c, "mentions_other", False),
                                                    "addressed_to": p.addressed_to,
                                                    "addressed_to_entity": p.addressed_to_entity,
                                                    "self_is_addressee": p.self_is_addressee,
                                                    "self_is_referent": p.self_is_referent,
                                                    "referent": p.referent,
                                                    "reason": p.reason})
                else:
                    status = "failed"
            elif p.action == "remember":
                key = _action_key(chat, p.message_id, "remember")
                if key in completed_actions:
                    status = "already_done"
                    continue
                _c = cand_by_id.get(p.message_id)
                handle = getattr(_c, "sender_username", None)
                if not handle:
                    continue
                try:
                    from telegram_presence.roster import set_note
                    if set_note(drive_root, chat, handle, p.note, now=now):
                        completed_actions.add(key)
                        effect_applied = True
                        status = "applied"

                        _append_action_log(drive_root, {"ts": now,
                                                        "chat": canonical_chat_peer(chat),
                                                        "action": "remember",
                                                        "message_id": p.message_id,
                                                        "handle": handle, "note": p.note,
                                                        "reason": p.reason})
                except Exception:
                    log.debug("telegram_engage: remember failed", exc_info=True)
                    status = "deferred"
            elif p.action == "remember_entity":
                key = _action_key(chat, p.message_id, "remember_entity")
                if key in completed_actions:
                    status = "already_done"
                    continue
                try:
                    from telegram_presence.roster import remember_entity
                    if remember_entity(drive_root, chat, p.entity, p.note, now=now):
                        completed_actions.add(key)
                        effect_applied = True
                        status = "applied"

                        _append_action_log(drive_root, {"ts": now,
                                                        "chat": canonical_chat_peer(chat),
                                                        "action": "remember_entity",
                                                        "message_id": p.message_id,
                                                        "entity": p.entity, "note": p.note,
                                                        "reason": p.reason})
                except Exception:
                    log.debug("telegram_engage: remember_entity failed", exc_info=True)
                    status = "deferred"
            elif p.action == "notify_owner":
                key = _action_key(chat, p.message_id, "notify_owner")
                if key in completed_actions:
                    status = "already_done"
                    continue
                if owner <= 0:
                    status = "deferred"
                    continue
                notify(f"[tg #{p.message_id}] {p.reason or p.text}")
                completed_actions.add(key)
                effect_applied = True
                status = "applied"

                _c = cand_by_id.get(p.message_id)
                _append_action_log(drive_root, {"ts": now,
                                                "chat": canonical_chat_peer(chat),
                                                "action": "notify_owner",
                                                "message_id": p.message_id,
                                                "addressed_kind": getattr(_c, "addressed_kind", "none"),
                                                "mentions_other": getattr(_c, "mentions_other", False),
                                                "addressed_to": p.addressed_to,
                                                "addressed_to_entity": p.addressed_to_entity,
                                                "self_is_addressee": p.self_is_addressee,
                                                "self_is_referent": p.self_is_referent,
                                                "referent": p.referent,
                                                "reason": p.reason})
        except Exception as exc:
            from telegram_presence.group_delivery import GroupActionDeadLettered
            if isinstance(exc, GroupActionDeadLettered):
                status = "terminal"
                # Exhausted delivery is terminal, not retryable. Persist one
                # explicit tombstone and let the chat cursor drain; otherwise
                # the same stable action ID poisons this lane forever.
                _append_action_log(drive_root, {
                    "ts": now,
                    "chat": canonical_chat_peer(chat),
                    "action": "dead_letter",
                    "terminal_action": p.action,
                    "message_id": p.message_id,
                    "attempts": exc.record.attempts,
                    "last_error": exc.record.last_error[:200],
                })
                try:
                    notify(
                        f"⚠️ Telegram group delivery permanently failed "
                        f"for {chat} #{p.message_id} ({p.action})"
                    )
                except Exception:
                    log.debug("telegram_engage: dead-letter owner alert failed", exc_info=True)
                continue
            if p.action in ("reply", "react", "notify_owner"):
                status = "failed"
            log.warning("telegram_engage: action apply failed (%s)", type(exc).__name__)

        finally:
            outcomes.append(ActionDelivery(
                p.message_id, p.action, status,
                addressed=p.message_id in addressed_ids, effect_applied=effect_applied,
                budget_already_charged=budget_already_charged,
            ))

    return DeliveryResult(tuple(outcomes), reset_chat_day=reset_chat_day)
