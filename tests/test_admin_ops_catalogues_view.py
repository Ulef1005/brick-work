"""`admin_ops.catalogues_view` pinned directly (P144 #1083): every key-card mode, the pills and banners, and the catalogue block in each state.
Invented data only; the function reads no database."""
from brickwork.web import admin_ops

KEYS = {'rebrickable': ['key'], 'bricklink': ['consumer_key', 'token_value']}


def catalogue(**over):
    base = dict(available=True, activated=True, reconciled=True, last_built='2026-03-04T10:00:00', last_reconciled=None,
                counts={'set': 2000, 'minifigure': 10, 'part': 0}, colours=dict(total=100, with_rgb=90), bricklink_items=1234,
                commands=['brickwork catalogue activate'], path='/tmp/catalogue.db')
    base.update(over)
    return base


def data(sources, cat=None):
    return dict(sources=sources, catalogue=cat or catalogue(), freshness=[
        dict(source='rebrickable', kind='metadata', max_age_days=1), dict(source='bricklink', kind='prices', max_age_days=None),
        dict(source='bricklink', kind='prices', max_age_days=7)],
        priority=dict(pictures={'*': ['rebrickable_dump:x', 'bricklink'], 'part': ['rebrickable_api']}))


def rows(**over):
    keyed = dict(source='rebrickable', name='Rebrickable', enabled=True, used_today=5, budget=100, key_state=dict(configured=True, origin='store', saved_at=None),
                 last_success=None, last_error=None)
    other = dict(source='bricklink', name='bricklink', enabled=True, used_today=50, budget=50, key_state=dict(configured=False),
                 last_success=None, last_error=dict(error='boom', updated_at='2026-03-04T10:00:00'))
    keyed.update(over.get('rebrickable', {}))
    other.update(over.get('bricklink', {}))
    return [keyed, other]


def test_catalogues_view_loaded_with_stored_and_unset_keys():
    view = admin_ops.catalogues_view(data(rows()), KEYS, True)
    assert [s['pill'] for s in view['sources']] == [('success', 'Configured'), ('neutral', 'Not set')]
    assert [s['name'] for s in view['sources']] == ['Rebrickable', 'Bricklink']
    assert [s['budget'] for s in view['sources']] == ['5 / 100', '50 / 50']
    assert [s['exhausted'] for s in view['sources']] == [False, True]
    assert view['sources'][1]['error'].startswith('boom · ')
    assert view['banners'] == [('warning', 'Bricklink budget used up for today. Price updates wait until 00:00 UTC.')]
    assert [(c['mode'], c['pill']) for c in view['key_cards']] == [('stored', ('success', 'Configured')), ('entry', ('neutral', 'Not set'))]
    assert view['key_cards'][0]['can_replace'] is True and view['key_cards'][0]['message'] is None
    assert view['key_cards'][1]['replacing'] is False
    assert view['key_cards'][1]['fields'] == [('consumer_key', 'Consumer key'), ('token_value', 'Token')]
    assert view['freshness'] == [dict(label='Rebrickable', kind='metadata', days='1 day'), dict(label=view['freshness'][1]['label'], kind='prices', days=None),
                                 dict(label=view['freshness'][2]['label'], kind='prices', days='7 days')]
    assert view['pictures'] == [('Sets and wishlist', ['Rebrickable catalogue', 'BrickLink']), ('Minifigures', ['Rebrickable catalogue', 'BrickLink']),
                                ('Parts per colour', ['Rebrickable API'])]
    block = view['catalogue']
    assert (block['loaded'], block['activated'], block['reconciled'], block['types'], block['names'], block['gap']) == (True, True, True, 2, '2,010', 10)
    assert (block['bricklink_items'], block['bricklink_loaded'], block['reconciled_stamp']) == ('1,234', True, None)
    assert block['stamp'] and block['rows'][0] == ('Sets', '2,000') and block['rows'][3] == ('Instructions', '0')


def test_catalogues_view_empty_catalogue_and_no_keys():
    empty = catalogue(available=False, activated=False, reconciled=False, last_built=None, counts={}, colours=dict(total=0, with_rgb=0), bricklink_items=0)
    view = admin_ops.catalogues_view(data(rows(rebrickable=dict(key_state={})), empty), KEYS, False)
    assert [c['mode'] for c in view['key_cards']] == ['disabled', 'disabled']
    assert view['banners'][-1] == ('warning', 'No keys yet. Names, prices and pictures need at least a Rebrickable key.')
    block = view['catalogue']
    assert (block['loaded'], block['stamp'], block['types'], block['names'], block['bricklink_loaded']) == (False, None, 0, '0', False)
    assert all(count == '0' for _, count in block['rows'])


def test_catalogues_view_loaded_but_not_activated_banner_comes_last():
    view = admin_ops.catalogues_view(data(rows(), catalogue(activated=False)), KEYS, True)
    assert view['banners'] == [('warning', 'Bricklink budget used up for today. Price updates wait until 00:00 UTC.'),
                               ('warning', 'The catalogue is not activated yet. Run the command below once; nothing can be added until then.')]


def test_catalogues_view_rejected_key_and_replacement_keep_the_saved_key():
    result = dict(source='rebrickable', state='rejected', message='401')
    view = admin_ops.catalogues_view(data(rows()), KEYS, True, result)
    assert view['banners'][0] == ('danger', 'Rebrickable key rejected.')
    assert view['sources'][0]['pill'] == ('danger', 'Rejected')
    assert (view['key_cards'][0]['mode'], view['key_cards'][0]['pill'], view['key_cards'][0]['message']) == ('stored', ('danger', 'Rejected'), '401')
    replaced = admin_ops.catalogues_view(data(rows()), KEYS, True, dict(result, replacement=True))   # views.py sets replacement only when the earlier key was put back
    assert not any(b[0] == 'danger' for b in replaced['banners'])
    assert replaced['sources'][0]['pill'] == ('success', 'Configured')
    assert replaced['key_cards'][0]['pill'] == ('success', 'Configured')
    assert replaced['key_cards'][0]['message'] == 'New key rejected: 401 · the saved key is unchanged'
    unrestored = admin_ops.catalogues_view(data(rows()), KEYS, True, dict(result, restore_failed=True))
    assert unrestored['key_cards'][0]['message'].endswith('use Test key to check the stored key.')


def test_catalogues_view_bricklink_rejected_names_the_prices_and_env_and_removed_and_replace_cards():
    result = dict(source='bricklink', state='rejected', message='nope')
    env = rows(bricklink=dict(key_state=dict(configured=True, origin='env'), used_today=0))
    view = admin_ops.catalogues_view(data(env), KEYS, True, result)
    assert view['banners'] == [('danger', 'Bricklink key rejected. Prices are not updating.')]
    assert (view['key_cards'][1]['mode'], view['key_cards'][1]['pill'], view['key_cards'][1]['message']) == ('env', ('danger', 'Rejected'), 'nope')
    removed = admin_ops.catalogues_view(data(rows()), KEYS, True, dict(source='rebrickable', state='removed', event=7))
    assert (removed['key_cards'][0]['mode'], removed['key_cards'][0]['pill'], removed['key_cards'][0]['event']) == ('removed', ('neutral', 'Removed'), 7)
    entry = admin_ops.catalogues_view(data(rows()), KEYS, True, replace='rebrickable')
    assert (entry['key_cards'][0]['mode'], entry['key_cards'][0]['replacing']) == ('entry', True)
    refused = admin_ops.catalogues_view(data(rows(rebrickable=dict(key_state={}))), KEYS, True, dict(source='rebrickable', state='rejected', message='bad'))
    assert (refused['key_cards'][0]['mode'], refused['key_cards'][0]['pill'], refused['key_cards'][0]['message']) == ('entry', ('danger', 'Rejected'), 'bad')


def test_catalogues_view_source_without_key_and_a_disabled_exhausted_source():
    view = admin_ops.catalogues_view(data(rows(bricklink=dict(enabled=False, source='open', name='Open'))), KEYS, True)
    assert view['sources'][1]['pill'] == ('neutral', 'No key needed')
    assert view['sources'][1]['exhausted'] is True
    assert not any('budget' in b[1] for b in view['banners'])
    assert view['key_cards'][1]['name'] == 'Bricklink'
