# Changelog

## 0.8.2 — 2026-12-28

- Keep the addressee across a same-sender burst. A neutral follow-up stays
  with the preceding request when the next message names someone else.
- Separate replies to the same message when their explicit @handles differ.
  A bare agent name retains its `name_only` classification.

## 0.8.1 — 2026-12-26

- Decline command routing when the entity collection has an unsupported
  shape or exceeds 256 entries, even if it contains a bot command. The
  renderer marks the read incomplete. A command-shaped raw preview remains
  excluded from group discussion. Plain commands still work without entities.
- Preserve source cutoffs through inbox normalization and restart. Both
  adapters use `rich_text.inbox_text(message)` to carry completeness and
  known original lengths into the composer. Custom adapters can pass the same
  fields to `GroupInbox.add_message` or `GroupInbox.ingest_message`.
- Add offline checks for ambiguous command formatting and lost cutoff flags.

## 0.8.0 — 2026-12-26

- Recognize complete leading command tokens in the original text or caption.
  Preserve paths, a lone slash, code samples, rich blocks and quoted evidence.
  Both adapters carry `literal_slash` through inbox rotation and restart when
  flattening would turn content into a command. Unmarked legacy rows use the
  token rule. Old ambiguous previews cannot recover lost provenance.
- Add repeatable offline reader checks and opt-in public Bot API discovery.
  Review unrecognized rich types and field changes, even when a synthetic
  text probe succeeds. An unavailable source never counts as a passing check.
- Hosts remain responsible for scheduling, review and deployment. No new
  dependency, background traffic, bot authorization or outbound action.

## 0.7.0 — 2026-12-23

Selected changes from Rain 4.15.348, source revision
`2423b0a7326ba9d72c9bfdd23b6bd8eca429e221`.

- Add a bounded, offline rich-text renderer for both Telegram adapters.
  Separate visible addressing text from quote bodies, hidden links and markup.
- Pass formatted and incomplete messages to the composer. Preserve direct
  parent identity, captions and burst completeness across the inbox and scene.
  A complete addressed message can contribute up to 2,000 decider characters.
- Enforce chat, topic, parent and batch boundaries. Ignore decisions for
  messages outside the batch, including IDs belonging to another topic.
- Reject negative group ACKs, superseded sends and malformed Bot API results.
  Require concrete message receipts from both adapters and keep continuation
  chunks in the forum topic identified by the first receipt.
  Avoid recording response bodies and sender exceptions in diagnostics.
- Exclude private source markers from group memory rows and cover credentials
  in quoted assignments, authorization headers and Telegram bot URLs.
  Replace identifying fixture details with synthetic examples.

Hosts should provide a composer for formatted messages and validate original
sources before passing evidence. An unavailable source defers that reply.
The existing at-least-once retry semantics and Python 3.10+ support remain.

## 0.6.0 — 2026-10-03

Port reusable delivery and retention changes from Rain 4.15.74, source commit
`69b8a79e9641344a1c3f00a35d441d0d9e22d828`.

- Split delivery contracts, ledger transitions, budget accounting, and receipts
  while preserving the public `engage` facade and injected host services.
- Commit group delivery charges in the ACK transaction. Recover caps after a
  lost state save, avoid duplicate charges, preserve legacy counters, and charge
  a delayed background delivery on its actual ACK day.
- Index action receipts incrementally; rebuild after rotation, truncation, or
  cache corruption, and replay unfinished journal lines after completion.
- Add optional `GroupInbox(..., retention_cursor=...)`: retain all unacknowledged
  rows and apply storage backpressure at the byte limit. Preserve legacy
  sequences across rotation; do not consume or ACK an unfinished inbox line.
- Preserve scene holds across daily rollover and close outbox SQLite connections
  promptly, including on transaction failure.

Migration: the first daily budget checkpoint must be durably saved before a
send. A failed save stops delivery with the existing persistence-error fields.
Protected inbox retention is opt-in; every writer sharing a spool must receive
its host's same checkpoint callback. Return the minimum contiguous committed
sequence across required consumers; callback failure blocks eviction.
The memory engine, capture scheduler, and private/operator context remain host-owned.
Validation: 385 synthetic tests, Python 3.10 syntax, sdist/wheel build and isolated
wheel install/import smoke. The package remains stdlib-only.

## 0.5.0 — 2026-10-01

Sync the reusable Telegram presence core with Rain 4.15.59, source commit
`4b14ffd8e41b1e9ee5cdf8f280a163af5a995e15`.

- Add explicit composer reply/abstain/error outcomes. Abstention never publishes
  a fallback; missing attachment or full-text evidence defers without a draft.
- Preserve scoped media, document, and forwarding metadata through both adapters,
  inbox, candidates, and prompts. Separate forwarding provenance from authorship.
- Port shared-name attribution, episode closure, burst anchor validation,
  optional interlocutor/self context, and bounded row-local annotation repair.
- Port per-chat retry deadlines, quick-reply streak escalation, bounded scene
  holds, and exemptions for direct/semantically confirmed addresses.
- Build own conversational turns from actual ACK Telegram IDs; preserve topic
  identity and fold observation/ACK rows without merging distinct sends.
- Retain 12 dated participant notes, invalidate roster cache on atomic replacement,
  expand bounded inbox retention, and expose an opt-in stale reconnect filter.
- Keep the existing fsync/sequence and durable group outbox contracts. Correct
  standalone cycle state injection so chat-scoped media survives validation.
- Preserve custom agent identity without rewriting user message content.

Compatibility: runtime is still stdlib-only, Python 3.10+. Text-returning injected
composers remain compatible. Direct callers of `compose_delegate_reply` must
handle a dictionary for abstention/error; use `parse_delegate_result` to normalize
raw model responses. See both READMEs for migration and host evidence wiring.
Validation: 351 synthetic tests, source syntax validation for Python 3.10, and
built-wheel installation/import smoke. No real chat messages are test fixtures.
