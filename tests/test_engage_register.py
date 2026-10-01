"""Quick-streak register guard (2026-08-17 register-collapse fix).

Unit tests for supervisor/engage_register plus its wiring through
telegram_engage.apply_depth_policy: after QUICK_STREAK_LIMIT consecutive
undelegated replies in one chat, the next reply routes through the deep
composer, and the guard fails toward "no streak" on malformed rows.
"""
from __future__ import annotations

from telegram_presence import engage as te
from telegram_presence.engage import (
    QUICK_STREAK_LIMIT, QUICK_STREAK_WINDOW_SECONDS, quick_streak,
)

NOW = 1_000_000.0


def _row(ts, delegated=False):
    row = {"action": "reply", "ts": ts, "text": "x", "chat": "@c"}
    if delegated:
        row["delegated"] = True
    return row


def _cand(mid, snippet, *, addressed=True, kind="mention"):
    return te.Candidate(mid, addressed, snippet, sender_id=7,
                        sender_username="u7", addressed_kind=kind, ts=NOW)


# --- pure streak accounting ---

def test_streak_empty_and_none():
    assert quick_streak([], NOW) == 0
    assert quick_streak(None, NOW) == 0


def test_streak_counts_consecutive_undelegated():
    rows = [_row(NOW - 300), _row(NOW - 200), _row(NOW - 100)]
    assert quick_streak(rows, NOW) == 3


def test_streak_stops_at_delegated_row():
    rows = [_row(NOW - 300), _row(NOW - 200, delegated=True), _row(NOW - 100)]
    assert quick_streak(rows, NOW) == 1


def test_streak_ignores_rows_outside_window():
    rows = [_row(NOW - QUICK_STREAK_WINDOW_SECONDS - 5), _row(NOW - 100)]
    assert quick_streak(rows, NOW) == 1


def test_streak_fails_toward_zero_on_missing_ts():
    rows = [{"action": "reply", "text": "x"}, _row(NOW - 100)]
    assert quick_streak(rows, NOW) == 1
    assert quick_streak([{"action": "reply", "text": "x"}], NOW) == 0


# --- wiring through apply_depth_policy ---

def test_streak_routes_next_quip_to_composer():
    rows = [_row(NOW - 200), _row(NOW - 100)]
    assert QUICK_STREAK_LIMIT == 2  # rows above form exactly one full streak
    plans = [te.ActionPlan(1, "reply", text="ага)", want="yes", depth="quick")]
    out, trace = te.apply_depth_policy(
        plans, cand_by_id={1: _cand(1, "ну и дела")}, addressed_ids={1},
        own_rows=rows, now=NOW)
    assert out[0].action == "delegate"
    assert trace[0]["why"] == "quick_streak"
    assert out[0].text == "ага)"  # draft rides along as the composer fallback


def test_streak_below_limit_keeps_light_reply():
    rows = [_row(NOW - 100)]
    plans = [te.ActionPlan(1, "reply", text="ага)", want="yes", depth="quick")]
    out, trace = te.apply_depth_policy(
        plans, cand_by_id={1: _cand(1, "ну и дела")}, addressed_ids={1},
        own_rows=rows, now=NOW)
    assert out[0].action == "reply" and trace == []


def test_streak_promotes_once_then_lets_banter_continue():
    rows = [_row(NOW - 200), _row(NOW - 100)]
    plans = [
        te.ActionPlan(1, "reply", text="раз)", want="yes", depth="quick"),
        te.ActionPlan(2, "reply", text="два)", want="yes", depth="quick"),
    ]
    out, _ = te.apply_depth_policy(
        plans, cand_by_id={1: _cand(1, "оп"), 2: _cand(2, "оп-оп")},
        addressed_ids={1, 2}, own_rows=rows, now=NOW)
    assert [p.action for p in out] == ["delegate", "reply"]


def test_composer_reply_breaks_streak():
    rows = [_row(NOW - 300), _row(NOW - 200), _row(NOW - 100, delegated=True)]
    plans = [te.ActionPlan(1, "reply", text="ага)", want="yes", depth="quick")]
    out, trace = te.apply_depth_policy(
        plans, cand_by_id={1: _cand(1, "ну и дела")}, addressed_ids={1},
        own_rows=rows, now=NOW)
    assert out[0].action == "reply" and trace == []
