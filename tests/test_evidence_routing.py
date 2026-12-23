"""Group reply evidence, synthetic only. Neither Telegram nor a model is contacted."""
from dataclasses import replace

import pytest

from telegram_presence import engage as te
from telegram_presence.thread import thread_for_delegate


CHAT = "@testgroup"


def selected(**fields):
    row = dict(message_id=52, chat=CHAT, topic_id=7, sender_id=45, ts=222,
               snippet="Рейн, прочитай файл", reply_to_msg_id=51)
    row.update(fields)
    return te.candidates_from_packet(dict(status="ok", matches=[row]), chat=CHAT)[0]


def parent(**fields):
    row = dict(message_id=51, chat=CHAT, topic_id=7, sender_id=42, ts=200, snippet="text")
    return dict(row, **fields)


def resolve(candidate, compose, *, history=(), action="reply"):
    return te._resolve_delegate_plans(
        [te.ActionPlan(candidate.message_id, action, text="draft")],
        cand_by_id={candidate.message_id: candidate}, chat=CHAT,
        completed_actions=set(), compose_delegate=compose,
        history=list(history), own_rows=[], return_deferred=True,
    )


def test_missing_parent_outside_history_forces_scoped_lookup_on_explicit_request():
    calls = []

    def compose(c, thread, **kwargs):
        calls.append((c.message_id, c.reply_to_message_id, c.topic_id, kwargs["chat"],
                      c.parent_text_requested, c.parent_sender_id))
        return "Ответ по документу"

    result, deferred = resolve(selected(), compose)
    assert calls == [(52, 51, 7, CHAT, True, None)]
    assert result[0].delegated and not deferred


@pytest.mark.parametrize("action", ["reply", "delegate"])
def test_missing_parent_no_unread_fallback(action):
    assert resolve(selected(), None, action=action) == ([], {52})
    assert resolve(selected(), lambda *a, **k: "", action=action) == ([], {52})


@pytest.mark.parametrize("fields", [
    dict(snippet="Спасибо!"), dict(reply_to_msg_id=None), dict(reply_to_msg_id=7),
])
def test_normal_messages_keep_quick_path(fields):
    result, deferred = resolve(selected(**fields), None)
    assert result[0].text == "draft" and not deferred


@pytest.mark.parametrize("fields", [
    dict(chat="@other"), dict(topic_id=88), dict(topic_id=None),
])
def test_foreign_parent_does_not_license_enrichment(fields):
    result, deferred = resolve(selected(), None, history=[parent(formatted=True, **fields)])
    assert result[0].text == "draft" and not deferred


@pytest.mark.parametrize("fields", [
    dict(formatted=True), dict(truncated=True), dict(original_chars=750),
])
def test_direct_parent_metadata_forces_composition_without_changing_original(fields):
    item = selected(snippet="А это?")
    received = []

    def compose(c, *_args, **_kwargs):
        received.append((c.parent_text_requested, c.parent_sender_id))
        return "Ответ"

    prior = parent(chat="TestGroup", **fields)
    result, deferred = resolve(item, compose, history=[prior])
    assert received == [(True, 42)]
    assert not item.parent_text_requested and item.parent_sender_id is None
    assert result[0].delegated and not deferred
    assert resolve(item, None, history=[prior]) == ([], {52})


def test_formatted_candidate_receives_composer_even_when_visible_text_is_short():
    c = selected(formatted=True, snippet="quote", reply_to_msg_id=None)
    assert c.formatted is True and '"formatted": true' in te.build_decider_prompt([c])
    assert resolve(c, None) == ([], {52})
    assert resolve(c, lambda *_a, **_kw: "reply")[0][0].delegated
    assert selected(formatted="False", reply_to_msg_id=None).formatted is False


@pytest.mark.parametrize("action", ["ignore", "react", "remember", "notify_owner"])
def test_passive_plan_does_not_trigger_composition(action):
    c = replace(selected(formatted=True), addressed=False)
    result, deferred = resolve(c, lambda *a, **k: pytest.fail("unexpected compose"), action=action)
    assert [p.action for p in result] == [action] and not deferred


@pytest.mark.parametrize("fields,marker", [
    (dict(document_metadata={"filename": "never reveal this"}), "document"),
    (dict(image_present=True), "image"),
    (dict(formatted=True), "formatted"),
])
def test_captionless_media_parent_has_a_typed_marker_and_author(fields, marker):
    before = parent(snippet="", **fields)
    child = parent(message_id=52, ts=222, sender_id=45, reply_to_msg_id=51)
    thread = thread_for_delegate([before, child], [], selected())
    assert "mid=51" in thread and "sender_id=42" in thread and marker in thread
    assert "never reveal this" not in thread and before["snippet"] == ""


@pytest.mark.parametrize("fields", [
    dict(reply_to_msg_id=51), dict(reply_to_msg_id=None, formatted=True),
])
def test_burst_does_not_move_attachment_or_formatting_to_wrong_anchor(fields):
    first = selected(**fields)
    second = selected(message_id=53, ts=224, reply_to_msg_id=None, snippet="И ещё")
    assert te.coalesce_candidates([first, second]) == [first, second]


@pytest.mark.parametrize("kind", ["image_present", "document_metadata"])
def test_topic_root_is_not_a_direct_parent(kind):
    c = selected(reply_to_msg_id=7)
    root = parent(message_id=7, **{kind: True if kind == "image_present" else {}})
    plans, deferred = resolve(c, None, history=[root])
    assert not deferred and plans[0].text == "draft"


def test_mixed_packet_does_not_relabel_foreign_messages_or_authors():
    rows = [
        parent(chat="@elsewhere", sender_username="wrong_author", snippet="excluded"),
        parent(message_id=52, sender_username="bob", reply_to_msg_id=51, snippet="in scope"),
    ]
    packet = dict(status="ok", matches=rows)
    c, = te.candidates_from_packet(packet, chat=CHAT)
    assert c.message_id == 52
    assert c.reply_to_username is None
    assert te.candidates_from_packet(packet) == []
    assert te.candidates_from_packet(dict(packet, chat="@elsewhere"), chat=CHAT) == []
    assert te.coalesce_candidates([c, replace(c, chat="@elsewhere", message_id=53)]) == [
        c, replace(c, chat="@elsewhere", message_id=53)]


def test_reply_target_handle_is_topic_local():
    packet = dict(status="ok", matches=[
        parent(topic_id=11, sender_username="wrong_author"),
        parent(message_id=52, reply_to_msg_id=51)])
    assert te.candidates_from_packet(packet, chat=CHAT)[-1].reply_to_username is None


def test_incomplete_even_with_short_snippet(tmp_path):
    from telegram_presence import GroupInbox

    store = GroupInbox(tmp_path)
    assert store.add_message(chat=CHAT, message_id=7, sender_id=42, self_id=99,
                             text="@rain excerpt", reply_to_msg_id=None, full_text_complete=False)
    c, = te.candidates_from_packet(dict(status="ok", matches=store.pending()), chat=CHAT)
    assert resolve(c, None) == ([], {7})


def test_incomplete_burst_cannot_hide_missing_text_in_separators():
    first = selected(reply_to_msg_id=None, truncated=True, full_text="body", snippet="b",
                     original_chars=5, full_text_complete=False)
    last = selected(message_id=53, reply_to_msg_id=None, snippet="end")
    c, = te.coalesce_candidates([first, last])
    assert c.full_text_complete is False
    assert resolve(c, None) == ([], {52})


def test_decider_sees_bounded_retained_text_and_completeness():
    import json

    def rendered(c):
        prompt = te.build_decider_prompt([c])
        return next(json.loads(line) for line in prompt.splitlines() if line.startswith('{"message_id"'))

    full = ("word " * 120).strip()
    c = selected(truncated=True, snippet="word…", full_text=full, original_chars=len(full),
                 full_text_complete=True)
    row = rendered(c)
    assert row["text"] == full and not row.get("truncated")
    row = rendered(replace(c, full_text=full * 5))
    assert len(row["text"]) == 2000 and row["truncated"]


def test_injected_metadata_is_bounded_and_scrubbed():
    c = selected(document_metadata={"filename": "example", "raw": "hidden"},
                 forward_metadata={"is_forwarded": True, "extra": "hidden"},
                 media_reference={"transport": "telegram", "message_id": 52, "chat": CHAT,
                                  "topic_id": 7, "media_kind": "photo", "media_id": 42, "token": "hidden"},
                 image_present=True)
    assert c.media_reference["media_id"] == 42
    assert "hidden" not in repr(c)
