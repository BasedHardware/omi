"""The calendar-linking helpers must not block the event loop on Firestore.

``get_overlapping_calendar_event`` and ``write_conversation_link_to_calendar_event`` in
``utils/conversations/calendar_linking.py`` are ``async`` and ``await`` the httpx Google
Calendar calls, but each first reads the user's integration with a synchronous
``users_db.get_integration`` directly on the event loop. The Firestore sync SDK blocks the
loop (``database.*`` is exactly the class the async-blocker lint does not catch). These are
awaited from the conversation calendar-link handlers, so blocking here blocks those requests.

They must be offloaded with ``await run_blocking(db_executor, users_db.get_integration, ...)``.
These AST checks assert the offload stays in place, including that the ``run_blocking`` call is
actually awaited (a bare call would be a dangling coroutine that never runs).
"""

import ast
from pathlib import Path

from tests.support.offload_ast import dotted_direct_calls, dotted_offloads

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
CALENDAR_LINKING = BACKEND_DIR / "utils" / "conversations" / "calendar_linking.py"

_HELPERS = {"get_overlapping_calendar_event", "write_conversation_link_to_calendar_event"}
_BLOCKING = "users_db.get_integration"


def _helper_nodes():
    tree = ast.parse(CALENDAR_LINKING.read_text(encoding="utf-8"))
    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name in _HELPERS]
    found = {n.name for n in nodes}
    assert found == _HELPERS, f"expected async helpers {_HELPERS}, found {found}"
    return nodes


class TestCalendarLinkingHelpersOffloadFirestore:
    def test_get_integration_is_not_called_directly_in_the_helpers(self):
        for node in _helper_nodes():
            assert _BLOCKING not in dotted_direct_calls(node), (
                f"{node.name} runs {_BLOCKING} directly on the event loop. "
                f"Offload it with await run_blocking(db_executor, ...)."
            )

    def test_get_integration_is_offloaded_via_awaited_run_blocking_in_both(self):
        for node in _helper_nodes():
            offloaded = dotted_offloads(node)
            assert _BLOCKING in offloaded, f"{node.name} does not offload {_BLOCKING} via an awaited run_blocking call"

    def test_helpers_are_async(self):
        for node in _helper_nodes():
            assert isinstance(node, ast.AsyncFunctionDef)
