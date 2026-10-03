import json
from pathlib import Path

from telegram_presence.group_events import sent_reply_rows
from telegram_presence import engage_receipt_index as index
from telegram_presence.engage_receipts import ACTION_LOG_REL, _completed_action_keys, _own_reply_rows


def journal(root, rows, mode='w'):
    path = root / ACTION_LOG_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode) as handle:
        for row in rows:
            handle.write(json.dumps(row) + '\n')
    return path


def reply(mid, **kwargs):
    return dict(ts=1000, chat='@CHATA', message_id=mid, action='reply', text=f'synthetic-{mid}', **kwargs)


def test_incremental_folding_matches_history_without_rereading_prefix(tmp_path, monkeypatch):
    rows = [reply(1, action_id='a'), reply(2, action_id='b')]
    journal(tmp_path, rows)
    assert _own_reply_rows(tmp_path, '@chata') == sent_reply_rows(rows)
    processed = []
    original = index._record
    def record(conn, row, seq):
        processed.append(row)
        return original(conn, row, seq)
    monkeypatch.setattr(index, '_record', record)
    update = {**reply(1, action_id='a'), 'action': 'reply_sent', 'ts': 1100, 'telegram_message_ids': [99]}
    rows.append(update)
    journal(tmp_path, [update], 'a')
    assert _own_reply_rows(tmp_path, '@chata') == sent_reply_rows(rows)
    assert _own_reply_rows(tmp_path, '@chata', 1) == sent_reply_rows(rows)[-1:]
    assert processed == [update]
    assert _completed_action_keys(tmp_path, '@chata') == {('@chata', 1, 'reply'), ('@chata', 2, 'reply')}


def test_partial_tail_malformed_and_non_object_rows(tmp_path):
    path = journal(tmp_path, [reply(1), [], None])
    with path.open('a') as handle:
        handle.write('{bad}\n' + json.dumps(reply(2))[:-2])
    assert len(_own_reply_rows(tmp_path, '@chata')) == 1
    with path.open('a') as handle:
        handle.write(json.dumps(reply(2))[-2:] + '\n')
    assert len(_own_reply_rows(tmp_path, '@chata')) == 2
    assert len(_own_reply_rows(tmp_path, '@chata')) == 2


def test_rotation_truncation_same_size_rewrite_and_cache_loss_rebuild(tmp_path):
    path = journal(tmp_path, [reply(1), reply(2)])
    assert len(_own_reply_rows(tmp_path, '@chata')) == 2
    journal(tmp_path, [reply(3)])
    assert _own_reply_rows(tmp_path, '@chata') == sent_reply_rows([reply(3)])
    journal(tmp_path, [reply(4)])  # same length, different content
    assert _own_reply_rows(tmp_path, '@chata') == sent_reply_rows([reply(4)])
    path.rename(path.with_suffix('.old'))
    journal(tmp_path, [reply(5)])
    assert _own_reply_rows(tmp_path, '@chata') == sent_reply_rows([reply(5)])
    (tmp_path / index.INDEX_REL).write_bytes(b'broken SQLite fixture')
    assert _own_reply_rows(tmp_path, '@chata') == sent_reply_rows([reply(5)])
    assert list((tmp_path / 'state').glob('*.corrupt-*'))


def test_legacy_missing_chat_and_terminal_actions(tmp_path):
    journal(tmp_path, [{'message_id': 1, 'action': 'remember'},
                       {'chat': '@Other', 'message_id': 2, 'action': 'react'},
                       {'chat': '@CHATA', 'message_id': 3, 'action': 'dead_letter', 'terminal_action': 'reply'}])
    assert _completed_action_keys(tmp_path, '@chata') == {('@chata', 1, 'remember'), ('@chata', 3, 'reply')}
    assert _completed_action_keys(tmp_path, '@other') == {('@other', 1, 'remember'), ('@other', 2, 'react')}


def test_large_history_queries_consume_only_new_lines(tmp_path, monkeypatch):
    journal(tmp_path, [reply(mid, action_id=f'a-{mid}') for mid in range(10000)])
    assert len(_own_reply_rows(tmp_path, '@chata')) == 30
    count = 0
    original = index._record
    def record(*args):
        nonlocal count
        count += 1
        return original(*args)
    monkeypatch.setattr(index, '_record', record)
    for mid in range(10000, 10010):
        journal(tmp_path, [reply(mid)], 'a')
        assert len(_own_reply_rows(tmp_path, '@chata', 5)) == 5
        assert len(_completed_action_keys(tmp_path, '@chata')) == mid + 1
    assert count == 10


def test_projection_failure_rolls_back_checkpoint_and_recovers(tmp_path, monkeypatch):
    import pytest
    rows = [reply(1), reply(2)]
    journal(tmp_path, rows)
    original = index._record
    def fail(conn, row, seq):
        original(conn, row, seq)
        if row['message_id'] == 2:
            raise OSError('synthetic disk failure')
    monkeypatch.setattr(index, '_record', fail)
    with pytest.raises(OSError, match='synthetic'):
        _own_reply_rows(tmp_path, '@chata')
    monkeypatch.setattr(index, '_record', original)
    assert _own_reply_rows(tmp_path, '@chata') == sent_reply_rows(rows)


def test_append_during_snapshot_is_consumed_on_next_read(tmp_path, monkeypatch):
    journal(tmp_path, [reply(1)])
    original = index._record
    def append(conn, row, seq):
        original(conn, row, seq)
        journal(tmp_path, [reply(2)], 'a')
    monkeypatch.setattr(index, '_record', append)
    assert len(_own_reply_rows(tmp_path, '@chata')) == 1
    monkeypatch.setattr(index, '_record', original)
    assert _own_reply_rows(tmp_path, '@chata') == sent_reply_rows([reply(1), reply(2)])
