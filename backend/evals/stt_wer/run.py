"""Transcribe public eval blocks with one engine, resumably, behind a hard spend cap.

    python -m evals.stt_wer.run --blocks BLOCKS.json --engine soniox|velma|parakeet --out HYP.jsonl \\
        [--key-file 0600-FILE] [--budget-usd 0.50]

Engines are production's own clients: `soniox` (`utils.stt.soniox_batch.transcribe`, no language hint), `velma`
(`utils.stt.pre_recorded.modulate_prerecorded_from_bytes`, language `multi`), and `parakeet`, production's batch
Parakeet on this CPU through `testing.pipeline_lab.cassette.local_parakeet` (VAD windows, $0; needs the optional
local-STT venv in `$OMI_PIPELINE_LAB_LOCAL_STT_PYTHON`).

Blocks come from public sets only (FLEURS, ASCEND, LibriSpeech): a JSON list of `{block, set, path, reference,
seconds}` with 16 kHz mono PCM16 WAV files, built outside the repository (see README). Vendor keys are read from a
0600 file (or SONIOX_API_KEY / MODULATE_API_KEY) inside this process, never argv. Each block reserves its audio
hours at the transcription rate card (`config/rate_card_v2.json`) before it is sent; a block that would pass
`--budget-usd` is not sent, and the run then exits 3. Score the output with `evals.stt_wer.score`.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import stat
import sys
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

BACKEND = Path(__file__).resolve().parents[2]
RATE_CARD = BACKEND / 'config' / 'rate_card_v2.json'
ENGINES = ('soniox', 'velma', 'parakeet')
KEY_ENV = {'soniox': 'SONIOX_API_KEY', 'velma': 'MODULATE_API_KEY'}
CARD_NAME = {'soniox': 'soniox', 'velma': 'modulate'}
DEFAULT_BUDGET_USD = 0.50

Engine = Callable[[dict[str, Any]], tuple[str, str | None]]  # block -> (text, detected language)


class BudgetExceeded(RuntimeError):
    pass


def usd_per_hour(engine: str) -> float:
    """Rate-card USD per audio hour; local Parakeet costs nothing to run here."""
    if engine == 'parakeet':
        return 0.0
    card = json.loads(RATE_CARD.read_text(encoding='utf-8'))
    return card['transcription'][CARD_NAME[engine]]['micro_usd_per_hour'] / 1e6


def read_key(path: Path) -> str:
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise SystemExit('key file must be a regular file owned by you with mode 0600')
    raw = path.read_text(encoding='utf-8').strip()
    for line in raw.splitlines():
        name, sep, value = line.partition('=')
        if sep and not line.startswith('#') and name.strip().endswith('API_KEY'):
            return value.strip().strip('"\'')
    return raw


def wav_pcm16(path: Path) -> bytes:
    with wave.open(str(path), 'rb') as audio:
        if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (16000, 1, 2):
            raise ValueError('blocks must be 16 kHz mono PCM16 WAV')
        return audio.readframes(audio.getnframes())


def make_engine(name: str) -> Engine:
    os.environ.setdefault('ENCRYPTION_SECRET', secrets.token_hex(16))  # import-chain requirement only
    if name == 'soniox':
        from utils.stt import soniox_batch

        def soniox(block: dict[str, Any]) -> tuple[str, str | None]:
            words, language = soniox_batch.transcribe(
                Path(block['path']).read_bytes(), block['seconds'], failover=False, diarize=True
            )
            return ' '.join(w['text'] for w in words), language

        return soniox
    if name == 'velma':
        from utils.stt.pre_recorded import held_single_attempt, modulate_prerecorded_from_bytes

        def velma(block: dict[str, Any]) -> tuple[str, str | None]:
            # One reservation, one paid POST: production's retries would spend past the cap.
            with held_single_attempt():
                words, language = modulate_prerecorded_from_bytes(
                    Path(block['path']).read_bytes(), diarize=True, return_language=True, language='multi'
                )
            return ' '.join(w['text'] for w in words), language

        return velma
    from testing.pipeline_lab.cassette import local_parakeet

    recorder = local_parakeet.recorder('vad')

    def parakeet(block: dict[str, Any]) -> tuple[str, str | None]:
        words = recorder.recognize(wav_pcm16(Path(block['path'])), None)
        return ' '.join(w.text for w in words), None

    return parakeet


def transcribe_blocks(
    blocks: list[dict[str, Any]],
    engine_name: str,
    engine: Engine,
    out: Path,
    *,
    rate_usd_per_hour: float,
    budget_usd: float,
    workers: int = 4,
) -> dict[str, Any]:
    """Append one row per block to `out` (0600), skipping blocks already there. Numbers-only summary back."""
    done = (
        {row['block'] for row in map(json.loads, out.read_text(encoding='utf-8').splitlines())}
        if out.exists()
        else set()
    )
    pending = [b for b in blocks if b['block'] not in done]
    spent = sum(float(b['seconds']) for b in blocks if b['block'] in done) / 3600 * rate_usd_per_hour
    refused = 0
    lock = threading.Lock()
    if not out.exists():
        out.touch(mode=0o600)

    def one(block: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal spent, refused
        cost = float(block['seconds']) / 3600 * rate_usd_per_hour
        with lock:
            if spent + cost > budget_usd:
                refused += 1
                return None
            spent += cost
        started = time.monotonic()
        row: dict[str, Any] = {'block': block['block'], 'set': block['set'], 'engine': engine_name}
        try:
            text, language = engine(block)
            row.update(text=text, language=language, latency_s=round(time.monotonic() - started, 2))
        except Exception as exc:  # recorded per block and counted as failed by the scorer
            row['error'] = type(exc).__name__
        with lock, out.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + '\n')
        return row

    with ThreadPoolExecutor(max(1, workers)) as pool:
        rows = [row for row in pool.map(one, pending) if row is not None]
    return {
        'engine': engine_name,
        'ran': len(rows),
        'errors': sum('error' in row for row in rows),
        'refused_over_budget': refused,
        'spent_usd_rate_card': round(spent, 4),
        'budget_usd': budget_usd,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--blocks', type=Path, required=True)
    parser.add_argument('--engine', choices=ENGINES, required=True)
    parser.add_argument('--out', type=Path, required=True, help='hypotheses JSONL (appended; resumable)')
    parser.add_argument('--key-file', type=Path, help='0600 file with the vendor API key')
    parser.add_argument('--budget-usd', type=float, default=DEFAULT_BUDGET_USD)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args(argv)
    if args.engine in KEY_ENV:
        if args.key_file:
            os.environ[KEY_ENV[args.engine]] = read_key(args.key_file)
        if not os.environ.get(KEY_ENV[args.engine]):
            print(f'stt_wer: --engine {args.engine} needs --key-file or {KEY_ENV[args.engine]}', file=sys.stderr)
            return 2
    blocks = json.loads(args.blocks.read_text(encoding='utf-8'))
    summary = transcribe_blocks(
        blocks,
        args.engine,
        make_engine(args.engine),
        args.out,
        rate_usd_per_hour=usd_per_hour(args.engine),
        budget_usd=args.budget_usd,
        workers=1 if args.engine == 'parakeet' else args.workers,
    )
    print(json.dumps(summary))
    return 3 if summary['refused_over_budget'] else 0


if __name__ == '__main__':
    sys.exit(main())
