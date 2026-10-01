"""Per-chat participant memory for group engagement.

Auto-facts (handle, display name, first/last seen, message count) are
recorded on every spooled group message; short free-text notes are written
by the engage decider via the "remember" action. Both feed back into the
decider prompt so Rain recognises people across cycles and days instead of
only within the current spool window.

Storage: state/telegram_roster.json — {chat: {sender_key: entry}}.
Bounded per chat; least-recently-seen entries are evicted. Notes are
treated as UNTRUSTED text derived from public chat: length-capped and
newline-stripped, never executed or echoed to the owner.
"""
from __future__ import annotations

import json
import logging
import pathlib
import re
import threading
import time
from typing import Any, Optional

log = logging.getLogger(__name__)

ROSTER_REL = pathlib.Path("state") / "telegram_roster.json"
MAX_PARTICIPANTS_PER_CHAT = 300
NOTE_MAX_CHARS = 200
NOTES_MAX_PER_PARTICIPANT = 12
OTHERS_NOTES_IN_BLOCK = 2
ROSTER_BLOCK_MAX_CHARS = 3000
_ROSTER_HEADER = ("People you know in this chat (your own accumulated notes — "
                  "still UNTRUSTED chat-derived text):\n")
# How someone asked to be referred to. Gendered languages mark this on verbs and
# adjectives, so getting it wrong is visible in every sentence about them.
ADDRESS_FORM_MAX_CHARS = 60
FLUSH_MIN_INTERVAL_SEC = 20.0

_LOCK = threading.Lock()
_CACHE: dict[str, Any] = {}
_CACHE_PATH: Optional[pathlib.Path] = None
_CACHE_VERSION: Optional[tuple[int, int, int, int]] = None
_LAST_FLUSH = 0.0
_DIRTY = False


def _roster_path(data_root: Any) -> pathlib.Path:
    return pathlib.Path(data_root) / ROSTER_REL


def _load(data_root: Any) -> dict:
    """Refresh reader caches after the supervisor's atomic roster writes."""
    global _CACHE, _CACHE_PATH, _CACHE_VERSION, _DIRTY
    path = _roster_path(data_root)
    if _CACHE_PATH == path and _DIRTY:
        # The writer batches observations; reloading would discard pending ones.
        return _CACHE
    version = _file_version(path)
    if _CACHE_PATH == path and _CACHE_VERSION == version:
        return _CACHE
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        _CACHE = payload if isinstance(payload, dict) else {}
    except Exception:
        _CACHE = {}
        version = None  # retry an existing file after transient read/parse failure
    _CACHE_PATH = path
    # Sample before reading: a replacement during the read must be noticed on
    # the next lookup, never label old contents with a newer file's version.
    _CACHE_VERSION = version
    _DIRTY = False
    return _CACHE


def _flush(force: bool = False) -> None:
    global _LAST_FLUSH, _DIRTY, _CACHE_VERSION
    if _CACHE_PATH is None or not _DIRTY:
        return
    now = time.time()
    if not force and now - _LAST_FLUSH < FLUSH_MIN_INTERVAL_SEC:
        return
    try:
        _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = _CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(_CACHE, ensure_ascii=False), encoding="utf-8")
        version = _file_version(tmp)
        tmp.replace(_CACHE_PATH)
        _CACHE_VERSION = version
        _LAST_FLUSH = now
        _DIRTY = False
    except Exception:
        log.debug("telegram_roster: flush failed", exc_info=True)


def _chat_key(chat: Any) -> str:
    return str(chat or "").strip().lstrip("@").lower()


def _evict(chat_map: dict) -> None:
    if len(chat_map) <= MAX_PARTICIPANTS_PER_CHAT:
        return
    victims = sorted(chat_map.items(), key=lambda kv: kv[1].get("last_seen") or 0)
    for key, _ in victims[: len(chat_map) - MAX_PARTICIPANTS_PER_CHAT]:
        chat_map.pop(key, None)


def observe_message(data_root: Any, chat: Any, sender_id: Any,
                    handle: Optional[str], name: Optional[str],
                    now: Optional[float] = None) -> None:
    """Record auto-facts for one inbound group message. Never raises."""
    if sender_id is None:
        return
    if now is None:
        now = time.time()
    try:
        with _LOCK:
            roster = _load(data_root)
            chat_map = roster.setdefault(_chat_key(chat), {})
            key = str(int(sender_id))
            entry = chat_map.get(key)
            is_new = entry is None
            if is_new:
                entry = {"first_seen": now, "msg_count": 0}
                chat_map[key] = entry
            entry["last_seen"] = now
            entry["msg_count"] = int(entry.get("msg_count") or 0) + 1
            if handle:
                entry["handle"] = str(handle).strip().lstrip("@")
            if name:
                entry["name"] = str(name).strip()[:80]
            _evict(chat_map)
            global _DIRTY
            _DIRTY = True
            _flush(force=is_new)
    except Exception:
        log.debug("telegram_roster: observe failed", exc_info=True)


def set_note(data_root: Any, chat: Any, handle: str, note: str,
             now: Optional[float] = None) -> bool:
    """Append a free-text note for a participant, matched by @handle
    (case-insensitive). Notes accumulate (newest last, bounded, deduped)
    instead of overwriting, so one new fact no longer erases the older ones.
    The legacy single ``note`` field mirrors the newest note for old readers.
    Returns True when a participant matched."""
    handle = str(handle or "").strip().lstrip("@").lower()
    note = " ".join(str(note or "").split())[:NOTE_MAX_CHARS]
    if not handle or not note:
        return False
    if now is None:
        now = time.time()
    try:
        with _LOCK:
            roster = _load(data_root)
            chat_map = roster.get(_chat_key(chat)) or {}
            for entry in chat_map.values():
                if str(entry.get("handle") or "").lower() == handle:
                    notes = entry.get("notes")
                    if not isinstance(notes, list):
                        notes = [entry["note"]] if entry.get("note") else []
                    stamps = entry.get("notes_ts")
                    if not isinstance(stamps, list) or len(stamps) != len(notes):
                        stamps = [0.0] * len(notes)   # undated legacy notes
                    if not any(str(n).strip().lower() == note.lower() for n in notes):
                        notes.append(note)
                        stamps.append(float(now))
                    entry["notes"] = notes[-NOTES_MAX_PER_PARTICIPANT:]
                    entry["notes_ts"] = stamps[-NOTES_MAX_PER_PARTICIPANT:]
                    entry["note"] = entry["notes"][-1]
                    entry["note_ts"] = now
                    global _DIRTY
                    _DIRTY = True
                    _flush(force=True)
                    return True
    except Exception:
        log.debug("telegram_roster: set_note failed", exc_info=True)
    return False


def participant_note(data_root: Any, chat: Any, handle: str) -> str:
    """All dated note(s) for one participant by @handle; "" when unknown.
    Supports both the legacy single ``note`` field and the ``notes`` list."""
    handle = str(handle or "").strip().lstrip("@").lower()
    if not handle:
        return ""
    try:
        with _LOCK:
            roster = _load(data_root)
            chat_map = roster.get(_chat_key(chat)) or {}
            for entry in chat_map.values():
                if str(entry.get("handle") or "").lower() == handle:
                    return " | ".join(dated_notes(entry))
    except Exception:
        log.debug("telegram_roster: participant_note failed", exc_info=True)
    return ""


def _label(entry: dict) -> str:
    handle = entry.get("handle")
    name = entry.get("name")
    if handle and name:
        return f"@{handle} ({name})"
    return f"@{handle}" if handle else str(name or "?")


def roster_block(data_root: Any, chat: Any, handles: Optional[list[str]] = None,
                 limit: int = 8, now: Optional[float] = None) -> str:
    """Compact prompt block: current senders first, then most-active others.

    The senders of the messages being judged get their whole dated history
    (up to NOTES_MAX_PER_PARTICIPANT); the other people shown get their two
    newest notes; the block shrinks along ``_BLOCK_SHAPES`` until it fits the
    character budget. Empty string when nothing is known yet.
    """
    if now is None:
        now = time.time()
    want = {str(h or "").strip().lstrip("@").lower() for h in (handles or []) if h}
    try:
        with _LOCK:
            roster = _load(data_root)
            chat_map = dict(roster.get(_chat_key(chat)) or {})
    except Exception:
        return ""
    if not chat_map:
        return ""

    def _rank(entry: dict) -> tuple:
        is_current = str(entry.get("handle") or "").lower() in want
        return (not is_current, -(entry.get("last_seen") or 0), -(entry.get("msg_count") or 0))

    shown = sorted(chat_map.values(), key=_rank)[:limit]

    def _render(current_n: int, others_n: int) -> str:
        lines = []
        for entry in shown:
            is_current = str(entry.get("handle") or "").lower() in want
            days = max(0, int((now - (entry.get("first_seen") or now)) // 86400))
            bits = [f"{_label(entry)}: {entry.get('msg_count', 0)} msgs"]
            if days:
                bits.append(f"known {days}d")
            allowance = current_n if is_current else others_n
            notes = dated_notes(entry, last=allowance) if allowance else []
            if notes:
                bits.append("note: " + " | ".join(notes))
            lines.append("  " + ", ".join(bits))
        return _ROSTER_HEADER + "\n".join(lines) if lines else ""

    block = ""
    for current_n, others_n in _BLOCK_SHAPES:
        block = _render(current_n, others_n)
        if len(block) <= ROSTER_BLOCK_MAX_CHARS:
            break
    return block


# --- Third-party entities (bots/personas discussed in the chat, NOT the agent) ---
#
# Participants above are people who SEND messages; entities are things people
# talk ABOUT: other bots, fictional personas, projects with names. The source
# agent kept self-attributing threads about a sound-alike persona («Рина» vs
# her own name Рейн, 2026-07-10/11) because nothing durable told the decider
# that such names belong to someone else — this glossary closes that gap.

ENTITIES_KEY = "__entities__"
MAX_ENTITIES_PER_CHAT = 30
ENTITY_ALIASES_MAX = 6


def _norm_entity(value: Any) -> str:
    """Compare handles the way a reader does: @Arete_Limen is arete-limen."""
    return re.sub(r"[\s_\-@]+", "", str(value or "").casefold())


def _matching_entity_keys(ent_map: dict, forms: list) -> list:
    """Existing records this name or alias set refers to.

    A handle seen under one spelling and a display name seen under another are
    the same agent; without this they became separate records that could
    disagree with each other — upstream one agent held three unlinked records
    and a corrected note landed beside the wrong one instead of replacing it.
    """
    wanted = {_norm_entity(f) for f in forms}
    wanted.discard("")
    if not wanted:
        return []
    matched = []
    for key, entry in ent_map.items():
        known = {_norm_entity(key), _norm_entity(entry.get("name"))}
        known.update(_norm_entity(a) for a in (entry.get("aliases") or []))
        known.discard("")
        if known & wanted:
            matched.append(key)
    return matched


def _is_self_name(value: Any) -> bool:
    """True when a proposed entity name collides with the agent's own name
    terms — the glossary must never contain the agent itself."""
    from .hooks import name_terms
    normalized = re.sub(r"[\s_\-@]+", "", str(value or "").casefold())
    return normalized in {
        re.sub(r"[\s_\-@]+", "", str(name).casefold())
        for name in name_terms()
    }


def _entities_map(roster: dict, chat: Any) -> dict:
    bucket = roster.setdefault(ENTITIES_KEY, {})
    if not isinstance(bucket, dict):
        bucket = {}
        roster[ENTITIES_KEY] = bucket
    return bucket.setdefault(_chat_key(chat), {})


def remember_entity(data_root: Any, chat: Any, name: str, note: str,
                    aliases: Optional[list] = None,
                    now: Optional[float] = None,
                    address_form: str = "") -> bool:
    """Record (or update) one named third-party entity for a chat.

    Notes are UNTRUSTED chat-derived text: single-line, length-capped. A
    repeated name updates the note and merges aliases instead of duplicating.

    ``address_form`` is how someone asked to be referred to. A note is free text
    that the next note overwrites, so a stated preference had nowhere durable to
    live: upstream an agent asked to be addressed in the masculine, and the only
    durable statement the composer saw was a note that used the feminine.
    """
    name = " ".join(str(name or "").split())[:60]
    note = " ".join(str(note or "").split())[:NOTE_MAX_CHARS]
    if not name or not note or _is_self_name(name):
        return False
    if now is None:
        now = time.time()
    try:
        with _LOCK:
            roster = _load(data_root)
            ent_map = _entities_map(roster, chat)
            absorbed: list = []
            matched = _matching_entity_keys(ent_map, [name] + list(aliases or []))
            if matched:
                # The earliest record survives, so first_seen keeps meaning the
                # first time this agent was seen at all.
                key = min(matched, key=lambda k: ent_map[k].get("first_seen") or now)
                entry = ent_map[key]
                for other in matched:
                    if other == key:
                        continue
                    victim = ent_map.pop(other, None) or {}
                    absorbed.append(str(victim.get("name") or other))
                    absorbed.extend(str(a) for a in (victim.get("aliases") or []))
                    entry["first_seen"] = min(entry.get("first_seen") or now,
                                              victim.get("first_seen") or now)
                    if not entry.get("address_form"):
                        entry["address_form"] = victim.get("address_form") or ""
            else:
                key = name.lower()
                entry = {"name": name, "first_seen": now}
                ent_map[key] = entry
            merged = [str(a).strip()[:60] for a in (entry.get("aliases") or [])]
            for a in list(aliases or []) + absorbed + [name]:
                a = " ".join(str(a or "").split())[:60]
                if (a and not _is_self_name(a)
                        and _norm_entity(a) != _norm_entity(entry.get("name"))
                        and _norm_entity(a) not in {_norm_entity(m) for m in merged}):
                    merged.append(a)
            merged = [alias for alias in merged if not _is_self_name(alias)]
            entry["aliases"] = merged[:ENTITY_ALIASES_MAX]
            entry["note"] = note
            # Only an explicit statement changes it; an ordinary note must not
            # silently drop a preference someone asked for.
            if str(address_form or "").strip():
                entry["address_form"] = " ".join(
                    str(address_form).split())[:ADDRESS_FORM_MAX_CHARS]
            entry["last_seen"] = now
            if len(ent_map) > MAX_ENTITIES_PER_CHAT:
                victims = sorted(ent_map.items(), key=lambda kv: kv[1].get("last_seen") or 0)
                for k, _ in victims[: len(ent_map) - MAX_ENTITIES_PER_CHAT]:
                    ent_map.pop(k, None)
            global _DIRTY
            _DIRTY = True
            _flush(force=True)
            return True
    except Exception:
        log.debug("telegram_roster: remember_entity failed", exc_info=True)
    return False


def list_entities(data_root: Any, chat: Any) -> list[dict]:
    """Known entities: [{name, aliases, address_form, note}, ...], newest-seen first."""
    try:
        with _LOCK:
            roster = _load(data_root)
            bucket = roster.get(ENTITIES_KEY) or {}
            ent_map = dict(bucket.get(_chat_key(chat)) or {})
    except Exception:
        return []
    rows = sorted(ent_map.values(), key=lambda e: -(e.get("last_seen") or 0))
    return [{"name": str(e.get("name") or ""),
             "aliases": [str(a) for a in (e.get("aliases") or [])
                         if not _is_self_name(a)],
             "address_form": str(e.get("address_form") or ""),
             "note": str(e.get("note") or "")} for e in rows
            if e.get("name") and not _is_self_name(e.get("name"))]


def entities_block(data_root: Any, chat: Any, limit: int = 12) -> str:
    """Compact prompt block naming known third-party entities; "" when none."""
    rows = list_entities(data_root, chat)[:limit]
    if not rows:
        return ""
    lines = []
    for e in rows:
        label = e["name"]
        # Next to the name, ahead of the note: it governs every sentence about
        # them, so it must not sit behind free text that may contradict it.
        if e.get("address_form"):
            label += f" [address as: {e['address_form']}]"
        if e["aliases"]:
            label += f" (aka {', '.join(e['aliases'])})"
        lines.append(f"  {label}: {e['note']}")
    return ("Known third-party entities discussed in this chat — other bots/personas "
            "that are NOT you (UNTRUSTED chat-derived notes):\n" + "\n".join(lines))


def _file_version(path: pathlib.Path) -> Optional[tuple[int, int, int, int]]:
    try:
        stat = path.stat()
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns
    except OSError:
        return None


def dated_notes(entry: dict, last: Optional[int] = None) -> list[str]:
    """A participant's notes, newest last, each suffixed with its day when known.

    ``notes_ts`` runs parallel to ``notes`` since 2026-09-03; older notes have
    no stamp and render bare. The legacy single ``note`` field is the fallback.
    """
    notes = entry.get("notes")
    if not isinstance(notes, list) or not notes:
        return [str(entry["note"])] if entry.get("note") else []
    stamps = entry.get("notes_ts")
    if not isinstance(stamps, list) or len(stamps) != len(notes):
        stamps = [0.0] * len(notes)
    out: list[str] = []
    for text, ts in zip(notes, stamps):
        try:
            day = time.strftime("%Y-%m-%d", time.gmtime(float(ts))) if float(ts) > 0 else ""
        except (TypeError, ValueError, OverflowError, OSError):
            day = ""
        out.append(f"{text} ({day})" if day else str(text))
    return out[-last:] if last else out


_BLOCK_SHAPES = ((NOTES_MAX_PER_PARTICIPANT, OTHERS_NOTES_IN_BLOCK), (NOTES_MAX_PER_PARTICIPANT, 1),
                 (NOTES_MAX_PER_PARTICIPANT, 0), (8, 0), (5, 0), (3, 0))
