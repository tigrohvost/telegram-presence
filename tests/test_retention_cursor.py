"""Consumer checkpoints protect memory input across rotation and restarts."""
import json

import pytest

from telegram_presence import inbox


def ingest(box, mid):
    return box.ingest_message(chat='@chat', message_id=mid, sender_id=7,
                              text='synthetic message ' * 20, reply_to_msg_id=None,
                              self_id=100, now=1000.0)


def test_unread_rows_apply_backpressure_then_ack_allows_rotation(tmp_path, monkeypatch):
    cursor = [0]
    box = inbox.GroupInbox(tmp_path, retention_cursor=lambda: cursor[0])
    for mid in range(1, 5):
        assert ingest(box, mid).written
    before = box._spool.read_bytes()
    monkeypatch.setattr(inbox, 'MAX_SPOOL_BYTES', len(before) + 100)
    result = ingest(box, 5)
    assert not result.safe_to_ack and result.reason == 'storage_failure'
    assert box._spool.read_bytes() == before
    cursor[0] = 1  # The host has committed this contiguous prefix durably.
    restarted = inbox.GroupInbox(tmp_path, retention_cursor=lambda: cursor[0])
    assert ingest(restarted, 5).safe_to_ack
    rows = restarted.pending(limit=100)
    assert [r['message_id'] for r in rows] == [2, 3, 4, 5]
    assert [r['spool_seq'] for r in rows[:3]] == [2, 3, 4]
    assert rows[-1]['spool_seq'] > 4
    assert restarted._spool.stat().st_size <= inbox.MAX_SPOOL_BYTES


@pytest.mark.parametrize('bad_cursor', [None, True, -1, '4', 1.5])
def test_invalid_consumer_checkpoint_never_evicts_rows(tmp_path, monkeypatch, bad_cursor):
    box = inbox.GroupInbox(tmp_path, retention_cursor=lambda: bad_cursor)
    assert ingest(box, 1).written
    before = box._spool.read_bytes()
    monkeypatch.setattr(inbox, 'MAX_SPOOL_BYTES', len(before) + 100)
    assert not ingest(box, 2).safe_to_ack
    assert box._spool.read_bytes() == before


def test_checkpoint_read_error_never_evicts_rows(tmp_path, monkeypatch):
    def unavailable():
        raise OSError('checkpoint unavailable')
    box = inbox.GroupInbox(tmp_path, retention_cursor=unavailable)
    assert ingest(box, 1).written
    before = box._spool.read_bytes()
    monkeypatch.setattr(inbox, 'MAX_SPOOL_BYTES', len(before) + 100)
    assert not ingest(box, 2).safe_to_ack
    assert box._spool.read_bytes() == before


def test_legacy_sequences_are_stable_after_rotation(tmp_path, monkeypatch):
    path = tmp_path / inbox.SPOOL_REL
    path.parent.mkdir()
    legacy = [dict(chat='@chat', message_id=i, ts=1000, snippet='synthetic ' * 30)
              for i in range(1, 5)]
    path.write_text(''.join(json.dumps(r) + '\n' for r in legacy))
    box = inbox.GroupInbox(tmp_path, retention_cursor=lambda: 1)
    monkeypatch.setattr(inbox, 'MAX_SPOOL_BYTES', 1800)
    with box._storage_locked():
        box._rotate_locked(incoming_bytes=600)
    assert [r['spool_seq'] for r in box.pending()] == [2, 3, 4]
    assert [r['spool_seq'] for r in inbox.GroupInbox(tmp_path).pending()] == [2, 3, 4]


def test_partial_tail_is_not_consumed_until_newline(tmp_path):
    path = tmp_path / inbox.SPOOL_REL
    path.parent.mkdir()
    path.write_text(json.dumps(dict(chat='@chat', message_id=1, ts=1000, spool_seq=1)))
    box = inbox.GroupInbox(tmp_path)
    assert box.pending(after_seq=0) == []
    with path.open('a') as handle:
        handle.write('\n')
    assert [r['spool_seq'] for r in box.pending(after_seq=0)] == [1]


def test_replayed_complete_tail_is_repaired_before_ack(tmp_path):
    path = tmp_path / inbox.SPOOL_REL
    path.parent.mkdir()
    path.write_text(json.dumps(dict(chat='@chat', message_id=1, ts=1000, spool_seq=1)))
    box = inbox.GroupInbox(tmp_path)
    assert ingest(box, 1).safe_to_ack
    assert path.read_bytes().endswith(b'\n')
    assert [r['message_id'] for r in box.pending()] == [1]


def test_oversize_row_fails_without_deleting_history(tmp_path, monkeypatch):
    box = inbox.GroupInbox(tmp_path)
    assert ingest(box, 1).written
    before = box._spool.read_bytes()
    monkeypatch.setattr(inbox, 'MAX_SPOOL_BYTES', 10)
    assert not ingest(box, 2).safe_to_ack
    assert box._spool.read_bytes() == before
