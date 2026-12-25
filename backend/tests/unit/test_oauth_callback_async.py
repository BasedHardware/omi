"""The OAuth callback handler must not block the event loop on Firestore.

``handle_oauth_callback`` (``routers/integrations.py``, the OAuth redirect endpoint that
finishes connecting an integration) is ``async`` and ``await``s the httpx token exchange and
``fetch_additional_data``, but it then persisted the tokens with a synchronous
``users_db.set_integration`` directly on the event loop. The Firestore sync SDK blocks the
loop (``database.*`` is exactly the class the async-blocker lint does not catch), stalling
every other connection during the write.

It must be offloaded with ``await run_blocking(db_executor, users_db.set_integration, ...)``.
These AST checks assert the offload stays in place. The check is scoped to
``handle_oauth_callback``; the other ``users_db.set_integration`` calls in this file are sync
``def`` endpoints that FastAPI already runs in a threadpool, so they are fine as-is.
"""

import ast
from pathlib import Path

from tests.support.offload_ast import dotted, dotted_direct_calls, dotted_offloads

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
INTEGRATIONS_ROUTER = BACKEND_DIR / "routers" / "integrations.py"

_HANDLER = "handle_oauth_callback"
_BLOCKING = "users_db.set_integration"


def _handler_node():
    tree = ast.parse(INTEGRATIONS_ROUTER.read_text(encoding="utf-8"))
    node = next(
        (n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == _HANDLER),
        None,
    )
    assert node is not None, f"async def {_HANDLER} not found in routers/integrations.py"
    return node


class TestOAuthCallbackOffloadsFirestore:
    def test_set_integration_is_not_called_directly_in_the_async_handler(self):
        leaked = _BLOCKING in dotted_direct_calls(_handler_node())
        assert not leaked, (
            f"{_HANDLER} runs {_BLOCKING} directly on the event loop. "
            f"Offload it with await run_blocking(db_executor, ...)."
        )

    def test_set_integration_is_offloaded_via_run_blocking(self):
        offloaded = dotted_offloads(_handler_node())
        assert _BLOCKING in offloaded, f"{_BLOCKING} is not offloaded via run_blocking in {_HANDLER}"

    def test_offload_is_awaited_not_a_dangling_coroutine(self):
        # A bare run_blocking(...) without await returns a coroutine that never runs, which
        # would silently break the offload (set_integration would never execute) while still
        # passing a looser wrapped-in-run_blocking check. Assert the call is awaited.
        node = _handler_node()
        awaited = any(
            isinstance(sub, ast.Await)
            and isinstance(sub.value, ast.Call)
            and dotted(sub.value.func) == "run_blocking"
            and len(sub.value.args) >= 2
            and dotted(sub.value.args[1]) == _BLOCKING
            for sub in ast.walk(node)
        )
        assert awaited, f"the run_blocking({_BLOCKING}) call must be awaited, not a dangling coroutine"

    def test_handler_is_async(self):
        assert isinstance(_handler_node(), ast.AsyncFunctionDef)
