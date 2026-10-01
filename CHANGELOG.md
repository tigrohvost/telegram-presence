# Changelog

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
