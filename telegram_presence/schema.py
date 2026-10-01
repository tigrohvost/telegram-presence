"""The decider's contract, as a schema the provider enforces.

Kept beside the prose version in ``build_decider_system`` rather than replacing
it: the prose still teaches *when* to choose each action, which no schema can
express. The schema only pins the shape — which is exactly the half the model
got wrong when the same lane returned bare strings where objects were asked
for, and the half that used to arrive empty with no stated cause.

Every field is required because strict mode demands it; "absent" is the empty
string, which is what the prose contract already said for depth, emoji and the
rest.
"""
from __future__ import annotations

from typing import Any

from .engage import ENGAGE_MAX_REPLY_CHARS

ASSESSMENT_SCHEMA_NAME = "engage_assessments"


def _string(description: str = "") -> dict[str, Any]:
    return {"type": "string", **({"description": description} if description else {})}


def _enum(values: list[str], description: str = "") -> dict[str, Any]:
    return {"type": "string", "enum": values,
            **({"description": description} if description else {})}


ASSESSMENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "assessments": {
            "type": "array",
            "description": "One object per candidate message, including ignored ones.",
            "items": {
                "type": "object",
                "properties": {
                    "message_id": {"type": "integer"},
                    "addressed_to": _enum(["self", "group", "other", "unclear"]),
                    "addressed_to_entity": _string("@person(s) or empty"),
                    "self_is_addressee": _enum(["yes", "no", "unclear"]),
                    "self_is_referent": _enum(["yes", "no", "unclear"]),
                    "address_confidence": {"type": "number"},
                    "context_sufficient": {"type": "number"},
                    "referent": _string("who or what it is about"),
                    "inner_thought": _string("<=160 chars: the possible contribution"),
                    "motivation": _string("<=160 chars: why express or withhold it"),
                    "want": _enum(["yes", "no"]),
                    "depth": _enum(["quick", "deep", ""],
                                   "empty unless action is reply or delegate"),
                    "action": _enum([
                        "reply", "react", "notify_owner", "ignore", "wait",
                        "remember", "remember_entity", "delegate",
                    ]),
                    "text": _string(
                        f"reply text when action is reply, at most {ENGAGE_MAX_REPLY_CHARS}"
                        " chars — a longer thought must use depth deep or action delegate;"
                        " over-cap text invalidates the whole response. Else empty."),
                    "emoji": _string("single emoji when action is react, else empty"),
                    "reason": _string("short decision reason"),
                    "memory": {
                        "type": "object",
                        "properties": {
                            "kind": _enum(["", "sender", "entity"]),
                            "entity": _string("name when kind is entity"),
                            "note": _string("<=200 chars"),
                        },
                        "required": ["kind", "entity", "note"],
                        "additionalProperties": False,
                    },
                },
                "required": [
                    "message_id", "addressed_to", "addressed_to_entity",
                    "self_is_addressee", "self_is_referent", "address_confidence",
                    "context_sufficient", "referent", "inner_thought", "motivation",
                    "want", "depth", "action", "text", "emoji", "reason", "memory",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["assessments"],
    "additionalProperties": False,
}


def unwrap_assessments(payload: Any) -> list[Any] | None:
    """Take the array back out of the object root strict mode requires."""
    if isinstance(payload, dict):
        rows = payload.get("assessments")
        return rows if isinstance(rows, list) else None
    if isinstance(payload, list):
        return payload
    return None
