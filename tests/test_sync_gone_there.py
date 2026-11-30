"""#798: a set left as 'Gone there' stays that way and is never re-added by default.

The sync pair, baseline and plans are built through the real `plan_pull`, `plan_send`, `_compare`,
`_baseline` and `apply_send` functions; only the store, the site and the plan file are held in
memory here, in the same shape the sync tests use (a fetch triple, a `kept` bucket and a plan).
"""
import contextlib
from unittest.mock import patch

from jinja2 import Template

from brickwork.core import sync
from brickwork.core.sync import run

ITEM = 1
KEY = 'owned:1'
NUMBER = '1234-1'
WISH_LIST = 'default'


class _Client:
    """The send side of a sync pair: every call goes through, so the row is 'sent'."""

    def send(self, row, link, state):
        return 'sent'


def _remote(owned, per_list=None):
    return dict(owned=dict(owned), wanted={}, per_list=per_list, all_list_ids=set())


def _row(remote, here, **extra):
    """One comparison row of the owned set S, as `_compare` builds it."""
    row = dict(key=KEY, kind='owned', item_id=ITEM, number=NUMBER, name='Set S', remote_no=NUMBER,
               remote=remote, here=here, baseline_remote=1, baseline_here=1,
               kept=False, kept_gone=False, action=None, tickable=False)
    row.update(extra)
    return row


@contextlib.contextmanager
def sync_pair(baseline=None, here=None, removal=None):
    """A sync pair: an in-memory sync_state, the collection's owned counts, and no remote calls.
    Yields the state so a test can read the baseline an applied pull or send wrote."""
    here = dict(here if here is not None else {ITEM: 1})
    state = {'baseline': baseline, 'link': {}, 'last_pull': None, 'last_send': None}

    def setting(db, source, name, default=None):
        value = state.get(name)
        return default if value is None else value

    def put(db, source, name, value):
        state[name] = value

    patches = [
        patch.object(sync, '_setting', setting),
        patch.object(sync, '_put', put),
        patch.object(sync, '_save_plan', lambda db, plan: plan),
        patch.object(sync, '_store_plan', lambda db, plan: None),
        patch.object(sync, '_here_owned', lambda db: dict(here)),
        patch.object(sync, '_here_wanted', lambda db, wish_list: {}),
        patch.object(sync, 'translate', lambda db, numbers: {n: ITEM for n in numbers}),
        patch.object(sync, '_names', lambda db, item_ids: {ITEM: (NUMBER, 'Set S')}),
        patch.object(sync, '_wishlist_names', lambda db: {}),
        patch.object(sync, '_legacy', lambda source, link: None),
        patch.object(sync, '_is_set', lambda db, item_id: True),
        patch.object(sync, 'lost_parts_on', lambda db, source: False),
        # plan_pull reads the rule and plans the Lost Parts section even when the switch is off;
        # both need the database, which this pair holds in memory instead.
        patch.object(sync.lost_parts, 'rule', lambda db: 'per_part'),
        patch.object(sync.lost_parts, 'plan_section',
                     lambda db, read, owned, translate, **kw: dict(on=False, rule='per_part', status='off',
                                                                   sets=[], unmatched_sets=[], unreadable=[], clearing=[], summary={})),
        patch.object(sync, 'audit', lambda *args, **kwargs: None),
        patch.object(sync, 'transaction', lambda db: contextlib.nullcontext()),
        patch.object(sync.adapters, 'adapter', lambda db, source, http=None: _Client()),
        patch.object(sync.removal, 'plan_row', removal or (lambda db, item_id, count: dict(removable=True, remove_ids=['copy-1']))),
    ]
    with contextlib.ExitStack() as stack:
        for one in patches:
            stack.enter_context(one)
        yield state


def _compare_to(rows):
    return lambda db, source, link, remote, presence=(): (list(rows), [], {ITEM: NUMBER})


LINK = {'send_to': 7}       # an owned list to send to, so a send row stays tickable


def _pull(rows, remote=None):
    return sync.plan_pull(None, 'rebrickable', fetched=(_Client(), LINK, remote or _remote({NUMBER: 0})))


def _send(rows, remote=None):
    return sync.plan_send(None, 'rebrickable', fetched=(_Client(), LINK, remote or _remote({NUMBER: 0}, per_list={})))


def _run(direction):
    return dict(source='rebrickable', picked=None,
                directions=dict(owned=direction, wishlist=direction, parts='off', lost='off'))


def _plans(pull=None, send=None):
    return dict(pull=pull, send=send, parts=None, fields=None)


def _shown(pull, send, direction):
    return {r['key']: r for r in run.rows(None, _run(direction), _plans(pull, send))}


def test_gone_there_survives_another_change():
    """The review's failure: the site drops S, the row is left unticked, another change is applied,
    and the next plan still shows S as gone_there, not default-ticked."""
    before = dict(remote={'owned': {str(ITEM): 1}}, here={'owned': {str(ITEM): 1}})
    with sync_pair(baseline=before) as state:
        with patch.object(sync, '_compare', _compare_to([_row(0, 1)])):
            pull = _pull([_row(0, 1)])
        first = pull['rows'][0]
        assert first['state'] == 'only_here' and first['gone_there'] is True and first['removable']

        # the applied pull rewrites the baseline while S is left unticked: the entry is written here
        rewritten = sync._baseline(None, pull, WISH_LIST)
        assert rewritten['remote']['owned'][str(ITEM)] == 0
        assert rewritten['kept']['owned'][str(ITEM)] == [0, 1, 'gone']

        # the next comparison reads the marked entry: a gone memory, not a conflict Keep
        state['baseline'] = rewritten       # remote 0 now: only the marked entry keeps the row gone_there
        rows, _, _ = sync._compare(None, 'rebrickable', {}, _remote({NUMBER: 0}))
        assert rows[0]['kept_gone'] is True and rows[0]['kept'] is False
        assert sync._changed_both(rows[0]) is False

        with patch.object(sync, '_compare', _compare_to(rows)):
            pull = _pull(rows)
            send = _send(rows)
        assert pull['rows'][0]['state'] == 'only_here' and pull['rows'][0]['gone_there'] is True
        both = _shown(pull, send, 'both')[KEY]
        assert both['state'] == 'gone_there' and both['default'] is None
        assert [(o['id'], o['label']) for o in both['options']] == [('removehere', 'Remove here')]


def test_gone_there_row_has_no_keep_label_after_an_applied_pull():
    """#819: an applied pull can rewrite the baseline to the row's own counts; a gone-there row is still not a Keep and gets no 'not taken' label."""
    before = dict(remote={'owned': {str(ITEM): 1}}, here={'owned': {str(ITEM): 1}})
    with sync_pair(baseline=before) as state:
        with patch.object(sync, '_compare', _compare_to([_row(0, 1)])):
            pull = _pull([_row(0, 1)])
        rewritten = sync._baseline(None, pull, WISH_LIST)             # applied, S left unticked: the baseline counts now match the row
        assert rewritten['remote']['owned'][str(ITEM)] == 0
        assert rewritten['kept']['owned'][str(ITEM)] == [0, 1, 'gone']
        state['baseline'] = rewritten
        rows, _, _ = sync._compare(None, 'rebrickable', {}, _remote({NUMBER: 0}))
        assert rows[0]['baseline_remote'] == 0 and rows[0]['baseline_here'] == 1
        assert rows[0]['kept_gone'] is True and rows[0]['kept'] is False
        with patch.object(sync, '_compare', _compare_to(rows)):
            pull = _pull(rows)
        shown = _shown(pull, None, 'both')[KEY]
        assert shown['state'] == 'gone_there' and shown['kept_gone'] is True and shown['kept'] is False
        label = Template('{% if r.kept %} · not taken at the last run{% endif %}').render(r=shown)    # the template's condition, as it sees the row
        assert 'not taken at the last run' not in label


def test_send_only_has_no_default_send():
    """The same in a send-only run: the add row is offered as 'Add N there' with default None."""
    baseline = dict(remote={'owned': {str(ITEM): 0}}, here={'owned': {str(ITEM): 1}},
                    kept={'owned': {str(ITEM): [0, 1, 'gone']}})
    with sync_pair(baseline=baseline):
        row = _row(0, 2, baseline_here=1, kept_gone=True)   # a second copy here does not end the memory
        with patch.object(sync, '_compare', _compare_to([row])):
            send = _send([row])
        shown = _shown(None, send, 'to')[KEY]
        assert shown['state'] == 'send_add' and shown['default'] is None
        assert [(o['id'], o['label']) for o in shown['options']] == [('send', 'Add 2 there')]


def test_ticking_send_ends_the_entry():
    """Ticking 'Add N there' and sending it ends the remembered entry."""
    baseline = dict(remote={'owned': {str(ITEM): 0}}, here={'owned': {str(ITEM): 1}},
                    kept={'owned': {str(ITEM): [0, 1, 'gone']}})
    with sync_pair(baseline=baseline) as state:
        row = _row(0, 1, kept_gone=True)
        with patch.object(sync, '_compare', _compare_to([row])):
            send = _send([row])
        with patch.object(sync, 'load_plan', lambda db, plan_id, direction=None: send):
            result = sync.apply_send(None, send['id'], [KEY])
        assert result['counts'] == {'sent': 1}
        assert state['baseline']['remote']['owned'][str(ITEM)] == 1
        assert state['baseline'].get('kept', {}).get('owned', {}).get(str(ITEM)) is None


def test_remove_here_ends_the_entry():
    """A ticked Remove here ends the entry: the applied pull resolves the row, so it is not kept."""
    before = dict(remote={'owned': {str(ITEM): 0}}, here={'owned': {str(ITEM): 1}},
                  kept={'owned': {str(ITEM): [0, 1, 'gone']}})
    with sync_pair(baseline=before):
        with patch.object(sync, '_compare', _compare_to([_row(0, 1, kept_gone=True, gone_there=True)])):
            pull = _pull([_row(0, 1, kept_gone=True, gone_there=True)])
        rewritten = sync._baseline(None, pull, WISH_LIST, [], [KEY], before.get('kept'))
        assert rewritten.get('kept', {}).get('owned', {}).get(str(ITEM)) is None


def test_site_has_set_again_ends_the_entry():
    """The site having S again ends the entry: it is no longer an only_here row."""
    with sync_pair():
        row = _row(1, 1, kept_gone=True)
        assert sync.kept_rows([row], []) == {}
        assert sync._changed_both(row) is False
        with patch.object(sync, '_compare', _compare_to([row])):
            pull = _pull([row])
            send = _send([row])
        assert KEY not in _shown(pull, send, 'both')   # counts agree: no row at all
        assert not send['rows'] and not pull['rows']


def test_second_copy_here_keeps_the_entry():
    """Adding a copy here does not end the entry: it is remembered at the new count."""
    with sync_pair():
        row = _row(0, 2, baseline_here=1, kept_gone=True)
        assert sync.kept_rows([row], []) == {'owned': {str(ITEM): [0, 2, 'gone']}}
        assert sync._changed_both(row) is False
        with patch.object(sync, '_compare', _compare_to([row])):
            pull = _pull([row])
        assert pull['rows'][0]['gone_there'] is True and pull['rows'][0]['removable'] is True
        assert _shown(pull, None, 'both')[KEY]['state'] == 'gone_there'


def test_in_use_gone_row_is_remembered():
    """A gone row that cannot be removed (copy in use, reason shown) is remembered too."""
    reason = 'A copy of this set is in use'
    with sync_pair(removal=lambda db, item_id, count: dict(remove_reason=reason)):
        row = _row(0, 1, kept_gone=True)
        with patch.object(sync, '_compare', _compare_to([row])):
            pull = _pull([row])
        assert pull['rows'][0]['gone_there'] is True
        assert pull['rows'][0]['remove_reason'] == reason
        assert sync.kept_rows(pull['rows'], []) == {'owned': {str(ITEM): [0, 1, 'gone']}}
        shown = _shown(pull, None, 'both')[KEY]
        assert shown['state'] == 'gone_there' and shown['reason'] == reason
        assert shown['options'] == []


def test_two_element_entry_still_reads_as_a_conflict_keep():
    """An old two-element entry keeps its meaning: a conflict Keep, never a gone memory."""
    baseline = dict(remote={'owned': {str(ITEM): 1}}, here={'owned': {str(ITEM): 2}},
                    kept={'owned': {str(ITEM): [1, 2]}})
    with sync_pair(baseline=baseline, here={ITEM: 2}):
        rows, _, _ = sync._compare(None, 'rebrickable', {}, _remote({NUMBER: 1}))
        assert rows[0]['kept'] is True and rows[0]['kept_gone'] is False
        assert sync._changed_both(rows[0]) is True
        assert sync.kept_rows([_row(1, 2, state='conflict', kept=True)], []) == {
            'owned': {str(ITEM): [1, 2]}}
