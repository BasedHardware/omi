"""Bound read-time playback index discovery separately from legacy on-open repair."""

from collections import OrderedDict, deque
from concurrent.futures import Future
import threading
import time

from config.playback_index import read_mode
from database import conversations as conversations_db
from utils.audio_index import check_open
from utils.executors import ExecutorSaturatedError, playback_index_executor, submit_with_context

DETAIL_TIMEOUT_SECONDS = 1.0
OPEN_TIMEOUT_SECONDS = 8.0
SUCCESS_COOLDOWN_SECONDS = 15 * 60
FAILURE_COOLDOWN_SECONDS = 30.0
MAX_ACTIVE = 2
MAX_USER_ACTIVE = 1
ATTEMPT_WINDOW_SECONDS = 60.0
MAX_USER_ATTEMPTS = 4
MAX_PROCESS_ATTEMPTS = 32
MAX_HISTORY = 1024
SUCCESS = frozenset({'match', 'filled', 'grew', 'unstamped', 'card', 'no_objects', 'held', 'gone', 'lost'})


class IndexDemand:
    def __init__(self):
        self.lock = threading.RLock()
        self.active: dict[tuple[str, str], Future] = {}
        self.cooldown: OrderedDict[tuple[str, str], float] = OrderedDict()
        self.outcomes: dict[tuple[str, str], str] = {}
        self.attempts: deque[tuple[float, str]] = deque()

    def get(self, uid: str, cid: str, caller: str, missing_pieces: bool) -> Future | None:
        key, now = (uid, cid), time.monotonic()
        with self.lock:
            while self.attempts and self.attempts[0][0] <= now - ATTEMPT_WINDOW_SECONDS:
                self.attempts.popleft()
            expired = [item for item, deadline in self.cooldown.items() if deadline <= now]
            for item in expired:
                self.cooldown.pop(item, None)
                self.outcomes.pop(item, None)
            if key in self.active:
                return self.active[key]
            if key in self.cooldown:
                return None
            if (
                len(self.active) >= MAX_ACTIVE
                or sum(owner == uid for owner, _ in self.active) >= MAX_USER_ACTIVE
                or sum(owner == uid for _, owner in self.attempts) >= MAX_USER_ATTEMPTS
                or len(self.attempts) >= MAX_PROCESS_ATTEMPTS
                or len(self.cooldown) + len(self.active) >= MAX_HISTORY
            ):
                return None
            self.attempts.append((now, uid))
            try:
                future = submit_with_context(
                    playback_index_executor, check_open, uid, cid, read_mode(), caller, missing_pieces
                )
            except ExecutorSaturatedError:
                self.cooldown[key] = now + FAILURE_COOLDOWN_SECONDS
                return None
            self.active[key] = future
            future.add_done_callback(lambda done: self.complete(key, done))
            return future

    def complete(self, key: tuple[str, str], future: Future) -> None:
        with self.lock:
            if self.active.get(key) is not future:
                return
            self.active.pop(key)
            try:
                outcome = future.result()
            except Exception:
                outcome = 'error'
            delay = (
                SUCCESS_COOLDOWN_SECONDS if outcome in SUCCESS and outcome != 'no_objects' else FAILURE_COOLDOWN_SECONDS
            )
            if outcome == 'no_objects':
                delay = FAILURE_COOLDOWN_SECONDS
            self.cooldown[key] = time.monotonic() + delay
            self.outcomes[key] = outcome

    def cached(self, uid: str, cid: str) -> str | None:
        with self.lock:
            return self.outcomes.get((uid, cid))


_demand = IndexDemand()


def derive_on_open(uid: str, cid: str, conversation: dict, caller: str, *, polling: bool = False):
    """Admit bounded fire-and-forget discovery without blocking request workers.

    Off returns immediately. Shadow never mutates and never waits on the pool.
    Serve submits discovery and reads back only when an outcome is already cached
    or completed, returning ``pending`` while background discovery runs.
    """
    mode = read_mode()
    if mode == 'off' or polling or not conversation:
        return None
    files = conversation.get('audio_files') or []
    card = conversation.get('recording_pieces') is not None
    if caller in {'detail', 'precache'} and files and conversation.get('recording_pieces') is None:
        return None
    missing_pieces = card or not files
    future = _demand.get(uid, cid, caller, missing_pieces)
    if future is None:
        outcome = _demand.cached(uid, cid) or 'pending'
    elif mode != 'serve' or not future.done():
        return 'pending'
    else:
        try:
            outcome = future.result(timeout=0)
        except Exception:
            return 'error'
    if mode == 'serve' and outcome in {'filled', 'grew', 'match', 'card', 'unstamped'}:
        row = conversations_db.get_conversation_raw_snapshot(uid, cid, field_paths=['audio_files', 'deleted'])
        if row and not row.get('deleted') and row.get('audio_files'):
            conversation['audio_files'] = row['audio_files']
    return outcome


def reset_demand_for_tests():
    global _demand
    _demand = IndexDemand()
