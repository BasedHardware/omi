import inspect

import database.notifications as notification_db


def test_timezone_notification_read_is_a_synchronous_empty_safe_leaf() -> None:
    func = notification_db.get_users_for_daily_summary_indexed
    assert not inspect.iscoroutinefunction(func)
    assert func([], 22) == []
