"""Delivery effects and ledger application are independently observable."""
from copy import deepcopy
from types import SimpleNamespace

from telegram_presence import engage_delivery as delivery
from telegram_presence import group_delivery as transport
from telegram_presence.engage_contracts import ActionPlan
from telegram_presence.engage_ledger import apply_delivery_result


def _run(tmp_path, monkeypatch, plans, *, sender=None, notify=None):
    ledger = {"day_key": "today", "reply_count_today": 0,
              "addressed_reply_count_today": 0, "react_count_today": 0, "last_action_ts": 0}
    chat = {"day_key": "yesterday", "reply_count": 8, "addressed_count": 9}
    completed = set()
    before = deepcopy((ledger, chat, completed))
    sent = []

    def ack(root, **kwargs):
        sent.append(kwargs["msg_id"])
        return {"record": SimpleNamespace(payload=kwargs["payload"], action_id="a1",
                                           telegram_message_ids=(101,))}

    monkeypatch.setattr(transport, "deliver_group_action", sender or ack)
    result = delivery.apply_action_plans(
        tmp_path, plans=plans, chat="@chat", st={"telegram_engage_chat_caps": {
            "@chat": {"reply": 1}}}, led=ledger, pcd=chat, now=10, owner=1,
        completed_actions=completed, cand_by_id={}, addressed_ids=set(),
        do_reply=lambda *a: True, do_react=lambda *a: True,
        notify=notify or (lambda *a: None),
    )
    assert (ledger, chat, completed) == before
    return result, ledger, chat, completed, sent


def test_delivery_projects_budget_without_mutating_inputs(tmp_path, monkeypatch):
    plans = [ActionPlan(1, "reply", text="first"), ActionPlan(1, "reply", text="duplicate"),
             ActionPlan(2, "reply", text="over cap")]
    result, ledger, chat, completed, sent = _run(tmp_path, monkeypatch, plans)
    assert sent == [1]
    assert [a.status for a in result.actions] == ["acknowledged", "already_done", "deferred"]
    deferred = set()
    for _ in range(2):
        summary = apply_delivery_result(ledger, chat, completed, deferred, result, chat="@chat", now=10)
        assert ledger["reply_count_today"] == chat["reply_count"] == 1
        assert chat["addressed_count"] == 0
        assert summary["acted"] == 1
    assert deferred == {2}
    assert completed == {("@chat", 1, "reply")}


def test_failed_send_and_successful_side_effect_remain_distinct(tmp_path, monkeypatch):
    plans = [ActionPlan(1, "reply", text="reply"), ActionPlan(2, "notify_owner", reason="notice")]
    result, ledger, chat, completed, _ = _run(
        tmp_path, monkeypatch, plans, sender=lambda *a, **k: False)
    assert [a.status for a in result.actions] == ["failed", "applied"]
    summary = apply_delivery_result(ledger, chat, completed, set(), result, chat="@chat", now=10)
    assert summary == {"acted": 0, "applied_side_effects": 1, "delivery_failed_ids": {1}}
    assert completed == {("@chat", 2, "notify_owner")}
    assert ledger["reply_count_today"] == 0


def test_error_after_ack_keeps_observed_effect(tmp_path, monkeypatch):
    def broken_receipt(*args):
        raise OSError("receipt unavailable")

    monkeypatch.setattr(delivery, "_append_action_log", broken_receipt)
    result, ledger, chat, completed, sent = _run(tmp_path, monkeypatch, [ActionPlan(1, "reply", text="reply")])
    assert sent == [1]
    assert result.actions[0].status == "failed"
    assert result.actions[0].effect_applied is True
    summary = apply_delivery_result(ledger, chat, completed, set(), result, chat="@chat", now=10)
    assert summary["acted"] == 1 and summary["delivery_failed_ids"] == {1}
    assert completed == {("@chat", 1, "reply")}
