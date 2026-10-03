"""Engage caps and thresholds for the Telegram engagement organ.

Extracted from supervisor/telegram_engage.py on 2026-08-06 (module-size
ratchet). Pure numbers; behavior and their rationale comments move with
them. telegram_engage re-exports every name.
"""
from __future__ import annotations

ENGAGE_THROTTLE_SECONDS = 300          # adapter throttle (how often the organ may look)
ENGAGE_RETRY_BACKOFF_BASE_SECONDS = 15
ENGAGE_DECIDER_CALLS_PER_CHAT = 4
ENGAGE_DECIDER_CALLS_PER_CYCLE = 8
ENGAGE_DECIDER_CANDIDATES_PER_CALL = 8
ENGAGE_TOPIC_INVALID_MAX_ATTEMPTS = 3
ENGAGE_WAIT_MAX_ATTEMPTS = 3
# A min-gap pause holds an outward action for reconsideration instead of
# discarding it; this bounds the hold in wall-clock so a topic cursor can never
# be pinned. Must exceed ENGAGE_MIN_GAP_SECONDS: an attempt budget looked
# equivalent and dropped messages within seconds while a backlog drained.
ENGAGE_AUTONOMY_DEFER_MAX_SECONDS = 900
# Pre-send scene revalidation holds a composed reply when newer turns landed in
# its topic. In a busy topic that recheck can defer the same reply every cycle:
# on 2026-08-18 an addressed question (topic 898) was re-decided for ~15
# minutes, never sent, and the batch died in quarantine. Like the autonomy
# defer budget above, the bound is wall-clock, not attempts — cycles run
# back-to-back while a backlog drains, so attempt counts burn out in a minute.
ENGAGE_SCENE_HOLD_MAX_SECONDS = 240
ENGAGE_MIN_GAP_SECONDS = 120           # min gap between outward actions (anti-spam)
ENGAGE_REPLY_DAILY_CAP = 8
ENGAGE_REACT_DAILY_CAP = 3
# Addressed replies are demand-driven (people talking TO the agent): the old cap of
# 20/day was exhausted in the wild (2026-07-08), leaving direct questions
# unanswered. Unaddressed/proactive caps stay tight — that is the spam vector.
ENGAGE_ADDRESSED_REPLY_DAILY_CAP = 40
PER_CHAT_REPLY_DAILY_CAP = 3
PER_CHAT_ADDRESSED_REPLY_DAILY_CAP = 12
ENGAGE_ADDRESSED_REPLIES_PER_CYCLE = 3
ENGAGE_MAX_REPLY_CHARS = 600
ENGAGE_REMEMBER_PER_CYCLE = 2
# 2026-08-17: raised 2 -> 3. The depth policy now promotes unaddressed
# substantive replies and quick-streak breakers to the composer; at 2 those
# promotions fell back to raw light drafts in the same cycle they were meant
# to fix (the register-collapse day: composer share 7% of sent replies).
DELEGATE_PER_CYCLE = 3
EMOJI_ALLOWLIST = ("👍", "🔥", "❤️", "😁", "🤔", "👀", "🙏")
# A substantive addressed question is routed to the delegate composer even when
# the light decider chose a plain reply: the decider under-delegated in the wild
# (1 of 72 replies over 2026-07-01..08 went deep).
SUBSTANTIVE_MIN_CHARS = 180
SUBSTANTIVE_QUESTION_MIN_CHARS = 60
