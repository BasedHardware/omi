"""Which task each line of the notes' own list shows, when words alone cannot tell."""

from database.action_item_refresh_policy import enroll, follow_person


def _followed(lines, rows):
    ledger = {}
    enroll(ledger, rows)
    return follow_person(lines, ledger, rows)


def _task(text, **fields):
    return {'description': text, 'completed': False, 'due_at': None, **fields}


def test_a_line_that_names_its_task_shows_that_task():
    rows = {'a': _task('Buy paint'), 'b': _task('Buy paint', completed=True), 'c': _task('Buy green paint')}
    lines = [_task('Buy paint', target_task_id='b'), _task('Buy paint'), _task('Buy paint', target_task_id='c')]
    followed = _followed(lines, rows)
    assert [(i['description'], i['completed'], i['target_task_id']) for i in followed] == [
        ('Buy paint', True, 'b'),
        ('Buy paint', False, 'a'),
        ('Buy green paint', False, 'c'),
    ]


def test_each_task_fills_one_line_and_a_hidden_one_fills_none():
    rows = {
        'a': _task('Buy paint', completed=True),
        'b': _task('Buy paint', status='cancelled'),
        'c': _task('Call Kim', status='superseded'),
    }
    followed = _followed([_task('Buy paint'), _task('Buy paint'), _task('Call Kim')], rows)
    assert [i['target_task_id'] for i in followed] == ['a']


def test_a_list_that_already_shows_its_tasks_is_not_written_again():
    lines = [_task('Buy paint'), 'Call Kim', _task('Not a task')]
    assert _followed(lines, {'a': _task('Buy paint'), 'b': _task('Call Kim')}) == lines
