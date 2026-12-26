"""Every protection migration route accepts the enhanced level only."""

from unittest.mock import patch

import pytest
from fastapi import HTTPException

from routers import users


@pytest.mark.parametrize('level', ['standard', 'unknown', ''])
@pytest.mark.parametrize('kind', ['conversation', 'memory', 'chat'])
def test_no_route_moves_an_item_to_another_level(level, kind):
    item = users.MigrationRequest(type=kind, id='one', target_level=level)
    good = users.MigrationRequest(type=kind, id='two', target_level='enhanced')
    with (
        patch.object(users.conversations_db, 'migrate_conversations_level_batch') as conversations,
        patch.object(users.memories_db, 'migrate_memories_level_batch') as memories,
        patch.object(users.chat_db, 'migrate_chats_level_batch') as chats,
    ):
        with pytest.raises(HTTPException) as single:
            users.handle_migration_requests(item, uid='u1')
        with pytest.raises(HTTPException) as batch:
            users.handle_batch_migration_requests(users.BatchMigrationRequest(requests=[good, item]), uid='u1')
        assert (single.value.status_code, batch.value.status_code) == (400, 400)
        for store in (conversations, memories, chats):
            store.assert_not_called()

        users.handle_batch_migration_requests(users.BatchMigrationRequest(requests=[good]), uid='u1')
        assert sum(store.call_count for store in (conversations, memories, chats)) == 1
