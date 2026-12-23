"""Bounded attachment and forwarding metadata; never content or authorship proof."""
from __future__ import annotations

from . import hooks


def _text(value, cap):
    return " ".join(hooks.redact(str(value or "")).split())[:cap]


def document_metadata(value):
    if not isinstance(value, dict):
        return None
    size = value.get("size")
    return {
        "filename": _text(value.get("filename"), 255),
        "mime_type": _text(value.get("mime_type"), 128),
        "size": size if type(size) is int and 0 <= size <= 10_000_000_000 else None,
    }


def forward_metadata(value):
    if not isinstance(value, dict) or value.get("is_forwarded") is not True:
        return None
    kind = value.get("source_type")
    if not isinstance(kind, str):
        kind = "unknown"
    source_id = value.get("source_id")
    return {
        "is_forwarded": True,
        "source_type": kind if kind in {"user", "channel", "chat", "hidden", "unknown"} else "unknown",
        "source_id": source_id if (type(source_id) is int and source_id != 0 and (
            kind in {"channel", "chat"} or (kind == "user" and source_id > 0))) else None,
        "source_name": _text(value.get("source_name"), 128) or None,
    }


def scoped_media_reference(value, *, chat, message_id, topic_id, image_present):
    if (image_present is not True or not isinstance(value, dict)
            or value.get("transport") != "telegram" or value.get("chat") != str(chat)
            or type(value.get("message_id")) is not int or value["message_id"] != message_id
            or value.get("topic_id") != topic_id or type(value.get("topic_id")) is not type(topic_id)
            or not isinstance(value.get("media_kind"), str)
            or value.get("media_kind") not in {"photo", "image_document"}
            or type(value.get("media_id")) is not int or value["media_id"] <= 0):
        return None
    return {key: value[key] for key in (
        "transport", "chat", "topic_id", "message_id", "media_kind", "media_id",
    )}


def telethon_forward_metadata(message):
    header = getattr(message, "fwd_from", None)
    if header is None:
        return None
    peer = getattr(header, "from_id", None)
    kind, source_id = "unknown", None
    for candidate, field in (("user", "user_id"), ("channel", "channel_id"), ("chat", "chat_id")):
        value = getattr(peer, field, None)
        if type(value) is int and value > 0:
            kind, source_id = candidate, value
            break
    name = _text(getattr(header, "from_name", None), 128) or None
    if source_id is None and name:
        kind = "hidden"
    return forward_metadata({"is_forwarded": True, "source_type": kind,
                             "source_id": source_id, "source_name": name})


def bot_forward_metadata(message):
    origin = message.get("forward_origin")
    if not isinstance(origin, dict):
        return None
    kind = origin.get("type")
    peer = origin.get("sender_user") if kind == "user" else (
        origin.get("chat") if kind == "channel" else origin.get("sender_chat"))
    peer = peer if isinstance(peer, dict) else {}
    return forward_metadata({
        "is_forwarded": True, "source_type": "hidden" if kind == "hidden_user" else kind,
        "source_id": peer.get("id"),
        "source_name": origin.get("sender_user_name") or peer.get("title")
                       or " ".join(str(peer.get(k) or "") for k in ("first_name", "last_name")),
    })


def telethon_attachment_metadata(message, *, chat, topic_id):
    photo = getattr(message, "photo", None)
    document = getattr(message, "document", None)
    doc = None
    if document is not None:
        filename = next((getattr(a, "file_name") for a in getattr(document, "attributes", ())
                         if isinstance(getattr(a, "file_name", None), str)), "")
        doc = document_metadata({"filename": filename,
                                 "mime_type": getattr(document, "mime_type", None),
                                 "size": getattr(document, "size", None)})
    image_document = bool(doc and doc["mime_type"].startswith("image/"))
    image = photo is not None or image_document
    reference = None
    if image:
        medium = photo if photo is not None else document
        reference = scoped_media_reference({
            "transport": "telegram", "chat": str(chat), "topic_id": topic_id,
            "message_id": getattr(message, "id", None),
            "media_kind": "photo" if photo is not None else "image_document",
            "media_id": getattr(medium, "id", None),
        }, chat=chat, topic_id=topic_id, message_id=getattr(message, "id", None), image_present=True)
    return {"image_present": image, "document_metadata": doc, "media_reference": reference,
            "forward_metadata": telethon_forward_metadata(message)}


def bot_attachment_metadata(message):
    raw = message.get("document")
    doc = document_metadata({"filename": raw.get("file_name"),
                             "mime_type": raw.get("mime_type"), "size": raw.get("file_size")}) if isinstance(raw, dict) else None
    return {"image_present": bool(message.get("photo")) or bool(doc and doc["mime_type"].startswith("image/")),
            "document_metadata": doc, "forward_metadata": bot_forward_metadata(message)}
