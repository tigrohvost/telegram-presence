"""Synthetic checks at the public prompt, persistence, and adapter boundaries."""
import asyncio
import io
import json
from types import SimpleNamespace as NS

import pytest

from telegram_presence import DurableOutbox, GroupActionOutbox, GroupInbox, MessageEnvelope, hooks
from telegram_presence.delegate import build_composer_messages, select_self_reflection_rows
from telegram_presence.engage import parse_action_plan
from telegram_presence.inbox import matched_terms
from telegram_presence.transports.bot_api import BotApiTransport
from telegram_presence.transports.telethon import TelethonTransport


def test_host_identity_disables_unconfigured_rain_inflections():
    hooks.configure(name_terms=("example",))
    assert matched_terms("спросите у Рейна") == []


@pytest.mark.parametrize("private", [
    {"text": "excerpt [source:telegram_owner] private note"},
    {"text": "excerpt [SOURCE:WEB_CONSOLE] private note"},
    {"text": "private note", "channel": "telegram_owner"},
    {"text": "private note", "source": "web_console"},
    {"text": "private note", "access_scope": "owner"},
    {"text": "private note", "meta": {"access_scope": "private"}},
    {"text": "private note", "metadata": {"lane": "direct_chat"}},
])
def test_private_rows_excluded_even_after_excerpt_wrapping(private):
    rows = [dict(private, who="Rain"), {"who": "Rain", "text": "public note"}]
    assert select_self_reflection_rows(rows, "private note public") == [rows[-1]]
    prompt = build_composer_messages(question_text="what?", sender_label="@alice",
                                     memory_rows=rows, self_rows=rows, topic_rows=rows)
    assert "private note" not in prompt[1]["content"]
    assert "public note" in prompt[1]["content"]


def test_bot_credentials_redacted_before_serialization(tmp_path):
    credential = "123456" + ":" + "a-B_" * 8 + "xyz"
    link = "https://example.invalid/bot" + credential + "/sendMessage"
    inbox = GroupInbox(tmp_path)
    assert inbox.add_message(chat="@chat", message_id=12, sender_id=7, self_id=99,
                             text="@rain " + link, reply_to_msg_id=None)
    assert credential not in inbox._spool.read_text()
    plans = parse_action_plan(json.dumps([dict(
        message_id=12, action="remember", reason=credential, referent=credential,
        addressed_to_entity=credential, memory=dict(note=credential, entity=credential),
    )]))
    assert credential not in repr(plans)


@pytest.mark.parametrize("body", [
    {"ok": False, "description": "private message", "error_code": 400},
    {"ok": "false", "description": "private message"}, ["private message"], None,
])
def test_bot_malformed_or_rejected_reply_logs_no_response_content(body, caplog):
    def http(*a, **kw):
        return io.BytesIO(json.dumps(body).encode())
    client = BotApiTransport(token="TEST", inbox=None, http=http)
    assert not client.do_reply("@chat", 12, "message")
    assert "private message" not in caplog.text


@pytest.mark.parametrize("failure", [ValueError("failure"), None, False])
def test_outward_gate_never_returns_raw_text_on_failure(monkeypatch, failure):
    def gate(_):
        if isinstance(failure, Exception):
            raise failure
        return failure
    monkeypatch.setattr(hooks, "_outward_sanitizer", gate)
    assert hooks.sanitize_outward("private message") == ""


def test_both_outboxes_omit_transport_exception_payloads(tmp_path):
    def fail(*a, **kw):
        raise RuntimeError("private message")

    groups = GroupActionOutbox(tmp_path)
    entry = groups.enqueue("@chat", 12, "reply", "answer")
    with pytest.raises(RuntimeError):
        groups.deliver(entry.action_id, fail)
    assert "private message" not in groups.get(entry.action_id).last_error
    queue = DurableOutbox(tmp_path / "queue")
    row = queue.enqueue(MessageEnvelope(transport="bot_api", peer="@chat", text="answer",
                                        correlation_id="c", kind="message"))
    result = queue.dispatch_one(row.delivery_id, fail)
    assert "private message" not in result.last_error


def test_private_telethon_event_cannot_enter_group_inbox(tmp_path):
    hooks.configure(state_loader=lambda: {"telegram_mentions_chat": "@chat"})
    inbox = GroupInbox(tmp_path)
    async def sender():
        return NS(id=7)
    client = TelethonTransport(client=None, inbox=inbox)
    event = NS(chat=NS(username="chat"), is_private=True, message=NS(id=1, message="private"),
               get_sender=sender)
    assert not asyncio.run(client.on_group_message(event))
    assert not inbox.pending()


def test_both_adapters_route_visible_text_and_keep_hidden_material_off_disk(tmp_path):
    hooks.configure(state_loader=lambda: {"telegram_mentions_chat": "@chat"})
    inbox = GroupInbox(tmp_path)
    content = {"rich_message": {"blocks": [{"type": "paragraph", "text": "visible"}]},
               "quote": {"text": "@rain hidden quotation"}}
    message = dict(content, message_id=1, chat=dict(username="chat", type="supergroup", id=-1))
    response = {"ok": True, "result": [{"update_id": 1, "message": message}]}

    def http(*a, **kw):
        return io.BytesIO(json.dumps(response).encode())
    assert BotApiTransport(token="TEST", inbox=inbox, http=http).poll_updates() == 1
    async def sender():
        return NS(id=7)
    event = NS(chat=NS(username="chat"), message=NS(id=2, **content), get_sender=sender)
    assert asyncio.run(TelethonTransport(client=None, inbox=inbox).on_group_message(event))
    rows = inbox.pending()
    assert len(rows) == 2
    for row in rows:
        assert row["formatted"] and not row["addressed"] and row["snippet"] == "visible"
    assert "hidden" not in inbox._spool.read_text()


def test_decider_actions_are_local_to_the_assessed_topic(tmp_path):
    from telegram_presence import run_telegram_engage_cycle
    state = {"telegram_engage_enabled": True, "autonomy_enabled": True, "owner_chat_id": 1,
             "telegram_mentions_chat": "@chat", "telegram_engage": {}}
    rows = [dict(message_id=mid, sender_id=7, chat="@chat", matched_terms=["@rain"],
                 snippet="@rain hi", topic_id=topic, ts=100.0, spool_seq=seq)
            for seq, (mid, topic) in enumerate([(11, 2), (12, 3)], start=1)]
    sent, calls = [], []

    def decide(prompt):
        calls.append(prompt)
        def decision(mid, action):
            return {"message_id": mid, "addressed_to": "self", "addressed_to_entity": "",
                    "self_is_addressee": "yes", "self_is_referent": "unclear",
                    "address_confidence": 1.0, "context_sufficient": 1.0,
                    "referent": "example", "inner_thought": "example", "motivation": "example",
                    "want": "yes" if action == "reply" else "no", "depth": "quick",
                    "action": action, "text": "wrong topic", "emoji": "", "reason": "test"}
        # A model can hallucinate another topic's exact message ID.
        if '"message_id": 11' in prompt:
            return json.dumps([decision(11, "ignore"), decision(12, "reply")])
        return json.dumps([decision(12, "ignore")])

    run_telegram_engage_cycle(
        drive_root=tmp_path, load_state=lambda: dict(state), save_state=state.update,
        fetch_candidates=lambda *_a, **_k: dict(status="ok", max_seq=2, max_ts=100.0, matches=rows),
        run_decider=decide, do_reply=lambda *args: sent.append(args) or True,
        do_react=lambda *args: True, notify=lambda text: None, now=1000.0)
    assert len(calls) == 2 and not sent


@pytest.mark.parametrize("ack", [{"ok": False}, {"success": False}, {"ok": "false"}, {},
                                 0, "queued", [], [True, False], NS(ok=False),
                                 {"ok": True, "result": False},
                                 {"message_ids": [1, -1]}, {"message_id": 1.5}])
def test_negative_or_ambiguous_ack_does_not_mark_reply_delivered(tmp_path, ack):
    groups = GroupActionOutbox(tmp_path)
    entry = groups.enqueue("@chat", 12, "reply", "answer")
    with pytest.raises(RuntimeError):
        groups.deliver(entry.action_id, lambda *_: ack)
    assert groups.get(entry.action_id).status == "retry"


def test_rejected_superseded_action_cannot_be_replayed(tmp_path):
    groups = GroupActionOutbox(tmp_path)
    entry = groups.enqueue("@chat", 12, "reply", "answer")
    with groups._connect() as conn:
        conn.execute("UPDATE group_actions SET status='superseded'")
    with pytest.raises(RuntimeError, match="superseded"):
        groups.deliver(entry.action_id, lambda *_: pytest.fail("must not send"))


@pytest.mark.parametrize("material", [
    json.dumps({"password": 'abc def "quoted" tail'}),
    "Authorization: Basic syntheticdata",
    "Authorization: Bearer syntheticdata",
    "api_key='example only tail'",
])
def test_quoted_or_compound_values_are_masked_in_full(material):
    assert "tail" not in hooks.redact(material)
    assert "syntheticdata" not in hooks.redact(material)


@pytest.mark.parametrize("result", [None, False, {}, {"message_id": True}, {"message_id": 0}])
def test_bot_send_requires_message_receipt(result):
    def http(*args, **kwargs):
        return io.BytesIO(json.dumps({"ok": True, "result": result}).encode())
    bot = BotApiTransport(token="TEST", inbox=None, http=http)
    assert not bot.do_reply("@chat", 5, "reply")
    assert not bot.do_react("@chat", 5, "👍")


def test_bot_reply_continuations_keep_first_receipted_topic():
    calls = []

    def http(url, data=None, timeout=None):
        calls.append(json.loads(data))
        sent = dict(message_id=10 + len(calls), message_thread_id=4, is_topic_message=True)
        return io.BytesIO(json.dumps({"ok": True, "result": sent}).encode())
    bot = BotApiTransport(token="TEST", inbox=None, http=http)
    assert bot.do_reply("@chat", 5, "word " * 950)
    assert len(calls) == 2
    assert calls[1].get("message_thread_id") == 4


def test_telethon_continuations_keep_forum_anchor():
    anchors = []

    class FakeClient:
        async def get_entity(self, peer):
            return peer

        async def send_message(self, entity, text, reply_to=None):
            anchors.append(reply_to)
            return NS(id=10 + len(anchors), reply_to=NS(forum_topic=True, reply_to_top_id=4))

    user = TelethonTransport(client=FakeClient(), inbox=None)
    assert user.do_reply("@chat", 5, "word " * 950)
    assert anchors == [5, 4]


@pytest.mark.parametrize("receipt", [None, False, NS(id=0), NS(id=True)])
def test_telethon_send_requires_concrete_message_id(receipt):
    class FakeClient:
        async def get_entity(self, peer):
            return peer

        async def send_message(self, entity, text, reply_to=None):
            return receipt

    transport = TelethonTransport(client=FakeClient(), inbox=None)
    assert not transport.do_reply("@chat", 5, "reply")


def test_missing_forum_topic_stops_orphan_continuations():
    calls = []

    def http(url, data=None, timeout=None):
        calls.append(json.loads(data))
        sent = dict(message_id=11, is_topic_message=True)
        return io.BytesIO(json.dumps({"ok": True, "result": sent}).encode())

    bot = BotApiTransport(token="TEST", inbox=None, http=http)
    assert not bot.do_reply("@chat", 5, "word " * 950)
    assert len(calls) == 1
