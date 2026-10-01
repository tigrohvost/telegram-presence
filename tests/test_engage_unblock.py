"""Unjustified silences in the Telegram engage organ (2026-08-24).

Two blocks were deleting answers rather than deferring them, measured on
data/state/telegram_engage_decisions.jsonl over 2026-08-10..24: 98 of 604
messages Rain decided to answer were never answered.

1. The pre-send scene revalidation held every composed reply whose topic saw a
   newer turn. In a busy topic that is every cycle, and the held reply came
   back as a re-decided ``ignore``: 113 of 178 held messages died that way, 24
   of them read by Rain as addressed to her.
2. One row's broken annotation (memory object, react emoji, remember note)
   failed the whole batch as ``invalid_social_contract`` — 65 of 121 recorded
   rejections — discarding valid replies and charging the topic a failure.
"""
from __future__ import annotations

import json

from telegram_presence.engage import (REPAIRABLE_DEFECTS,
                                               parse_defect,
                                               repair_action_plan_payload)
from telegram_presence.engage import (SCENE_SENSITIVE_ACTIONS,
                                          SPEECH_ACTIONS, scene_hold_needed)
from telegram_presence.engage import (Candidate, _action_plan_payload_valid,
                                        _decode_action_plan_payload,
                                        parse_action_plan)


def _plan(action="reply", mid=1, self_is_addressee="no"):
    plans = parse_action_plan(json.dumps([{
        "message_id": mid, "action": action, "text": "тест", "want": "yes",
        "self_is_addressee": self_is_addressee, "emoji": "👍",
    }]))
    return plans[0]


def _candidate(mid=1, topic_id=None):
    return Candidate(message_id=mid, addressed=True, snippet="вопрос",
                     chat="@chat", ts=1.0, topic_id=topic_id)


def _row(mid=1, action="reply", **over):
    row = {
        "message_id": mid, "action": action, "text": "ответ", "want": "yes",
        "depth": "quick", "addressed_to": "self", "addressed_to_entity": "",
        "self_is_addressee": "yes", "self_is_referent": "no",
        "address_confidence": 0.9, "context_sufficient": 0.9,
        "referent": "вопрос", "inner_thought": "думаю", "motivation": "спросили",
    }
    row.update(over)
    return row


def _validate(payload, error_out, mids):
    return _action_plan_payload_valid(
        payload, allowed_message_ids=mids, required_message_ids=mids,
        error_out=error_out, merged_aliases={})


def _repair(rows, mids=None):
    mids = mids or {int(r["message_id"]) for r in rows}
    trace: list[dict] = []
    payload, errors = repair_action_plan_payload(
        json.dumps(rows, ensure_ascii=False),
        validate=lambda p, error_out: _validate(p, error_out, mids),
        decode=_decode_action_plan_payload, trace=trace, topic_id=7)
    return payload, errors, trace


# --- scene hold -------------------------------------------------------------

def test_scene_hold_releases_an_answer_rain_reads_as_addressed_to_her():
    plan = _plan(self_is_addressee="yes")
    assert scene_hold_needed(plan, _candidate(topic_id=898), {898}) is False


def test_scene_hold_releases_a_transport_addressed_answer():
    plan = _plan(self_is_addressee="unclear")
    assert scene_hold_needed(plan, _candidate(topic_id=898), {898},
                             addressed_ids={1}) is False


def test_scene_hold_still_holds_self_selected_speech_when_the_floor_moved():
    plan = _plan(self_is_addressee="no")
    assert scene_hold_needed(plan, _candidate(topic_id=898), {898}) is True
    assert scene_hold_needed(plan, _candidate(topic_id=898), {910}) is False


def test_annotations_keep_waiting_even_for_an_addressed_message():
    # A turn landing after the read can correct the observation, so memory and
    # owner notices are re-read next cycle; only speech is anchored by reply-to.
    assert SPEECH_ACTIONS < SCENE_SENSITIVE_ACTIONS
    for action in ("remember", "remember_entity", "notify_owner"):
        plan = _plan(action=action, self_is_addressee="yes")
        assert scene_hold_needed(plan, _candidate(topic_id=1), {1},
                                 addressed_ids={1}) is True


def test_actions_outside_the_scene_set_are_never_held():
    for action in ("ignore", "wait", "delegate"):
        assert scene_hold_needed(_plan(action=action), _candidate(topic_id=1),
                                 {1}) is False


# --- contract repair --------------------------------------------------------

def test_broken_memory_annotation_no_longer_kills_the_reply():
    rows = [_row(mid=11, memory={"kind": "", "note": "он про гейты"}),
            _row(mid=12, action="ignore", want="no")]
    payload, errors, trace = _repair(rows)
    assert errors == []
    plans = {p.message_id: p for p in parse_action_plan(payload)}
    assert plans[11].action == "reply" and plans[11].text
    assert trace and trace[0]["why"] == "annotation_defect_repaired"
    assert trace[0]["repairs"][0].startswith("memory_kind_or_note_invalid")


def test_bad_react_emoji_degrades_to_ignore_and_spares_the_batch():
    rows = [_row(mid=21, action="react", emoji="🦄", text=""),
            _row(mid=22)]
    payload, errors, _ = _repair(rows)
    assert errors == []
    plans = {p.message_id: p for p in parse_action_plan(payload)}
    assert plans[21].action == "ignore"
    assert plans[22].action == "reply"


def test_remember_without_note_degrades_to_ignore():
    rows = [_row(mid=31, action="remember", note=""), _row(mid=32)]
    payload, errors, _ = _repair(rows)
    assert errors == []
    plans = {p.message_id: p for p in parse_action_plan(payload)}
    assert plans[31].action == "ignore" and plans[32].action == "reply"


def test_several_annotation_defects_in_one_batch_are_all_repaired():
    rows = [_row(mid=41, memory={"kind": "", "note": "x"}),
            _row(mid=42, action="remember_entity", entity="", note=""),
            _row(mid=43, action="react", emoji="🦄", text="")]
    payload, errors, trace = _repair(rows)
    assert errors == []
    assert len(trace[0]["repairs"]) == 3
    plans = {p.message_id: p for p in parse_action_plan(payload)}
    assert plans[41].action == "reply"
    assert plans[42].action == "ignore" and plans[43].action == "ignore"


def test_model_failures_stay_batch_fatal():
    # An incomplete social read is a model failure: retry, do not paper over.
    rows = [_row(mid=51), _row(mid=52, self_is_addressee="")]
    _, errors, trace = _repair(rows)
    assert errors and errors[0].startswith("incomplete_social_read")
    assert trace == []
    # Missing coverage must still refuse to consume the spool cursor.
    _, errors, _ = _repair([_row(mid=61)], mids={61, 62})
    assert errors and errors[0].startswith("message_id_set_mismatch")
    # So must an oversized reply: truncating her prose is not a repair.
    _, errors, _ = _repair([_row(mid=71, text="д" * 4000)])
    assert errors and errors[0].startswith("reply_text_out_of_bounds")


def test_repairable_defect_names_match_the_validator_vocabulary():
    for defect in REPAIRABLE_DEFECTS:
        assert parse_defect(f"{defect}:mid=5") == (defect, 5)
    assert parse_defect("not_a_json_array") == ("not_a_json_array", None)


def test_repair_is_a_no_op_for_a_clean_batch():
    rows = [_row(mid=81), _row(mid=82, action="ignore", want="no")]
    payload, errors, trace = _repair(rows)
    assert errors == [] and trace == []
    assert json.loads(payload) == rows


# --- through the cycle ------------------------------------------------------

def _cycle(tmp_path, raw, fetch, *, now=1000.0, ledger=None, state_out=None):
    from telegram_presence import engage as te
    state = {
        "telegram_engage_enabled": True, "autonomy_enabled": True,
        "owner_chat_id": 1, "telegram_mentions_chat": "@chat",
        "telegram_engage": dict(ledger or {}),
    }
    replies: list[tuple] = []
    result = te.run_telegram_engage_cycle(
        drive_root=tmp_path,
        load_state=lambda: dict(state), save_state=lambda value: state.update(value),
        fetch_candidates=fetch, run_decider=lambda _prompt: raw,
        do_reply=lambda *args: replies.append(args) or True,
        do_react=lambda *args: True, notify=lambda _text: None, now=now,
    )
    if state_out is not None:
        state_out.update(state)
    decision = json.loads(
        (tmp_path / te.DECISION_LOG_REL).read_text(encoding="utf-8").splitlines()[-1])
    return result, replies, {row.get("why") for row in decision["trace"]}


def _packet(seq=1, ts=100.0, mid=1, snippet="@rain что думаешь про гейты?",
            matched=True):
    row = {"message_id": mid, "spool_seq": seq, "ts": ts, "sender_id": 7,
           "snippet": snippet, "matched_terms": ["@rain"] if matched else []}
    return {"status": "ok", "max_seq": seq, "max_ts": ts,
            "matches": [row] if matched else [], "recent": [] if matched else [row]}


def test_daily_rollover_preserves_scene_hold_age(tmp_path):
    state: dict = {}
    ledger = {
        "day_key": "1900-01-01",
        "reply_count_today": 9,
        "react_count_today": 7,
        "addressed_reply_count_today": 5,
        "scene_holds": {"chat:1": 321.5},
    }
    raw = json.dumps([_row(mid=1, action="ignore", want="no")],
                     ensure_ascii=False)
    _cycle(tmp_path, raw, lambda *_a, **_kw: _packet(),
           ledger=ledger, state_out=state)

    rolled = state["telegram_engage"]
    assert rolled["reply_count_today"] == 0
    assert rolled["react_count_today"] == 0
    assert rolled["addressed_reply_count_today"] == 0
    assert rolled["scene_holds"] == {"chat:1": 321.5}


def test_cycle_answers_the_question_despite_a_broken_memory_annotation(tmp_path):
    raw = json.dumps([_row(mid=1, memory={"kind": "", "note": "он про гейты"})],
                     ensure_ascii=False)
    result, replies, whys = _cycle(tmp_path, raw, lambda *_a, **_kw: _packet())
    assert [args[1] for args in replies] == [1]
    assert "annotation_defect_repaired" in whys
    assert "invalid_social_contract" not in whys
    assert result["acted"] == 1


def test_cycle_answers_an_addressed_question_when_the_floor_moved(tmp_path):
    newer = _packet(seq=2, ts=101.0, mid=2, snippet="секунду, я дополню",
                    matched=False)
    calls = 0

    def fetch(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return _packet() if calls == 1 else newer

    raw = json.dumps([_row(mid=1)], ensure_ascii=False)
    _result, replies, whys = _cycle(tmp_path, raw, fetch)
    assert [args[1] for args in replies] == [1]
    assert "scene_changed_before_send" not in whys


def test_cycle_still_holds_self_selected_speech_when_the_floor_moved(tmp_path):
    newer = _packet(seq=2, ts=101.0, mid=2, snippet="секунду, я дополню",
                    matched=False)
    calls = 0

    def fetch(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return _packet(snippet="они спорят про гейты", matched=False) if calls == 1 else newer

    raw = json.dumps([_row(mid=1, addressed_to="group", self_is_addressee="no")],
                     ensure_ascii=False)
    _result, replies, whys = _cycle(tmp_path, raw, fetch)
    assert replies == []
    assert "scene_changed_before_send" in whys
