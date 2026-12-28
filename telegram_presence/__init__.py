"""telegram-presence: a group-chat presence organ for LLM agents.

Extracted from Rain (the Ouroboros project) — a live autonomous agent whose
group-chat behavior this package powered. The core loop decides *whether* the
agent wants to speak at all (want/depth gate), answers shallow things with a
light model draft, escalates substantive questions to a full delegate
composer, coalesces message bursts, respects per-chat caps and pauses, and
writes a decision log so under-delegation stays observable.

Since 0.3.0 the light decider runs a full *social read* per message
(addressed_to / referent / self_is_addressee / inner_thought / motivation),
keeps a per-chat entity glossary of third-party bots and personas so
sound-alike names are never self-attributed, treats Telegram forum topics as
hard scheduling and context lanes with their own cursors and quarantine, can
``wait`` on a moving conversational floor, and sends group replies/reactions
through a durable SQLite outbox with dead-letter tombstones.

Since 0.3.1 bundled transports preserve real Telegram forum-topic roots,
legacy group-action databases upgrade in place before the current natural-key
constraint is installed, and engage-cycle state persistence failures are
reported to the scheduler instead of looking like a fully durable success.

Since 0.3.2 a proactive pause that expires on its own (the anti-spam min-gap)
holds the decided action for reconsideration instead of discarding it while the
topic cursor moved past the message, and that hold is bounded in wall-clock
rather than in attempts. Authorship of the agent's own group messages is
recorded from the send path and persisted, so a reply to one of them is scored
as a reply rather than a bare-name mention.

0.4.0 syncs the remaining upstream delta. An `@`-term is a mention only when the
handle is the agent's own, so a lookalike nick no longer reads as a direct
address. A duplicated row inside one candidate packet yields one candidate.
Roster entities carry an `address_form` that only an explicit statement changes,
and records for one agent seen under different spellings merge into the earliest
one. A host can install a self-reference rule through the hooks layer, enforced
on the composer, the light draft and the draft fallback by regeneration or by
holding the message. A reply delivered through the outbox directly is recorded
in the action log as `reply_sent`.

0.5.0 syncs Rain 4.15.59: explicit composer abstention, scoped attachment and
forward provenance, bounded scene holds, per-chat retry backoff, dated participant
history, and actual ACK message IDs in conversation scenes. Evidence retrieval
remains host-owned.

0.6.0 adds recoverable delivery budgets, indexed receipts, and optional
consumer-protected inbox rotation, adapted from Rain 4.15.74.

0.7.0 adapts Rain 4.15.348's bounded Telegram rich text, direct parent
and retained-text evidence checks. Group context and model decisions are
restricted to the selected chat and topic.

0.8.0 keeps slash-prefixed content distinct from raw commands. Reader
self-checks run offline. A separate opt-in check reads the public Bot API spec.

0.8.1 declines ambiguous commands when the entity list cannot be checked.
Both adapters keep incomplete reads visible to the composer after normalization.

0.8.2 preserves the addressee across neutral follow-ups and separates replies
to the same message when their explicit @handles differ.

Everything host-specific (LLM calls, Telegram I/O, persona, state store) is
injected. Reusable outbound primitives add correlated envelopes and a durable,
bounded-retry outbox without importing Rain or a Telegram SDK.
"""
from telegram_presence import hooks
from telegram_presence.delegate import parse_delegate_result
from telegram_presence.schema import ASSESSMENT_SCHEMA
from telegram_presence.delivery import DeliveryRecord, DeliveryState, MessageEnvelope
from telegram_presence.engage import run_telegram_engage_cycle
from telegram_presence.inbox import GroupInbox, InboxAddResult, allowed_chats, matched_terms, drop_stale_reader_items
from telegram_presence.group_delivery import (
    GroupActionDeadLettered,
    GroupActionOutbox,
    deliver_group_action,
)
from telegram_presence.outbox import DurableOutbox
from telegram_presence.roster import entities_block, list_entities, remember_entity

__version__ = "0.8.2"
__all__ = [
    "hooks",
    "parse_delegate_result",
    "ASSESSMENT_SCHEMA",
    "drop_stale_reader_items",
    "run_telegram_engage_cycle",
    "GroupInbox",
    "InboxAddResult",
    "allowed_chats",
    "matched_terms",
    "MessageEnvelope",
    "DeliveryRecord",
    "DeliveryState",
    "DurableOutbox",
    "GroupActionOutbox",
    "GroupActionDeadLettered",
    "deliver_group_action",
    "remember_entity",
    "list_entities",
    "entities_block",
    "__version__",
]
