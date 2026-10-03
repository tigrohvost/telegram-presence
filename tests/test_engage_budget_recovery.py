"""Real outbox ACKs survive lost state writes without lost/double charges."""
from copy import deepcopy
import pytest

from telegram_presence import engage_budget as budget, group_delivery as transport
from telegram_presence import engage
from telegram_presence.engage_ledger import prepare_cycle_ledger
from test_engage_multichat import _two_chat_state, _packets, _decision, _assessment


def _cycle(root, stored, save, sends, now=1000.0):
    return engage.run_telegram_engage_cycle(
        drive_root=root, load_state=lambda: deepcopy(stored), save_state=save,
        fetch_candidates=lambda *a, **kw: _packets()['@chata'],
        run_decider=lambda _: _decision(_assessment(1, 'reply', text='synthetic reply')),
        do_reply=lambda *a: sends.append(a) or True,
        do_react=lambda *a: True, notify=lambda _text: None, now=now)


def test_lost_post_delivery_save_recovers_legacy_plus_new_charge(tmp_path):
    stored = _two_chat_state()
    stored['telegram_engage_chats'] = []
    ledger = stored['telegram_engage']
    ledger.update(day_key='1970-01-01', addressed_reply_count_today=5)
    ledger['per_chat']['@chata'].update(day_key='1970-01-01', addressed_count=5)
    saves, sends = [], []
    def save(snapshot):
        saves.append(1)
        if len(saves) == 2:
            raise OSError('synthetic lost state write')
        stored.clear()
        stored.update(deepcopy(snapshot))
    first = _cycle(tmp_path, stored, save, sends)
    assert first['state_persisted'] is False and len(sends) == 1
    for _ in range(3):
        _cycle(tmp_path, stored, save, sends, 1001)
        assert stored['telegram_engage']['addressed_reply_count_today'] == 6
        assert stored['telegram_engage']['per_chat']['@chata']['addressed_count'] == 6
        assert len(sends) == 1


def test_failed_migration_save_stops_before_sending(tmp_path):
    sends = []
    def fail(_):
        raise OSError('state unavailable')
    result = _cycle(tmp_path, _two_chat_state(), fail, sends)
    assert result['state_persisted'] is False and result['retryable_failure']
    assert sends == []


def test_ack_replay_after_missing_audit_does_not_charge_twice(tmp_path, monkeypatch):
    from telegram_presence import engage_delivery
    from telegram_presence.engage_contracts import ActionPlan
    from telegram_presence.engage_ledger import apply_delivery_result
    monkeypatch.setattr(engage_delivery, '_append_action_log', lambda *a: None)
    ledger = prepare_cycle_ledger({}, 1000)
    budget.restore_delivery_budget(tmp_path, ledger)
    chat = ledger['per_chat'].setdefault('@chata', {'day_key': ledger['day_key'],
                                                  'reply_count': 0, 'addressed_count': 0})
    sends = []
    for _ in range(3):
        completed = set()  # Lost audit: the caller cannot filter this intent.
        budget.restore_delivery_budget(tmp_path, ledger)
        result = engage_delivery.apply_action_plans(tmp_path,
            plans=[ActionPlan(1, 'reply', text='synthetic')], chat='@chata', st={},
            led=ledger, pcd=chat, now=1000, owner=1, completed_actions=completed,
            cand_by_id={}, addressed_ids=set(), do_reply=lambda *a: sends.append(a) or True,
            do_react=lambda *a: True, notify=lambda *a: None)
        apply_delivery_result(ledger, chat, completed, set(), result, chat='@chata', now=1000)
        budget.restore_delivery_budget(tmp_path, ledger)
        assert ledger['reply_count_today'] == chat['reply_count'] == 1
        assert len(sends) == 1


@pytest.mark.parametrize('action,addressed,counter', [
    ('reply', False, 'reply_count_today'), ('reply', True, 'addressed_reply_count_today'),
    ('react', False, 'react_count_today')])
def test_charge_is_durable_without_best_effort_action_log(tmp_path, action, addressed, counter):
    ledger = prepare_cycle_ledger({}, 1000)
    assert budget.restore_delivery_budget(tmp_path, ledger)
    checkpoint = deepcopy(ledger)
    sent = []
    for _ in range(2):
        transport.deliver_group_action(tmp_path, chat='@chata', msg_id=1, action=action,
            payload='synthetic', sender=lambda *a: sent.append(a) or True,
            accounting_day='1970-01-01', addressed=addressed)
    assert len(sent) == 1
    assert not budget.restore_delivery_budget(tmp_path, checkpoint)
    assert checkpoint[counter] == 1
    assert not budget.restore_delivery_budget(tmp_path, checkpoint)
    assert checkpoint[counter] == 1
    next_day = prepare_cycle_ledger({'telegram_engage': checkpoint}, 86400 + 1000)
    assert budget.restore_delivery_budget(tmp_path, next_day)
    assert all(next_day[name] == 0 for name in budget.COUNTERS.values())


def test_ack_and_charge_rollback_together(tmp_path, monkeypatch):
    original = budget.acknowledge_charge
    def fail(conn, action_id, **kwargs):
        original(conn, action_id, **kwargs)
        raise OSError('synthetic ACK transaction failure')
    monkeypatch.setattr(budget, 'acknowledge_charge', fail)
    with pytest.raises(OSError):
        transport.deliver_group_action(tmp_path, chat='@chata', msg_id=1, action='reply',
            payload='synthetic', sender=lambda *a: True, accounting_day='1970-01-01')
    box = transport.GroupActionOutbox(tmp_path)
    record = box.enqueue('@chata', 1, 'reply', 'same intent')
    assert record.status == 'sending'
    assert budget.delivery_charges(tmp_path, '1970-01-01') == []


def test_legacy_receipts_recover_missing_count_without_double_counting(tmp_path):
    from telegram_presence.engage_receipts import _append_action_log
    for _ in range(2):
        _append_action_log(tmp_path, {'ts': 1000, 'chat': '@CHATA', 'message_id': 1,
                                    'action': 'reply', 'addressed': True})
    ledger = prepare_cycle_ledger({}, 1000)
    assert budget.restore_delivery_budget(tmp_path, ledger)
    assert ledger['addressed_reply_count_today'] == 1
    assert ledger['per_chat']['@chata']['addressed_count'] == 1
    assert not budget.restore_delivery_budget(tmp_path, ledger)
    assert ledger['addressed_reply_count_today'] == 1


def test_drain_after_midnight_charges_ack_day_once(tmp_path):
    box = transport.GroupActionOutbox(tmp_path, now=lambda: 86390)
    record = box.enqueue('@chata', 1, 'reply', 'synthetic')
    with box._connect() as conn:
        budget.register_charge(conn, record, '1970-01-01', True)
    # A restarted dispatcher owns the pending intent on the next UTC day.
    restarted = transport.GroupActionOutbox(tmp_path, now=lambda: 86410)
    restarted.deliver(record.action_id, lambda *a: True)
    assert budget.delivery_charges(tmp_path, '1970-01-01') == []
    assert len(budget.delivery_charges(tmp_path, '1970-01-02')) == 1
    restarted = transport.GroupActionOutbox(tmp_path, now=lambda: 172810)
    restarted.deliver(record.action_id, lambda *a: pytest.fail('duplicate send'))
    assert len(budget.delivery_charges(tmp_path, '1970-01-02')) == 1
    assert budget.delivery_charges(tmp_path, '1970-01-03') == []


def test_legacy_ack_replay_does_not_add_to_migrated_offset(tmp_path):
    box = transport.GroupActionOutbox(tmp_path)
    record = box.enqueue('@chata', 1, 'reply', 'synthetic')
    box.deliver(record.action_id, lambda *a: True)
    ledger = prepare_cycle_ledger({}, 1000)
    ledger['reply_count_today'] = 3
    budget.restore_delivery_budget(tmp_path, ledger)
    result = transport.deliver_group_action(tmp_path, chat='@chata', msg_id=1, action='reply',
        payload='new wording', sender=lambda *a: pytest.fail('duplicate send'),
        accounting_day='1970-01-01', return_record=True)
    assert result['budget_already_charged']
    budget.restore_delivery_budget(tmp_path, ledger)
    assert ledger['reply_count_today'] == 3


def test_missing_all_audit_rows_at_cap_still_advances_cursor(tmp_path, monkeypatch):
    from telegram_presence import engage_delivery
    monkeypatch.setattr(engage_delivery, '_append_action_log', lambda *a: None)
    monkeypatch.setattr(transport, '_record_own_reply', lambda *a: None)
    stored = _two_chat_state()
    stored['telegram_engage_chats'] = []
    stored['telegram_engage_addressed_daily_cap'] = 1
    saves, sends = [], []
    def save(snapshot):
        saves.append(1)
        if len(saves) == 2:
            raise OSError('synthetic lost state')
        stored.clear()
        stored.update(deepcopy(snapshot))
    _cycle(tmp_path, stored, save, sends)
    _cycle(tmp_path, stored, save, sends, 1001)
    assert len(sends) == 1
    assert stored['telegram_engage']['addressed_reply_count_today'] == 1
    assert stored['telegram_engage']['per_chat']['@chata']['spool_consumed_ts'] == 100.0


def test_group_outbox_closes_connections_without_waiting_for_gc(tmp_path, monkeypatch):
    import sqlite3
    connections = []
    original = sqlite3.connect
    def connect(*args, **kwargs):
        conn = original(*args, **kwargs)
        connections.append(conn)  # Keep them alive: GC cannot hide a leak.
        return conn
    monkeypatch.setattr(transport.sqlite3, 'connect', connect)
    box = transport.GroupActionOutbox(tmp_path)
    row = box.enqueue('@chata', 1, 'reply', 'synthetic')
    box.deliver(row.action_id, lambda *args: True)
    for conn in connections:
        with pytest.raises(sqlite3.ProgrammingError, match='closed'):
            conn.execute('SELECT 1')


def test_day_roll_preserves_scene_hold_deadline():
    ledger = prepare_cycle_ledger({}, 1000)
    ledger['scene_holds'] = {'@chata:1': 86300}
    next_day = prepare_cycle_ledger({'telegram_engage': ledger}, 86401)
    assert next_day['scene_holds'] == {'@chata:1': 86300}
