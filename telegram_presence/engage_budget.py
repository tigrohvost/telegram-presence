"""Durable delivery charges; state counters are a recoverable projection.

Charge records commit in the outbox's ACK transaction and survive terminal
outbox pruning. The once-per-day legacy offset must be saved before delivery.
"""
from __future__ import annotations

from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3

from telegram_presence.inbox import canonical_chat_peer

COUNTERS = {'reply': 'reply_count_today', 'addressed': 'addressed_reply_count_today',
            'react': 'react_count_today'}
CHAT_COUNTERS = {'reply': 'reply_count', 'addressed': 'addressed_count'}


def init_schema(conn: sqlite3.Connection) -> None:
    conn.execute('CREATE TABLE IF NOT EXISTS engage_delivery_charges ('
                 'action_id TEXT PRIMARY KEY, chat TEXT NOT NULL, msg_id INTEGER NOT NULL, '
                 'action TEXT NOT NULL, day TEXT NOT NULL, bucket TEXT NOT NULL, '
                 'charged INTEGER NOT NULL DEFAULT 0)')
    conn.execute('CREATE INDEX IF NOT EXISTS engage_charge_day '
                 'ON engage_delivery_charges(day,charged,chat,bucket)')
    conn.execute('CREATE INDEX IF NOT EXISTS engage_charge_chat '
                 'ON engage_delivery_charges(chat,charged)')


def register_charge(conn: sqlite3.Connection, record, day: str, addressed: bool) -> bool:
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError('invalid engagement budget day')
    bucket = 'react' if record.action == 'react' else 'addressed' if addressed else 'reply'
    previous = conn.execute('SELECT charged FROM engage_delivery_charges WHERE action_id=?',
                            (record.action_id,)).fetchone()
    if previous is None and record.status == 'acked':
        # Pre-migration ACKs belong to the persisted legacy offset. Registering
        # them on replay would charge the same historical delivery again.
        return True
    conn.execute(
        'INSERT INTO engage_delivery_charges(action_id,chat,msg_id,action,day,bucket,charged) '
        'VALUES(?,?,?,?,?,?,?) ON CONFLICT(action_id) DO UPDATE SET '
        'day=excluded.day,bucket=excluded.bucket WHERE engage_delivery_charges.charged=0',
        (record.action_id, record.chat, record.msg_id, record.action, day, bucket,
         int(record.status == 'acked')),
    )
    return bool(previous and previous[0])


def acknowledge_charge(conn: sqlite3.Connection, action_id: str, *, day: str = '') -> None:
    conn.execute('UPDATE engage_delivery_charges SET charged=1, '
                 "day=CASE WHEN ?='' THEN day ELSE ? END WHERE action_id=? AND charged=0",
                 (day, day, action_id))


def completed_delivery_keys(drive_root, chat: str) -> set[tuple[str, int, str]]:
    path = (Path(drive_root) / 'state/telegram_group_delivery.sqlite3').resolve()
    if not path.exists():
        return set()
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=10)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='engage_delivery_charges'").fetchone():
            return set()
        return set(conn.execute('SELECT chat,msg_id,action FROM engage_delivery_charges '
                                'WHERE charged=1 AND chat=?', (canonical_chat_peer(chat),)))


def delivery_charges(drive_root, day: str) -> list[dict]:
    path = (Path(drive_root) / 'state' / 'telegram_group_delivery.sqlite3').resolve()
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                              "AND name='engage_delivery_charges'").fetchone()
        if not exists:
            return []  # Older outboxes acquire the table before their next send.
        return [dict(row) for row in conn.execute(
            'SELECT chat,msg_id,action,bucket FROM engage_delivery_charges '
            'WHERE day=? AND charged=1', (day,))]


def _counts(rows: list[dict]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    seen = set()
    for row in rows:
        chat = canonical_chat_peer(row['chat'])
        key = (chat, int(row['msg_id']), row['action'])
        if key in seen:
            continue
        seen.add(key)
        entry = counts.setdefault(chat, dict.fromkeys(COUNTERS, 0))
        entry[row['bucket']] += 1
    return counts


def _legacy_rows(drive_root, day: str) -> list[dict]:
    from telegram_presence.engage_receipt_index import receipt_index
    with receipt_index(drive_root) as conn:
        return [dict(zip(('chat', 'msg_id', 'action', 'bucket'), row)) for row in conn.execute(
            'SELECT chat,mid,action,bucket FROM budget WHERE day=?', (day,))]


def restore_delivery_budget(drive_root, ledger: dict) -> bool:
    """Repair counters before admission; True requires a durable migration save."""
    day = ledger['day_key']
    rows = delivery_charges(drive_root, day)
    current = _counts(rows)
    basis = ledger.get('delivery_budget_basis')
    initialized = not isinstance(basis, dict) or basis.get('day') != day
    if initialized:
        # Outbox data wins for overlapping receipts. Legacy counters may also
        # contain deliveries whose old best-effort audit was never written.
        historical = _counts(rows + _legacy_rows(drive_root, day))
        pc = ledger.setdefault('per_chat', {})
        offsets = {}
        for chat in set(pc) | set(historical) | set(current):
            entry = pc.setdefault(chat, {'day_key': day, 'reply_count': 0, 'addressed_count': 0})
            offsets[chat] = {}
            for bucket, counter in CHAT_COUNTERS.items():
                observed = historical.get(chat, {}).get(bucket, 0)
                before = int(entry.get(counter) or 0) if entry.get('day_key') == day else 0
                offsets[chat][bucket] = max(before, observed) - current.get(chat, {}).get(bucket, 0)
        totals = {}
        for bucket, counter in COUNTERS.items():
            observed = sum(entry[bucket] for entry in historical.values())
            totals[bucket] = max(int(ledger.get(counter) or 0), observed) - sum(
                entry[bucket] for entry in current.values())
        basis = ledger['delivery_budget_basis'] = {'day': day, 'global': totals, 'per_chat': offsets}
    for bucket, counter in COUNTERS.items():
        expected = basis['global'][bucket] + sum(entry[bucket] for entry in current.values())
        ledger[counter] = max(int(ledger.get(counter) or 0), expected)
    pc = ledger.setdefault('per_chat', {})
    for chat in set(current) | set(basis['per_chat']):
        entry = pc.setdefault(chat, {'day_key': day, 'reply_count': 0, 'addressed_count': 0})
        if entry.get('day_key') != day:
            entry.update(day_key=day, reply_count=0, addressed_count=0)
        for bucket, counter in CHAT_COUNTERS.items():
            expected = basis['per_chat'].get(chat, {}).get(bucket, 0) + current.get(chat, {}).get(bucket, 0)
            entry[counter] = max(int(entry.get(counter) or 0), expected)
    return initialized
