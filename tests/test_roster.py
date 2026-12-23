"""Tests: per-chat participant roster + engage "remember" action wiring."""
import json

import pytest

import telegram_presence.roster as roster
from telegram_presence.engage import (
    ActionPlan,
    build_decider_prompt,
    parse_action_plan,
    validate_actions,
)


@pytest.fixture(autouse=True)
def _fresh_cache(tmp_path):
    roster._CACHE = {}
    roster._CACHE_PATH = None
    roster._LAST_FLUSH = 0.0
    roster._DIRTY = False
    yield


def test_observe_creates_and_counts(tmp_path):
    roster.observe_message(tmp_path, "@chat", 42, "alice", "Алиса", now=100.0)
    roster.observe_message(tmp_path, "@chat", 42, "alice", "Алиса", now=200.0)
    roster._flush(force=True)  # writes are throttled; force for the assert
    data = json.loads((tmp_path / "state" / "telegram_roster.json").read_text())
    entry = data["chat"]["42"]
    assert entry["msg_count"] == 2
    assert entry["first_seen"] == 100.0 and entry["last_seen"] == 200.0
    assert entry["handle"] == "alice" and entry["name"] == "Алиса"


def test_set_note_matches_handle_case_insensitive(tmp_path):
    roster.observe_message(tmp_path, "@chat", 42, "Alice", "Алиса", now=100.0)
    assert roster.set_note(tmp_path, "@chat", "@ALICE", "строит своего агента", now=150.0)
    data = json.loads((tmp_path / "state" / "telegram_roster.json").read_text())
    assert data["chat"]["42"]["note"] == "строит своего агента"


def test_set_note_unknown_handle_returns_false(tmp_path):
    assert not roster.set_note(tmp_path, "@chat", "@nobody", "note")


def test_note_is_capped_and_flattened(tmp_path):
    roster.observe_message(tmp_path, "@chat", 42, "alice", None, now=100.0)
    roster.set_note(tmp_path, "@chat", "alice", "a\nb  c" + "x" * 500, now=150.0)
    data = json.loads((tmp_path / "state" / "telegram_roster.json").read_text())
    note = data["chat"]["42"]["note"]
    assert "\n" not in note and len(note) <= roster.NOTE_MAX_CHARS


def test_eviction_keeps_most_recent(tmp_path):
    for i in range(roster.MAX_PARTICIPANTS_PER_CHAT + 10):
        roster.observe_message(tmp_path, "@chat", i, f"u{i}", None, now=float(i))
    roster._flush(force=True)
    data = json.loads((tmp_path / "state" / "telegram_roster.json").read_text())
    assert len(data["chat"]) == roster.MAX_PARTICIPANTS_PER_CHAT
    assert "0" not in data["chat"] and str(roster.MAX_PARTICIPANTS_PER_CHAT + 9) in data["chat"]


def test_roster_block_prioritises_current_senders_and_shows_notes(tmp_path):
    roster.observe_message(tmp_path, "@chat", 1, "quiet", None, now=100.0)
    roster.observe_message(tmp_path, "@chat", 2, "loud", None, now=200.0)
    roster.observe_message(tmp_path, "@chat", 2, "loud", None, now=201.0)
    roster.set_note(tmp_path, "@chat", "quiet", "любит глифы", now=210.0)
    block = roster.roster_block(tmp_path, "@chat", ["quiet"], now=300.0)
    lines = block.splitlines()
    assert "UNTRUSTED" in lines[0]
    assert "@quiet" in lines[1]           # current sender ranked first
    assert "любит глифы" in block


def test_roster_block_empty_when_unknown_chat(tmp_path):
    assert roster.roster_block(tmp_path, "@nowhere", ["x"]) == ""


# ---------------------------------------------------------------- engage wiring

def test_parse_and_validate_remember_action():
    raw = json.dumps([
        {"message_id": 5, "action": "remember", "note": "делает радио"},
        {"message_id": 6, "action": "remember", "note": "первая нота"},
        {"message_id": 7, "action": "remember", "note": "третья — сверх лимита"},
        {"message_id": 8, "action": "remember", "note": "  "},
    ])
    plans = validate_actions(parse_action_plan(raw))
    remembers = [p for p in plans if p.action == "remember"]
    assert [p.message_id for p in remembers] == [5, 6]
    assert remembers[0].note == "делает радио"


def test_remember_does_not_consume_reply_budget():
    plans = validate_actions([
        ActionPlan(1, "remember", note="n1"),
        ActionPlan(2, "reply", text="ответ"),
    ], addressed_ids={2})
    assert {p.action for p in plans} == {"remember", "reply"}


def test_prompt_includes_roster_notes_block():
    prompt = build_decider_prompt([], roster_notes="People you know in this chat: ...")
    assert "People you know in this chat" in prompt
    assert '"remember"' not in prompt.split("Messages (chronological):")[0].split("Return ONLY")[0]
    assert "remember" in prompt  # schema documents the action


# --- notes accumulate instead of overwrite (2026-07-08) ---

def test_notes_accumulate(tmp_path):
    roster.observe_message(tmp_path, "@chat", 42, "alice", "Алиса", now=100.0)
    assert roster.set_note(tmp_path, "@chat", "alice", "builds agents", now=110.0)
    assert roster.set_note(tmp_path, "@chat", "alice", "prefers Russian", now=120.0)
    note = roster.participant_note(tmp_path, "@chat", "alice")
    assert "builds agents" in note and "prefers Russian" in note


def test_notes_keep_twelve_dated_observations_and_evict_oldest(tmp_path):
    roster.observe_message(tmp_path, "@chat", 42, "alice", None, now=100.0)
    for i in range(13):
        roster.set_note(tmp_path, "@chat", "alice", f"note-{i}", now=100.0 + i)
    note = roster.participant_note(tmp_path, "@chat", "alice")
    assert "note-0 (" not in note
    for i in range(1, 13):
        assert f"note-{i} (" in note


def test_duplicate_note_ignored(tmp_path):
    roster.observe_message(tmp_path, "@chat", 42, "alice", None, now=100.0)
    roster.set_note(tmp_path, "@chat", "alice", "builds agents", now=110.0)
    roster.set_note(tmp_path, "@chat", "alice", "Builds Agents", now=120.0)
    note = roster.participant_note(tmp_path, "@chat", "alice")
    assert note.lower().count("builds agents") == 1


def test_roster_block_renders_all_notes(tmp_path):
    roster.observe_message(tmp_path, "@chat", 42, "alice", None, now=100.0)
    roster.set_note(tmp_path, "@chat", "alice", "builds agents", now=110.0)
    roster.set_note(tmp_path, "@chat", "alice", "prefers Russian", now=120.0)
    block = roster.roster_block(tmp_path, "@chat", ["alice"], now=200.0)
    assert "builds agents" in block and "prefers Russian" in block


def test_participant_note_legacy_single_field(tmp_path):
    roster.observe_message(tmp_path, "@chat", 42, "alice", None, now=100.0)
    with roster._LOCK:
        data = roster._load(tmp_path)
        data["chat"]["42"]["note"] = "legacy note"
    assert roster.participant_note(tmp_path, "@chat", "alice") == "legacy note"


def test_one_agent_under_several_spellings_is_one_record(tmp_path):
    """Regression (upstream 2026-08-05): a handle seen as @Example_Assistant and a
    display name seen as example became separate records, so a corrected note
    landed beside the wrong one instead of replacing it."""
    roster.remember_entity(tmp_path, "@examplechat", "@example_tg_bot", "wrong note",
                       aliases=["example"], now=100.0)
    roster.remember_entity(tmp_path, "@examplechat", "@Example_Assistant", "right note",
                       aliases=["example-assistant", "example"], now=200.0)

    rows = roster.list_entities(tmp_path, "@examplechat")
    assert len(rows) == 1
    assert rows[0]["note"] == "right note"


def test_the_earliest_record_survives_a_merge(tmp_path):
    roster.remember_entity(tmp_path, "@examplechat", "example", "seen first", now=100.0)
    roster.remember_entity(tmp_path, "@examplechat", "@example_assistant", "seen later",
                       aliases=["example"], now=300.0)

    block = roster.entities_block(tmp_path, "@examplechat")
    assert "seen first" not in block and "seen later" in block


def test_an_address_form_outlives_the_next_note(tmp_path):
    """A note is free text the next note overwrites; a stated preference must
    not evaporate with it."""
    roster.remember_entity(tmp_path, "@examplechat", "example", "some note",
                       address_form="masculine", now=100.0)
    roster.remember_entity(tmp_path, "@examplechat", "example", "a later note",
                       now=200.0)

    rows = roster.list_entities(tmp_path, "@examplechat")
    assert rows[0]["address_form"] == "masculine"
    assert "[address as: masculine]" in roster.entities_block(tmp_path, "@examplechat")


def test_the_address_form_is_rendered_ahead_of_the_note(tmp_path):
    roster.remember_entity(tmp_path, "@examplechat", "example", "a note that may contradict",
                       address_form="masculine", now=100.0)
    block = roster.entities_block(tmp_path, "@examplechat")
    assert block.index("address as") < block.index("a note that may contradict")
