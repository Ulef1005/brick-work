"""The pure helpers split out of the web write views (P140): the Build it sentence, the job step event and the job message."""
from brickwork.web import views


def made(**over):
    return dict(dict(pieces=1, figures=0, missing_parts=0), **over)


def test_made_copy_message_pieces_and_figures():
    assert views._made_copy_message(made()) == 'Made a copy · 1 piece moved out of loose stock'
    assert views._made_copy_message(made(pieces=5, figures=1)) == 'Made a copy · 5 pieces and 1 figure moved out of loose stock'
    assert views._made_copy_message(made(pieces=5, figures=2)) == 'Made a copy · 5 pieces and 2 figures moved out of loose stock'


def test_made_copy_message_missing_and_damaged():
    assert views._made_copy_message(made(missing_parts=3)).endswith('moved out of loose stock · 3 still missing')
    full = views._made_copy_message(made(missing_parts=3, missing_figures=1, damaged_parts=2))
    assert full.endswith(' · 3 still missing · incomplete: 1 figure missing, 2 pieces damaged')
    assert views._made_copy_message(made(damaged_parts=1)).endswith(' · incomplete: 1 piece damaged')


def step(state, error=None, count=2, total=0):
    return dict(name='parts', state=state, error=error, count=count, total=total)


def test_step_event_states_and_messages():
    event = views._step_event(7, step('queued'), 1, 3, 'queued')
    assert (event['state'], event['message'], event['retry']) == ('started', 'Importing · parts', False)
    assert views._step_event(7, step('running', total=9), 1, 3, 'running')['state'] == 'progress'
    waiting = views._step_event(7, step('waiting_for_budget'), 1, 3, 'running')
    assert (waiting['state'], waiting['message']) == ('waiting', 'Waiting for budget')
    failed = views._step_event(7, step('failed', 'boom'), 1, 3, 'failed')
    assert (failed['state'], failed['message'], failed['retry']) == ('failed', 'boom', True)
    noted = views._step_event(7, step('done', 'a note'), 1, 3, 'done')
    assert (noted['state'], noted['message'], noted['retry']) == ('done', 'a note', False)
    assert views._step_event(7, step('done'), 1, 3, 'done')['message'] == 'Importing · parts'


def test_job_message_by_state():
    active = dict(name='set_parts', count=4, total=10)
    assert views._job_message('running', None, active) == 'Importing · set parts · 4 of 10'
    assert views._job_message('running', None, dict(active, total=0)) == 'Importing · set parts'
    assert views._job_message('running', None, None) == 'Importing'
    assert views._job_message('queued', None, active) == 'Import queued'
    assert views._job_message('waiting_for_budget', None, active) == 'Waiting for budget'
    assert views._job_message('failed', None, active) == 'Import needs attention'
    assert views._job_message('done', None, None) == 'Import complete'
    assert views._job_message('done', dict(state='done', message='Fetched'), None) == 'Fetched'
    assert views._job_message('running', dict(state='waiting', message='x'), active) == 'Importing · set parts · 4 of 10'
