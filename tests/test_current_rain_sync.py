"""Regression scenarios from Rain 4.15.59, using only synthetic chat data."""
import asyncio
import datetime
import io
import json
from types import SimpleNamespace as NS

import pytest

from telegram_presence import hooks
from telegram_presence import engage as te
from telegram_presence import roster
from telegram_presence.delegate import build_composer_messages, compose_delegate_reply, parse_delegate_result
from telegram_presence.group_delivery import GroupActionOutbox
from telegram_presence.group_events import sent_reply_rows
from telegram_presence.inbox import GroupInbox, drop_stale_reader_items
from telegram_presence.metadata import bot_forward_metadata, telethon_forward_metadata
from telegram_presence.schema import ASSESSMENT_SCHEMA
from telegram_presence.transports.telethon import TelethonTransport
from telegram_presence.transports.bot_api import BotApiTransport
from telegram_presence.thread import thread_for_delegate


def assessment(mid=1, action="reply", **extra):
    row = {"message_id": mid, "addressed_to": "self", "addressed_to_entity": "",
           "self_is_addressee": "yes", "self_is_referent": "unclear",
           "address_confidence": 0.9, "context_sufficient": 0.9,
           "referent": "a shared project", "inner_thought": "I can contribute.",
           "motivation": "A useful contribution.", "want": "yes", "depth": "quick",
           "action": action, "text": "a draft", "emoji": "", "reason": "test"}
    row.update(extra)
    return row


def run_cycle(root, packet, *, composer=None, history=(), state=None, now=1000.0):
    state = state if state is not None else {
        "telegram_engage_enabled": True, "autonomy_enabled": True,
        "owner_chat_id": 1, "telegram_mentions_chat": "@chat", "telegram_engage": {},
    }
    replies = []
    result = te.run_telegram_engage_cycle(
        drive_root=root, load_state=lambda: dict(state), save_state=state.update,
        fetch_candidates=lambda *_a, **_k: packet,
        fetch_history=lambda **_k: list(history),
        run_decider=lambda _p: json.dumps([assessment(action="delegate", depth="deep")]),
        compose_delegate=composer,
        do_reply=lambda *args: replies.append(args) or True,
        do_react=lambda *args: True, notify=lambda text: None, now=now,
    )
    return result, replies, state


def packet(**extra):
    row = {"message_id": 1, "sender_id": 7, "snippet": "@rain a question?",
           "matched_terms": ["@rain"], "topic_id": 88, "spool_seq": 1, "ts": 100.0}
    row.update(extra)
    return {"status": "ok", "max_seq": 1, "max_ts": 100.0, "matches": [row], "recent": []}


@pytest.mark.parametrize("value,expected", [
    ("normal text", {"status": "reply", "text": "normal text"}),
    ('{"status":"abstain","reason":"already answered"}', {"status": "abstain", "reason": "already answered"}),
    ({"status": "reply", "text": "a reply"}, {"status": "reply", "text": "a reply"}),
    ("", {"status": "error", "reason": "invalid_composer_result"}),
    ({"status": "abstain", "reason": ""}, {"status": "error", "reason": "invalid_composer_result"}),
    ('{"status":"abstain","status":"reply","reason":"x"}', {"status": "error", "reason": "invalid_composer_result"}),
])
def test_composer_outcomes_are_explicit(value, expected):
    assert parse_delegate_result(value) == expected


def test_rendered_reply_that_looks_like_wire_json_is_still_text():
    value = '{"status":"abstain","reason":"an example"}'
    assert parse_delegate_result(value, rendered=True) == {"status": "reply", "text": value}


def test_abstention_consumes_turn_without_publishing_fallback(tmp_path):
    result, replies, state = run_cycle(
        tmp_path, packet(), composer=lambda *_a, **_k: {"status": "abstain", "reason": "already sufficient"})
    assert replies == [] and result["packet_max_seq"] == 1
    _, replies, _ = run_cycle(tmp_path, packet(), state=state,
                              composer=lambda *_a, **_k: "must not be selected", now=1001.0)
    assert replies == []


@pytest.mark.parametrize("metadata", [
    {"image_present": True},
    {"document_metadata": {"filename": "example.md", "mime_type": "text/markdown", "size": 10}},
    {"truncated": True, "original_chars": 10000},
])
def test_missing_attachment_or_full_text_never_releases_light_draft(tmp_path, metadata):
    result, replies, _ = run_cycle(tmp_path, packet(**metadata), composer=lambda *_a, **_k: "")
    assert replies == []
    assert result.get("packet_max_seq") is None


def test_document_on_direct_parent_requires_composer_evidence(tmp_path):
    parent = {"chat": "@chat", "message_id": 10, "topic_id": 88,
              "document_metadata": {"filename": "example.py"}}
    result, replies, _ = run_cycle(tmp_path, packet(reply_to_msg_id=10),
                                   composer=lambda *_a, **_k: "", history=[parent])
    assert not replies and result.get("packet_max_seq") is None


def test_forwarded_post_and_comment_are_separate_bursts():
    first = te.Candidate(1, False, "My paper", sender_id=7, chat="@chat", ts=1.0,
                         forward_metadata={"is_forwarded": True, "source_type": "user", "source_id": 9})
    second = te.Candidate(2, False, "Interesting", sender_id=7, chat="@chat", ts=2.0)
    assert [c.message_id for c in te.coalesce_candidates([first, second])] == [1, 2]


def test_burst_prompt_requires_only_anchor_assessment():
    rows = [te.Candidate(i, True, "@rain question", sender_id=7, chat="@chat", ts=float(i)) for i in (1, 2)]
    merged = te.coalesce_candidates(rows)
    assert len(merged) == 1 and merged[0].merged_message_ids == (1, 2)
    prompt = te.build_decider_prompt(merged)
    assert "also_covers_message_ids" in prompt and "context, never assessment keys" in prompt


def test_scoped_attachment_and_forward_source_survive_inbox(tmp_path):
    ib = GroupInbox(tmp_path)
    ref = {"transport": "telegram", "chat": "@chat", "topic_id": 88,
           "message_id": 1, "media_kind": "photo", "media_id": 99}
    assert ib.add_message(chat="@chat", message_id=1, sender_id=7, text="@rain hi",
                          reply_to_msg_id=None, self_id=100, topic_id=88,
                          image_present=True, media_reference=ref,
                          document_metadata={"filename": "example.md", "mime_type": "text/markdown", "size": 10},
                          forward_metadata={"is_forwarded": True, "source_type": "user", "source_id": 9})
    candidate = te.candidates_from_packet({"status": "ok", "matches": ib.pending(), "recent": []}, chat="@chat")[0]
    assert candidate.sender_id == 7 and candidate.forward_metadata["source_id"] == 9
    assert candidate.media_reference == ref and candidate.document_metadata["filename"] == "example.md"


@pytest.mark.parametrize("field,value", [("chat", "@other"), ("message_id", 2), ("topic_id", 89), ("media_id", True)])
def test_wrong_scope_media_reference_is_not_persisted(tmp_path, field, value):
    ref = {"transport": "telegram", "chat": "@chat", "topic_id": 88,
           "message_id": 1, "media_kind": "photo", "media_id": 99, field: value}
    ib = GroupInbox(tmp_path)
    ib.add_message(chat="@chat", message_id=1, sender_id=7, text="", reply_to_msg_id=None,
                   self_id=100, topic_id=88, image_present=True, media_reference=ref)
    assert ib.pending()[0]["media_reference"] is None


def test_attachment_metadata_is_redacted_before_disk(tmp_path):
    ib = GroupInbox(tmp_path)
    token = "ghp_" + "a" * 36
    ib.add_message(chat="@chat", message_id=1, sender_id=7, text="", reply_to_msg_id=None,
                   self_id=100, document_metadata={"filename": token},
                   forward_metadata={"is_forwarded": True, "source_name": token})
    assert token not in ib._spool.read_text()


@pytest.mark.parametrize("peer,kind", [(NS(user_id=9), "user"), (NS(channel_id=9), "channel"), (NS(chat_id=9), "chat")])
def test_forward_source_type_is_distinct_from_sender(peer, kind):
    source = telethon_forward_metadata(NS(sender_id=7, fwd_from=NS(from_id=peer)))
    assert source["source_id"] == 9 and source["source_type"] == kind


def test_bot_forward_hidden_source_is_preserved():
    assert bot_forward_metadata({"forward_origin": {"type": "hidden_user", "sender_user_name": "Unknown author"}}) == {
        "is_forwarded": True, "source_type": "hidden", "source_id": None, "source_name": "Unknown author"}


def test_bot_ingress_preserves_signed_channel_source_and_document(tmp_path):
    hooks.configure(state_loader=lambda: {"telegram_mentions_chat": "@chat"})
    message = {"message_id": 1, "from": {"id": 7},
               "chat": {"id": -100123, "username": "chat", "type": "supergroup"},
               "document": {"file_name": "example.md", "mime_type": "text/markdown", "file_size": 10},
               "forward_origin": {"type": "channel", "chat": {"id": -100456, "title": "Source"}}}
    def http(*_a, **_k):
        return io.BytesIO(json.dumps({"ok": True, "result": [{"update_id": 1, "message": message}]}).encode())
    inbox = GroupInbox(tmp_path)
    assert BotApiTransport(token="TEST", inbox=inbox, http=http).poll_updates() == 1
    row = inbox.pending()[0]
    assert row["sender_id"] == 7 and row["forward_metadata"]["source_id"] == -100456
    assert row["document_metadata"]["filename"] == "example.md"


def test_telethon_ingress_carries_attachment_without_reading_it(tmp_path, monkeypatch):
    monkeypatch.setattr('telegram_presence.inbox.allowed_chats', lambda: ["@chat"])
    ib = GroupInbox(tmp_path)
    msg = NS(id=1, message="", reply_to_msg_id=None, photo=NS(id=99), document=None,
             fwd_from=NS(from_id=NS(user_id=9)), reply_to=None)
    async def sender():
        return NS(id=7, first_name="Synthetic", last_name="", username="synthetic")
    event = NS(chat=NS(username="chat"), chat_id=-100123, message=msg, get_sender=sender, raw_text="")
    assert asyncio.run(TelethonTransport(client=NS(), inbox=ib).on_group_message(event))
    row = ib.pending()[0]
    assert row["image_present"] and row["media_reference"]["media_id"] == 99
    assert row["sender_id"] == 7 and row["forward_metadata"]["source_id"] == 9


def test_group_ack_records_real_ids_and_topic(tmp_path):
    ib = GroupInbox(tmp_path)
    ib.add_message(chat="@chat", message_id=1, sender_id=7, text="question", reply_to_msg_id=None,
                   self_id=100, topic_id=88)
    outbox = GroupActionOutbox(tmp_path)
    record = outbox.enqueue("@chat", 1, "reply", "answer")
    outbox.deliver(record.action_id, lambda *_args: {"message_ids": [101, 102]})
    row = json.loads((tmp_path / te.ACTION_LOG_REL).read_text().splitlines()[-1])
    assert row["telegram_message_ids"] == [101, 102] and row["topic_id"] == 88


def test_ack_and_observation_fold_without_merging_independent_sends():
    common = {"chat": "@chat", "message_id": 1, "text": "answer", "ts": 1.0}
    rows = [{**common, "action": "reply_sent", "action_id": "a", "telegram_message_ids": [101], "topic_id": 88},
            {**common, "action": "reply", "action_id": "a", "delegated": True},
            {**common, "action": "reply_sent", "action_id": "b", "telegram_message_ids": [102], "topic_id": 88}]
    result = sent_reply_rows(rows)
    assert len(result) == 2 and result[0]["telegram_message_ids"] == [101]
    assert result[0]["delegated"] is True and result[1]["action_id"] == "b"


def test_public_prompts_use_host_identity_without_rewriting_chat_text():
    hooks.configure(agent_name="Aster", name_terms=("aster",))
    prompt = te.build_decider_prompt([te.Candidate(1, False, "Rain wrote about another agent")])
    assert "You are Aster" in prompt and '"text": "Rain wrote about another agent"' in prompt
    messages = build_composer_messages(question_text="Rain wrote about another agent", sender_label="@rain")
    assert "You are Aster" in messages[0]["content"]
    assert "Aster included as addressee" in messages[1]["content"]
    assert "Message from @rain:\nRain wrote about another agent" in messages[1]["content"]
    assert te._addressed_kind(["@aster"], True) == "mention"
    assert te._addressed_kind(["@rain"], True) == "name_only"


def test_structured_schema_and_parser_share_neutral_fields():
    props = ASSESSMENT_SCHEMA["properties"]["assessments"]["items"]["properties"]
    assert "self_is_referent" in props and props["addressed_to"]["enum"][0] == "self"
    rows = te.parse_action_plan(json.dumps({"assessments": [assessment()]}))
    assert len(rows) == 1 and rows[0].self_is_addressee == "yes"


def test_self_reference_retry_must_actually_fix_the_reply():
    hooks.configure(self_reference_invariant="Use the agreed self-reference.",
                    self_reference_violation=lambda text: "INVALID" in text)
    result = compose_delegate_reply(run_llm=lambda _m: "INVALID", question_text="q", sender_label="@a")
    assert result["status"] == "error"


def test_roster_reader_notices_atomic_replacement(tmp_path):
    roster.observe_message(tmp_path, "@chat", 7, "synthetic", "Synthetic", now=1.0)
    roster.set_note(tmp_path, "@chat", "synthetic", "old", now=2.0)
    path = tmp_path / roster.ROSTER_REL
    value = json.loads(path.read_text())
    value["chat"]["7"]["notes"] = ["new external observation"]
    replacement = path.with_suffix('.new')
    replacement.write_text(json.dumps(value))
    replacement.replace(path)
    assert "new external observation" in roster.participant_note(tmp_path, "@chat", "synthetic")


def test_scene_uses_acked_message_id_and_host_identity():
    hooks.configure(agent_name="Aster", name_terms=("aster",))
    candidate = te.Candidate(12, True, "why?", chat="@chat", ts=3.0,
                             reply_to_message_id=11, topic_id=88)
    own = {"action": "reply_sent", "chat": "@chat", "topic_id": 88,
           "message_id": 1, "telegram_message_ids": [11], "text": "A prior answer", "ts": 2.0}
    scene = thread_for_delegate([], [own], candidate)
    assert "self=Aster mid=11" in scene and "A prior answer" in scene
    assert "{agent_name()}" not in scene


def test_reconnect_filter_uses_source_date_and_keeps_unknown_dates():
    now = 2_000_000.0
    def date(epoch):
        return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).isoformat()
    original = {"matches": [{"message_id": 1, "date": date(now - 86401)},
                             {"message_id": 2, "date": date(now - 10)}],
                "recent": [{"message_id": 3}]}
    result = drop_stale_reader_items(original, now=now)
    assert [r["message_id"] for r in result["matches"]] == [2]
    assert result["recent"][0]["message_id"] == 3 and result["dropped_stale"] == 1


def test_failed_chat_backoff_does_not_block_another_chat(tmp_path):
    state = {"telegram_engage_enabled": True, "autonomy_enabled": True,
             "owner_chat_id": 1, "telegram_mentions_chat": "@bad",
             "telegram_engage_chats": ["@healthy"], "telegram_engage": {}}
    fetched = []
    replies = []
    def cycle(mid, now):
        def fetch(*_a, chat=None, **_k):
            fetched.append(chat)
            if chat == "@bad":
                return packet(ts="malformed timestamp")
            row = packet()["matches"][0]
            row.update(message_id=mid, spool_seq=mid, ts=100.0 + mid)
            return {"status": "ok", "max_seq": mid, "max_ts": 100.0 + mid, "matches": [row], "recent": []}
        return te.run_telegram_engage_cycle(
            drive_root=tmp_path, load_state=lambda: dict(state), save_state=state.update,
            fetch_candidates=fetch, run_decider=lambda _p: json.dumps([assessment(mid)]),
            do_reply=lambda *a: replies.append(a) or True,
            do_react=lambda *a: True, notify=lambda text: None, now=now)
    cycle(1, 1000.0)
    first_bad_fetches = fetched.count("@bad")
    cycle(2, 1001.0)
    assert fetched.count("@bad") == first_bad_fetches
    assert [(r[0], r[1]) for r in replies] == [("@healthy", 1), ("@healthy", 2)]


def test_cycle_preserves_scoped_media_for_composer(tmp_path):
    reference = {"chat": "@chat", "message_id": 1, "transport": "telegram",
                 "topic_id": 88, "media_kind": "photo", "media_id": 99}
    seen = []
    def composer(candidate, thread_text, **kwargs):
        seen.append(candidate.media_reference)
        return "An answer based on the supplied evidence."
    _, replies, _ = run_cycle(tmp_path, packet(image_present=True, media_reference=reference),
                               composer=composer)
    assert seen == [reference]
    assert len(replies) == 1
