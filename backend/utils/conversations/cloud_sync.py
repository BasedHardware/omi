"""The account's cloud sync setting, for a conversation that is being created."""

import logging

import database.users as users_db

logger = logging.getLogger(__name__)


def setting_at_creation(uid: str) -> bool:
    """The setting to store on a new conversation. One that can't be read is stored as off, never as on."""
    try:
        return users_db.get_user_private_cloud_sync_enabled(uid) is True
    except Exception as error:
        logger.warning('event=cloud_sync_setting outcome=unreadable type=%s', type(error).__name__)
        return False
