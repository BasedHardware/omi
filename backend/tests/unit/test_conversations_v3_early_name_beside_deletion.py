"""The early name of an open conversation, and the line below it, when the conversation beside it is deleted."""

from copy import deepcopy
from datetime import datetime, timezone

import pytest

from database import conversations_v3 as store, conversations_v3_live as live
from database.conversation_disclosure import UNMARKED
from routers import conversations_v3_tasks as tasks
from tests.unit.test_conversations_v3_beside_deletion import (  # noqa: F401
    SECRET,
    apart,
    apply_field_deletes,
    at,
    beside_each_other,
    builder,
    world,
)
from tests.unit.test_conversations_v3_early_name import (  # noqa: F401
    CID,
    NAME,
    UID,
    answer,
    card,
    owners_import,
    path,
    redis,
    request,
    strict,
)
from utils.conversations import media_disclosure
from utils.conversations.v3 import policy

pytestmark = pytest.mark.asyncio

CAME = {'first_due': 1, 'first_at': datetime(2026, 12, 28, tzinfo=timezone.utc)}
MADE = {'ciphertext': f'sealed {SECRET}', 'covered': 4, 'words': 40, 'attempt': [4, 40], 'sources': [None], **CAME}
OPEN = {
    'status': 'in_progress',
    'tile_state': 'live',
    'v3_notes_written': False,
    'title_locked': False,
    policy.LIVE_TITLE_STATE: 'published',
}


@pytest.mark.parametrize('title', [None, f'The {SECRET}'])
@pytest.mark.parametrize('near', [False, True])
async def test_the_line_below_the_name_goes_and_the_next_pass_plans_a_new_name(world, title, near):  # noqa: F811
    """It is encrypted, so nobody can compare its words. A name counts again from the first word."""
    extra = {**OPEN, 'title': title, policy.EARLY_NAME: deepcopy(MADE)}
    beside_each_other(world, 'before', shared=True, **extra) if near else apart(world, **extra)
    client = world.firestore()
    world.delete('gone', client=client)
    apply_field_deletes(client)
    row = store.decode_row('u', store.user_conversations(client, 'u').document('kept').get())
    assert row[policy.EARLY_NAME] == {'attempt': [4, 40], 'sources': [None], **CAME}
    assert row['sync_content_revision'] == 5
    policy.plan_name(row)
    assert row[policy.EARLY_NAME]['wake'][0] == 5


async def test_a_finished_neighbour_keeps_when_its_name_came_and_is_not_written(world):  # noqa: F811
    apart(world, title='About kept', **{policy.EARLY_NAME: dict(CAME)})
    client = world.firestore()
    stored = deepcopy(client.rows['users', 'u', 'conversations', 'kept'])
    world.delete('gone', client=client)
    assert client.rows['users', 'u', 'conversations', 'kept'] == stored


async def test_a_card_that_holds_a_deleted_line_is_named_once_the_line_is_out(strict, card):  # noqa: F811
    task, calls = card
    row = strict.rows[path(CID)]
    row['transcript_segments'].append({'id': 'gone', 'text': SECRET, 'start': 11, 'end': 12})
    row[UNMARKED] = [{'conversation_id': 'deleted', 'ids': ['gone']}]
    await tasks.early_name(task, 0)
    assert not calls and row[policy.EARLY_NAME] == {'after': task.due}
    row['transcript_segments'].pop()
    row['sync_content_revision'] += 1
    policy.plan_name(row)
    again = request(row)
    assert again.revision == 2 and again.due > task.due
    await tasks.early_name(again, 0)
    assert len(calls) == 1 and SECRET not in calls[0]
    assert strict.rows[path(CID)]['structured']['title'] == NAME[0]


async def test_the_live_tile_shows_no_line_of_a_card_that_names_deleted_ones(strict, card):  # noqa: F811
    await tasks.early_name(card[0], 0)
    row = strict.rows[path(CID)]
    tile = {key: row[key] for key in live.LIVE_FIELDS if key in row}
    assert live.early_overview(UID, media_disclosure.without_named_lines(tile)) == NAME[1]
    marked = {**tile, UNMARKED: [{'conversation_id': 'deleted', 'ids': ['gone']}]}
    for shown in (media_disclosure.without_named_lines(marked), media_disclosure.without_words(tile)):
        assert not live.early_overview(UID, shown) and policy.EARLY_NAME not in shown
