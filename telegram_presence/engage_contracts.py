"""Data exchanged by Telegram planning, policy and delivery."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Optional


@dataclass
class Candidate:
    message_id: int
    addressed: bool          # True = mention / reply_to_me; False = unaddressed recent
    snippet: str
    sender_id: Optional[int] = None
    from_me: bool = False
    sender_username: Optional[str] = None
    chat: str = ""  # group username (e.g. @examplechat)
    sender_name: Optional[str] = None
    addressed_kind: str = "none"   # mention | reply | name_only | none
    mentions_other: bool = False
    reply_to_username: Optional[str] = None
    reply_to_me: bool = False
    ts: float = 0.0
    full_text: str = ""
    truncated: bool = False
    original_chars: int = 0
    topic_id: Optional[int] = None
    spool_seq: Optional[int] = None
    reply_to_message_id: Optional[int] = None
    mentioned_handles: tuple[str, ...] = ()
    merged_message_ids: tuple[int, ...] = ()  # burst members folded into this anchor
    image_present: bool = False
    media_reference: Optional[dict[str, Any]] = None
    document_metadata: Optional[dict[str, Any]] = None  # untrusted attachment metadata, never content
    forward_metadata: Optional[dict[str, Any]] = None  # forwarding source, not proof of authorship
    formatted: bool = False
    full_text_complete: Optional[bool] = None
    parent_text_requested: bool = False
    parent_sender_id: Optional[int] = None


@dataclass
class ActionPlan:
    message_id: int
    action: str              # reply | react | notify_owner | ignore | remember | remember_entity | delegate
    text: str = ""
    emoji: str = ""
    reason: str = ""
    note: str = ""
    chat_id: str = ""
    delegated: bool = False  # reply text came from the delegate composer
    want: str = ""           # yes | no | "" — does the agent want to answer
    depth: str = ""          # quick | deep | "" — how deep the answer should go
    entity: str = ""         # remember_entity: name of the third-party entity
    referent: str = ""       # who/what the message is ABOUT (not its addressee)
    addressed_to: str = ""   # self | group | other | unclear
    addressed_to_entity: str = ""  # optional name/handle for other
    self_is_addressee: str = ""    # yes | no | unclear (orthogonal for multi-addressee)
    self_is_referent: str = ""     # yes | no | unclear
    address_confidence: Optional[float] = None
    context_sufficient: Optional[float] = None
    inner_thought: str = ""  # a possible contribution the agent formed privately
    motivation: str = ""     # why she wants to express or withhold that thought
    memory_kind: str = ""    # sender | entity | "" (optional side effect)


@dataclass
class GateVerdict:
    addressed_ok: bool
    proactive_ok: bool
    addressed_reason: str = ""
    proactive_reason: str = ""


@dataclass(frozen=True)
class ActionDelivery:
    message_id: int
    action: str
    status: Literal["acknowledged", "applied", "deferred", "failed", "terminal", "already_done", "ignored"]
    addressed: bool = False
    effect_applied: bool = False
    budget_already_charged: bool = False


@dataclass(frozen=True)
class DeliveryResult:
    actions: tuple[ActionDelivery, ...]
    reset_chat_day: bool = False

    @property
    def acted(self) -> int:
        return sum(a.effect_applied and a.action in {"reply", "react"} for a in self.actions)

    @property
    def applied_side_effects(self) -> int:
        return sum(a.effect_applied and a.action not in {"reply", "react"} for a in self.actions)

    @property
    def delivery_failed_ids(self) -> set[int]:
        return {a.message_id for a in self.actions if a.status == "failed"}
