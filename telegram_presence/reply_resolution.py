"""Resolve delegated and visual reply plans without changing outbound gates."""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)


def resolve_delegate_plans(plans: list, *, cand_by_id: dict, chat: Any,
                           completed_actions: set, compose_delegate: Optional[Callable[..., str]],
                           history: list, own_rows: list,
                           return_deferred: bool = False) -> Any:
    """Compose replies; failed visual replies defer rather than publish drafts."""
    from telegram_presence import engage
    from telegram_presence.evidence import needs_document_context, needs_image_context
    from telegram_presence.evidence import needs_text_context, with_parent_request

    out: list = []
    deferred: set[int] = set()

    def _needs_evidence(candidate: Any) -> bool:
        # Incomplete text and attachments require composer evidence;
        # the same predicate prevents an ungrounded quick-text fallback.
        return (needs_text_context(candidate)
                or needs_document_context(candidate, history, chat)
                or needs_image_context(candidate, history, chat))

    def _fallback(p: Any, candidate: Any, *, defer_only: bool = False) -> bool:
        defer_only = defer_only or _needs_evidence(candidate)
        if not defer_only and (p.text or "").strip() and not engage._hooks.violates_self_reference(p.text or ""):
            out.append(replace(p, action="reply"))
            return True
        deferred.add(p.message_id)
        return False

    for p in plans:
        if p.action not in {"reply", "delegate"}:
            out.append(p)
            continue
        candidate = with_parent_request(cand_by_id.get(p.message_id), history, chat)
        if p.action == "reply" and not _needs_evidence(candidate):
            out.append(p)
            continue
        if engage._action_key(chat, p.message_id, "reply") in completed_actions:
            continue
        if compose_delegate is None or candidate is None:
            _fallback(p, candidate)
            continue
        thread_text = ""
        try:
            from telegram_presence.thread import thread_for_delegate
            thread_text = thread_for_delegate(history, own_rows, candidate)
        except Exception:
            log.debug("telegram_engage: delegate thread failed", exc_info=True)
        try:
            try:
                composed = compose_delegate(
                    candidate, thread_text, chat=str(chat), decision=p,
                )
            except TypeError:
                # Preserve compatibility with injected/test composers.
                composed = compose_delegate(candidate, thread_text, chat=str(chat))
            from telegram_presence.delegate import parse_delegate_result
            outcome = parse_delegate_result(composed, rendered=True)
        except Exception as exc:
            log.warning("telegram_engage: delegate composer failed (%s)", type(exc).__name__)
            _fallback(p, candidate)
            continue
        if outcome["status"] == "abstain":
            out.append(replace(p, action="ignore", want="no", depth="", text="",
                               reason="delegate_abstain: " + outcome["reason"],
                               delegated=True))
            continue
        if outcome["status"] != "reply":
            _fallback(p, candidate, defer_only=outcome.get("reason") == "primary_unavailable_reserve_wait")
            continue
        out.append(replace(p, action="reply", text=engage.cap_delegate_reply(outcome["text"]),
                           delegated=True))
    if return_deferred:
        return out, deferred
    return out
