"""Re-transcription preview: run one engine over a window of recordings and compare it with production.

For each selected recording: production's stored segments (before), coverage of its WAV in the audio
directory, and the engine's transcript (after), cached per audio hash and model. Every paid call reserves
its rate-card cost on the spend ledger first; a call that provably never created a paid transcription
releases its reservation, any other outcome settles it. Stop rules: the budget refuses the next
reservation (exit 4), or five engine failures in a row (exit 3). Outputs are written by ``report.py``.
"""

from __future__ import annotations

import concurrent.futures as futures
import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from testing.pipeline_lab.ledger import SpendCapReached, SpendLedger
from testing.pipeline_lab.retranscribe import engines, inputs, report, textstats
from testing.pipeline_lab.store import atomic_write_json, private_dir, private_subdir, read_json, safe_segment

EXIT_OK, EXIT_TRANSPORT, EXIT_ERROR, EXIT_SPEND = 0, 3, 2, 4
MAX_SECONDS = 7200.0
BATCH = 4  # concurrent engine calls, never more
TRANSPORT_STOP_AFTER = 5  # consecutive engine failures that stop the run
COVERAGE_STATE = {'missing': 'no_audio', 'invalid': 'invalid_audio', 'too_long': 'too_long'}


@dataclass
class Config:
    snapshot: Path
    audio_dir: Path
    out: Path
    engine: Any
    budget_usd: float
    start: Optional[datetime] = None
    end: Optional[datetime] = None
    limit: Optional[int] = None
    max_seconds: float = MAX_SECONDS
    rate_usd_per_hour: Optional[float] = None


@dataclass
class Row:
    """One selected recording. ``rid`` is private: it only ever appears inside OUT."""

    rid: str
    recorded_start: str
    before: dict[str, Any]
    coverage: str = 'pending'
    seconds: Optional[float] = None
    index_status: Optional[str] = None
    state: str = 'pending'
    error_kind: Optional[str] = None
    cache_hit: bool = False
    after: Optional[dict[str, Any]] = None


@dataclass
class Outcome:
    ok: bool
    words: Any = None
    language: Optional[str] = None
    kind: Optional[str] = None
    submitted: bool = False


@dataclass
class Result:
    rows: list[Row]
    summary: dict[str, Any]
    stop: Optional[str]
    exit_code: int


def production_view(row: dict[str, Any]) -> dict[str, Any]:
    segments = row['transcript_segments']
    providers = [str(seg.get('stt_provider') or 'unknown') for seg in segments]
    counts: dict[str, int] = {}
    for provider in providers:
        counts[provider] = counts.get(provider, 0) + 1
    dominant = max(sorted(counts), key=lambda name: counts[name])
    text = textstats.join_tokens(str(seg.get('text') or '') for seg in segments)
    return {
        'text': text,
        'providers': sorted(counts),
        'dominant_provider': dominant,
        'segments': len(segments),
        **textstats.profile(text),
    }


def _cache_name(sha: str, engine: Any) -> str:
    return safe_segment(f'{sha}-{engine.model}', 'cache key')


def _cached(cache_dir: Path, sha: str, engine: Any) -> Optional[dict[str, Any]]:
    entry = read_json(cache_dir / f'{_cache_name(sha, engine)}.json')
    if isinstance(entry, dict) and isinstance(entry.get('words'), list) and entry.get('audio_sha256') == sha:
        return entry
    return None


def _after_view(words: list[dict[str, Any]], language: Optional[str]) -> dict[str, Any]:
    text = textstats.join_tokens(str(word.get('text') or '') for word in words)
    return {'text': text, 'language': language, **textstats.profile(text)}


def _call(engine: Any, audio: bytes, seconds: float) -> Outcome:
    try:
        words, language = engine.transcribe(audio, seconds)
    except Exception as error:  # the engine's own message is never recorded; only its typed kind
        kind, submitted = engines.failure_of(error)
        return Outcome(ok=False, kind=kind, submitted=submitted)
    return Outcome(ok=True, words=words, language=language, submitted=True)


class _Batcher:
    """Runs reserved calls in parallel (at most BATCH), settling or releasing each reservation."""

    def __init__(self, cfg: Config, ledger: SpendLedger, cache_dir: Path, rec_dir: Path):
        self.cfg, self.ledger, self.cache_dir, self.rec_dir = cfg, ledger, cache_dir, rec_dir
        self.consecutive_failures = 0

    def run(self, pending: list[tuple[Row, bytes, str, Any, float]]) -> None:
        if not pending:
            return
        with futures.ThreadPoolExecutor(max_workers=min(BATCH, len(pending))) as pool:
            jobs = [pool.submit(_call, self.cfg.engine, audio, row.seconds) for row, audio, _, _, _ in pending]
            for (row, _, sha, reservation, cost), job in zip(pending, jobs):
                outcome = job.result()
                if outcome.ok:
                    self.ledger.settle(reservation, cost)
                    self._store(row, sha, outcome)
                    self.consecutive_failures = 0
                else:
                    if outcome.submitted:
                        self.ledger.settle(reservation, cost)  # a paid transcription may exist: keep the spend
                    else:
                        self.ledger.release(reservation)  # provably never sent: give the budget back
                    row.state, row.error_kind = 'error', outcome.kind
                    self.consecutive_failures += 1
                report.write_recording(self.rec_dir, row)

    def _store(self, row: Row, sha: str, outcome: Outcome) -> None:
        words = outcome.words if isinstance(outcome.words, list) else []
        entry = {
            'words': words,
            'language': outcome.language,
            'audio_sha256': sha,
            'engine': self.cfg.engine.name,
            'model': self.cfg.engine.model,
            'seconds': row.seconds,
        }
        atomic_write_json(self.cache_dir / f'{_cache_name(sha, self.cfg.engine)}.json', entry)
        row.after = _after_view(words, outcome.language)
        row.state = 'done'


def run_preview(cfg: Config) -> Result:
    out = private_dir(cfg.out, 'preview out')  # owner-only, refused inside any git worktree
    cache_dir = private_subdir(out / 'cache')
    rec_dir = private_subdir(out / 'recordings')
    records = inputs.load_recordings(cfg.snapshot)
    selected, selection = inputs.select_recordings(records, cfg.start, cfg.end, cfg.limit)
    rate = cfg.rate_usd_per_hour
    if rate is None:
        rate = inputs.load_rate_usd_per_hour(cfg.engine.rate_service)
    index = read_json(Path(cfg.audio_dir) / 'index.json', {})
    index = index if isinstance(index, dict) else {}

    rows: list[Row] = []
    for _, record in selected:
        rid = record['id']
        row = Row(rid=rid, recorded_start=str(record.get('recorded_start')), before=production_view(record))
        entry = index.get(rid)
        status = entry.get('status') if isinstance(entry, dict) else None
        row.index_status = None if status is None else str(status)
        rows.append(row)

    ledger = SpendLedger(out / 'ledger.json', budget_usd=cfg.budget_usd)
    batcher = _Batcher(cfg, ledger, cache_dir, rec_dir)
    stop: Optional[str] = None
    pending: list[tuple[Row, bytes, str, Any, float]] = []
    for row in rows:
        path = inputs.audio_path(cfg.audio_dir, row.rid)
        row.coverage, row.seconds = inputs.wav_coverage(path, cfg.max_seconds)
        if row.coverage != 'ready':
            row.state = COVERAGE_STATE[row.coverage]
            report.write_recording(rec_dir, row)
            continue
        audio = path.read_bytes()
        sha = hashlib.sha256(audio).hexdigest()
        cached = _cached(cache_dir, sha, cfg.engine)
        if cached is not None:  # a cache hit costs nothing, even after a stop
            row.cache_hit, row.state = True, 'done'
            row.after = _after_view(cached['words'], cached.get('language'))
            report.write_recording(rec_dir, row)
            continue
        if stop is not None:
            row.state = f'not_run_{stop}'
            report.write_recording(rec_dir, row)
            continue
        cost = float(row.seconds) / 3600.0 * rate
        try:
            reservation = ledger.reserve(cost, purpose='retranscribe')
        except SpendCapReached:
            stop, row.state = 'budget', 'not_run_budget'
            report.write_recording(rec_dir, row)
            continue
        pending.append((row, audio, sha, reservation, cost))
        # Never dispatch past the failure stop: a batch holds at most the calls still allowed to fail.
        if len(pending) >= min(BATCH, TRANSPORT_STOP_AFTER - batcher.consecutive_failures):
            batcher.run(pending)
            pending = []
            if batcher.consecutive_failures >= TRANSPORT_STOP_AFTER and stop is None:
                stop = 'transport'
    batcher.run(pending)
    if batcher.consecutive_failures >= TRANSPORT_STOP_AFTER and stop is None:
        stop = 'transport'

    exit_code = {None: EXIT_OK, 'budget': EXIT_SPEND, 'transport': EXIT_TRANSPORT}[stop]
    for row in rows:
        report.write_recording(rec_dir, row)
    meta = {
        'engine': cfg.engine.name,
        'model': cfg.engine.model,
        'window': {
            'start': cfg.start.isoformat() if cfg.start else None,
            'end': cfg.end.isoformat() if cfg.end else None,
        },
        'limit': cfg.limit,
        'budget_usd': cfg.budget_usd,
        'rate_usd_per_hour': rate,
        'max_seconds': cfg.max_seconds,
        'selection': selection,
        'spend': ledger.snapshot(),
        'stopped': stop,
        'exit_code': exit_code,
    }
    summary = report.build_summary(rows, meta)
    report.write_outputs(out, rows, summary)
    return Result(rows=rows, summary=summary, stop=stop, exit_code=exit_code)
