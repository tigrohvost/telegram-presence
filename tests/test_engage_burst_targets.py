"""A continuation must not make the next participant part of the same turn."""
import json

import pytest

from telegram_presence import engage as te


def _packet(*texts, parent=None):
    packet = {"status": "ok", "matches": [], "recent": []}
    for mid, text in enumerate(texts, 10):
        terms = ["reply_to_me"] if parent else []
        if "@rain" in text.lower():
            terms.append("@rain")
        if text.startswith("Рейн"):
            terms.append("Рейн")
        packet["matches" if terms else "recent"].append({
            "message_id": mid, "sender_id": 5, "snippet": text, "ts": 100 + mid,
            "matched_terms": terms, "reply_to_msg_id": parent, "spool_seq": mid,
        })
    return te.candidates_from_packet(packet, chat="@group")


@pytest.mark.parametrize("first,last,anchor", [
    ("@rain question", "@alice next", 10),
    ("@alice question", "@rain next", 11),
    ("@alice question", "@bob next", 11),
    ("Рейн, вопрос", "@bob next", 10),
    ("@rain @alice question", "@rain @bob next", 10),
])
def test_neutral_followup_cannot_bridge_recipients(first, last, anchor):
    groups = te.coalesce_candidates(_packet(first, "more detail", last))
    assert [c.message_id for c in groups] == [anchor, 12]
    assert groups[0].merged_message_ids == (10, 11)
    assert groups[0].spool_seq == 11 and groups[1].spool_seq == 12
    assert groups[0].snippet == first + " ⏎ more detail"
    assert groups[1].snippet == last and not groups[1].merged_message_ids
    if first.startswith("Рейн"):
        assert groups[0].addressed_kind == "name_only"
    rows = [json.loads(line) for line in te.build_decider_prompt(groups).splitlines()
            if line.startswith('{"message_id":')]
    assert [r["message_id"] for r in rows] == [anchor, 12]
    assert rows[0]["also_covers_message_ids"] == [11 if anchor == 10 else 10]
    assert not rows[1].get("also_covers_message_ids")


def test_same_parent_does_not_hide_changed_handles():
    rows = _packet("@alice hello", "@bob hi", parent=7)
    assert te.coalesce_candidates(rows) == rows


def test_retained_plain_text_can_disambiguate_identical_previews():
    rows = _packet("details", "details", parent=7)
    for row, handle in zip(rows, ("@alice", "@bob")):
        row.truncated = True
        row.full_text = row.snippet + " for " + handle
    assert te.coalesce_candidates(rows) == rows


def test_injected_candidates_without_precomputed_handles():
    rows = [te.Candidate(i, False, text, sender_id=5)
            for i, text in enumerate(("@alice hi", "@bob hello"), 10)]
    assert te.coalesce_candidates(rows) == rows


def test_target_survives_multiple_neutral_rows_and_resets_on_split():
    rows = _packet("start", "@alice", "one", "two", "@bob", "three", "@BOB")
    groups = te.coalesce_candidates(rows, max_join=8)
    assert [c.merged_message_ids for c in groups] == [(10, 11, 12, 13), (14, 15, 16)]


def test_same_target_can_still_share_one_answer():
    rows = _packet("@rain hi", "one more thing", "@rain_ouroboros thanks")
    group, = te.coalesce_candidates(rows)
    assert group.message_id == 10 and group.merged_message_ids == (10, 11, 12)
    replies = _packet("@alice hi", "@ALICE thanks", parent=7)
    reply, = te.coalesce_candidates(replies)
    assert reply.reply_to_me and reply.reply_to_message_id == 7


def test_custom_self_aliases_and_foreign_handles_after_inbox_restart(tmp_path):
    from telegram_presence import GroupInbox, hooks

    hooks.configure(agent_name="Birch", name_terms=("@birch", "@birch_bot"))
    inbox = GroupInbox(tmp_path)
    texts = ("@birch hi", "extra", "@BIRCH_BOT thanks", "details", "@rain over to you")
    for mid, text in enumerate(texts, 1):
        assert inbox.add_message(chat="@group", message_id=mid, sender_id=12, text=text,
                                 reply_to_msg_id=None, self_id=17, now=100 + mid)
    packet = {"status": "ok", "recent": [], "matches": []}
    for row in GroupInbox(tmp_path).pending():
        packet["matches" if row["addressed"] else "recent"].append(row)
    groups = te.coalesce_candidates(te.candidates_from_packet(packet), max_join=8)
    assert [c.message_id for c in groups] == [1, 5]
    assert groups[0].merged_message_ids == (1, 2, 3, 4)
    assert groups[1].mentioned_handles == ("@rain",) and not groups[1].addressed
