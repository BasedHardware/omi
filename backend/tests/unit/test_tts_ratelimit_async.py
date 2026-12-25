"""The TTS synthesize handler must not block the event loop on the rate-limit check.

``tts_synthesize`` (``POST /v2/tts/synthesize`` in ``routers/tts.py``) is an ``async`` handler
that streams the upstream TTS response via an httpx async client, but it first runs the
synchronous Redis rate-limit check directly on the event loop. The sync Redis call blocks the
loop (``database.*`` is exactly the class the async-blocker lint does not catch).

The handler enters through ``redis_db.check_tts_rate_limit_for_user``, which resolves the
user's time zone and then calls ``redis_db.check_tts_rate_limit``; both are synchronous, so
neither may run on the loop. The entry point must be offloaded with
``await run_blocking(critical_executor, redis_db.check_tts_rate_limit_for_user, ...)`` (the
auth/rate-limit pool per ``AGENTS.md``). These AST checks assert the offload stays in place,
including that the ``run_blocking`` call is awaited (a bare call would be a dangling coroutine
that never runs).
"""

import ast
from pathlib import Path

from tests.support.offload_ast import dotted_direct_calls, dotted_offloads

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
TTS_ROUTER = BACKEND_DIR / "routers" / "tts.py"

_HANDLER = "tts_synthesize"
_BLOCKING = "redis_db.check_tts_rate_limit_for_user"
_NEVER_ON_THE_LOOP = ("redis_db.check_tts_rate_limit", _BLOCKING)


def _handler_node():
    tree = ast.parse(TTS_ROUTER.read_text(encoding="utf-8"))
    node = next(
        (n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == _HANDLER),
        None,
    )
    assert node is not None, f"async def {_HANDLER} not found in routers/tts.py"
    return node


class TestTtsRateLimitOffload:
    def test_rate_limit_check_is_not_called_directly_in_the_async_handler(self):
        called = dotted_direct_calls(_handler_node())
        for name in _NEVER_ON_THE_LOOP:
            assert name not in called, (
                f"{_HANDLER} runs {name} directly on the event loop. "
                f"Offload it with await run_blocking(critical_executor, ...)."
            )

    def test_rate_limit_check_is_offloaded_via_awaited_run_blocking(self):
        offloaded = dotted_offloads(_handler_node())
        assert _BLOCKING in offloaded, f"{_BLOCKING} is not offloaded via an awaited run_blocking call"

    def test_handler_is_async(self):
        assert isinstance(_handler_node(), ast.AsyncFunctionDef)
