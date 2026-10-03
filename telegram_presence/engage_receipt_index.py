"""Recoverable projection of the append-only engagement receipt journal.

The journal remains authoritative. Steady-state reads inspect its stat and two
small boundary blocks, then consume only complete newly appended lines. Rotation,
truncation, or an observed rewrite rebuilds the cache. Arbitrary edits inside an
old prefix during an append are outside the journal's append-only contract.
"""
from __future__ import annotations

from contextlib import closing, contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import threading
import uuid

try:
    import fcntl
except ImportError:  # Windows: same-process serialization only, as in inbox.
    fcntl = None

from telegram_presence.inbox import canonical_chat_peer

INDEX_REL = Path('state/telegram_engage_receipts.sqlite3')
_TABLES = ('completed', 'budget', 'own', 'own_ids', 'own_legacy')
_LOCK = threading.RLock()


def _corrupt_database(exc):
    # sqlite_errorcode is available only on Python 3.11+.
    code = getattr(exc, 'sqlite_errorcode', None)
    if code is not None:
        return (code & 0xff) in (11, 26)  # SQLITE_CORRUPT, SQLITE_NOTADB
    return str(exc) in ('database disk image is malformed', 'file is not a database')


def _schema(conn):
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS checkpoint (id INTEGER PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS completed (
            chat TEXT, mid INTEGER, action TEXT, PRIMARY KEY(chat,mid,action));
        CREATE TABLE IF NOT EXISTS budget (
            chat TEXT, mid INTEGER, action TEXT, day TEXT, bucket TEXT,
            PRIMARY KEY(chat,mid,action,day));
        CREATE INDEX IF NOT EXISTS budget_day ON budget(day);
        CREATE TABLE IF NOT EXISTS own (seq INTEGER PRIMARY KEY, chat TEXT, value TEXT);
        CREATE INDEX IF NOT EXISTS own_chat ON own(chat,seq);
        CREATE TABLE IF NOT EXISTS own_ids (chat TEXT, aid TEXT, seq INTEGER, PRIMARY KEY(chat,aid));
        CREATE TABLE IF NOT EXISTS own_legacy (chat TEXT, key TEXT, seq INTEGER, PRIMARY KEY(chat,key));
    ''')


def _fold_reply(conn, row, seq):
    chat = canonical_chat_peer(row.get('chat'))
    if not chat or not str(row.get('text') or '').strip():
        return
    aid = str(row.get('action_id') or '')
    key = json.dumps([row.get('message_id'), str(row['text'])], ensure_ascii=False)
    found = conn.execute('SELECT seq FROM own_ids WHERE chat=? AND aid=?', (chat, aid)).fetchone() if aid else None
    if found is None:
        previous = conn.execute('SELECT seq FROM own_legacy WHERE chat=? AND key=?', (chat, key)).fetchone()
        if previous:
            prior = json.loads(conn.execute('SELECT value FROM own WHERE seq=?', previous).fetchone()[0])
            if prior['action'] != row['action'] and not (aid and prior.get('action_id')):
                found = previous
    if found:
        seq = found[0]
        prior = json.loads(conn.execute('SELECT value FROM own WHERE seq=?', (seq,)).fetchone()[0])
        row = {**prior, **row}
        if prior['action'] == 'reply_sent':
            row['ts'] = prior['ts']
    conn.execute('INSERT OR REPLACE INTO own VALUES(?,?,?)', (seq, chat, json.dumps(row, ensure_ascii=False)))
    conn.execute('INSERT OR REPLACE INTO own_legacy VALUES(?,?,?)', (chat, key, seq))
    if aid:
        conn.execute('INSERT OR REPLACE INTO own_ids VALUES(?,?,?)', (chat, aid, seq))


def _record(conn, row, seq):
    if not isinstance(row, dict):
        return
    action = str(row.get('action') or '')
    chat = canonical_chat_peer(row.get('chat'))
    mid = row.get('message_id')
    terminal = str(row.get('terminal_action') or '') if action == 'dead_letter' else action
    if action == 'dead_letter' and terminal not in {'reply', 'react'}:
        terminal = ''
    if isinstance(mid, int) and terminal in {'reply', 'react', 'notify_owner', 'remember', 'remember_entity'}:
        conn.execute('INSERT OR IGNORE INTO completed VALUES(?,?,?)', (chat, mid, terminal))
    if action in {'reply', 'react'} and isinstance(mid, int) and chat:
        try:
            day = time.strftime('%Y-%m-%d', time.gmtime(float(row.get('ts') or 0)))
        except (ValueError, TypeError, OverflowError):
            day = ''
        if day:
            bucket = 'react' if action == 'react' else 'addressed' if row.get('addressed') else 'reply'
            conn.execute('INSERT OR IGNORE INTO budget VALUES(?,?,?,?,?)', (chat, mid, action, day, bucket))
    if action in {'reply', 'reply_sent'}:
        _fold_reply(conn, row, seq)


def _boundary(handle, offset):
    handle.seek(0)
    first = handle.read(min(offset, 4096))
    handle.seek(max(0, offset - 4096))
    last = handle.read(min(offset, 4096))
    return hashlib.sha256(first + last).hexdigest()


def _sync(conn, path):
    checkpoint = conn.execute('SELECT value FROM checkpoint WHERE id=1').fetchone()
    old = json.loads(checkpoint[0]) if checkpoint else {}
    try:
        handle = path.open('rb')
    except FileNotFoundError:
        handle = None
    with closing(handle) if handle else nullcontext():
        stat = os.fstat(handle.fileno()) if handle else None
        size = stat.st_size if stat else 0
        identity = [stat.st_dev, stat.st_ino] if stat else []
        offset = int(old.get('offset', 0))
        boundary = _boundary(handle, offset) if handle and size >= offset else ''
        rewrite = (identity != old.get('identity') or size < offset
                   or boundary != old.get('boundary')
                   or (size == old.get('size') and stat and stat.st_mtime_ns != old.get('mtime')))
        if rewrite:
            for table in _TABLES:
                conn.execute('DELETE FROM ' + table)
            offset = 0
        if handle:
            handle.seek(offset)
            while handle.tell() < size:
                line = handle.readline(size - handle.tell())
                if not line.endswith(b'\n'):
                    break
                offset = handle.tell()
                try:
                    row = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                _record(conn, row, offset)
        new = dict(identity=identity, offset=offset, size=size,
                   mtime=stat.st_mtime_ns if stat else 0,
                   boundary=_boundary(handle, offset) if handle else '')
        conn.execute('INSERT OR REPLACE INTO checkpoint VALUES(1,?)', (json.dumps(new),))


@contextmanager
def receipt_index(drive_root):
    from telegram_presence.engage_receipts import ACTION_LOG_REL
    root = Path(drive_root)
    path = root / INDEX_REL
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Also serializes cache replacement after corruption across processes.
    with _LOCK, (path.parent / (path.name + '.lock')).open('a') as lock:
        if fcntl is not None:
            fcntl.flock(lock, fcntl.LOCK_EX)
        for attempt in range(2):
            conn = None
            try:
                conn = sqlite3.connect(path, timeout=10)
                os.chmod(path, 0o600)
                _schema(conn)
                with conn:
                    conn.execute('BEGIN IMMEDIATE')
                    _sync(conn, root / ACTION_LOG_REL)
                break
            except sqlite3.DatabaseError as exc:
                if conn is not None:
                    conn.close()
                if attempt or not _corrupt_database(exc):
                    raise
                path.rename(path.with_suffix('.corrupt-' + uuid.uuid4().hex))
            except BaseException:
                if conn is not None:
                    conn.close()
                raise
        with closing(conn):
            yield conn
