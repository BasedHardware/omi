"""Ask a real model, through the product's own prompts, and keep what it returned.

The recording is the raw text of every completion, so it can be saved and scored again for free after a change to the
saving code. Each worker is a process with its own share of the budget. A run that stops can be started again: whole
conversations already in the file are not asked twice.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
import multiprocessing
from pathlib import Path
import time
from typing import Any

import httpx

from evals.notes_quality import gateway, run, runtime
from evals.notes_quality.answers import perfect
from evals.notes_quality.dataset import Conversation, Dataset
from evals.notes_quality.judge import JUDGE_RULES, judge_prompt
from evals.notes_quality.run import Texts

ATTEMPTS = 3
BYTES_PER_TOKEN = 3  # on the high side for all twelve languages
OUTPUT_ALLOWANCE = 3  # a model writes more than the correct answer, and may think first
JUDGE_OUTPUT_TOKENS = 1500


@dataclass(frozen=True)
class Live:
    """Everything a worker process needs to call the model."""

    endpoint: gateway.Endpoint
    model: str
    rates: tuple[float, float] = (0.0, 0.0)
    cap_usd: float = 0.0


_live: Live | None = None
_budget: gateway.Budget | None = None


def _open(live: Live) -> None:
    global _live, _budget
    _live, _budget = live, gateway.Budget(live.cap_usd, *live.rates)


def ask(chat: Any, messages: Sequence[Any]) -> str:
    """One completion. A busy or failing server is asked again; every attempt is charged to the budget."""
    for attempt in range(ATTEMPTS):
        try:
            return str(chat.invoke(messages).content)
        except httpx.HTTPStatusError as exc:
            if attempt == ATTEMPTS - 1 or exc.response.status_code not in (408, 429, 500, 502, 503, 504):
                raise
        except httpx.TransportError:
            if attempt == ATTEMPTS - 1:
                raise
        time.sleep(2 * 4**attempt)
    raise AssertionError('unreachable')


def _record(work: tuple[Sequence[Conversation], dict[str, Texts]]) -> dict[str, Any]:
    """Record one account. What was finished before a failure is returned with the reason it stopped."""
    conversations, known = work
    rows: dict[str, Texts] = {}
    live, budget = _live, _budget
    assert live is not None and budget is not None
    before, stopped, over = budget.spent_usd, '', False

    def model_for(c: Conversation) -> runtime.Model:
        if c.id in known:
            return run.recorded(known[c.id])
        rows[c.id] = {}

        def model(feature: str, messages: Any) -> str:
            chat = gateway.BudgetedChat(live.endpoint, gateway.lane_for(live.model, feature), budget)
            text = ask(chat, messages)
            rows[c.id].setdefault(feature, []).append(text)
            return text

        return model

    try:
        run.save_account(conversations, model_for)
    except Exception as exc:
        rows.popitem()  # the conversation that was under way
        stopped, over = f'{type(exc).__name__}: {exc}', gateway.over_budget(exc)
    return {'rows': rows, 'spent': budget.spent_usd - before, 'stopped': stopped, 'over_budget': over}


def record(dataset: Dataset, out: Path, live: Live, workers: int) -> dict[str, Any]:
    """Append every new conversation to ``out``. The cap is split between the workers, so it holds for the run."""
    known = run.read_recording(out, model=live.model)
    work = [
        (account, {c.id: known[c.id] for c in account if c.id in known})
        for account in run.accounts(dataset)
        if not all(c.id in known for c in account)
    ]
    result: dict[str, Any] = {
        'already': len(known),
        'recorded': 0,
        'spent_usd': 0.0,
        'stopped': [],
        'over_budget': False,
    }
    if not work:
        return result
    workers = min(workers, len(work))
    share = Live(live.endpoint, live.model, live.rates, live.cap_usd / workers)
    context = multiprocessing.get_context('spawn')
    with context.Pool(workers, _open, (share,)) as pool, out.open('a', encoding='utf-8') as file:
        for done in pool.imap_unordered(_record, work):
            for key, texts in done['rows'].items():
                row = {'id': key, 'model': live.model, 'texts': texts}
                file.write(json.dumps(row, ensure_ascii=False) + '\n')
            file.flush()
            result['recorded'] += len(done['rows'])
            result['spent_usd'] += done['spent']
            result['stopped'] += [done['stopped']] if done['stopped'] else []
            result['over_budget'] |= done['over_budget']
    result['spent_usd'] = round(result['spent_usd'], 4)
    return result


# --- price ------------------------------------------------------------------------------------------------------


def _tokens(text: str) -> float:
    return len(text.encode()) / BYTES_PER_TOKEN


def measure(work: Sequence[Conversation]) -> dict[str, float]:
    """The tokens one account would take, measured on the prompts the product really builds for it."""
    used = {'calls': 0.0, 'in': 0.0, 'out': 0.0, 'judge_calls': 0.0, 'judge_in': 0.0}

    def model_for(c: Conversation) -> runtime.Model:
        answer = run.recorded(perfect(c).texts())

        def model(feature: str, messages: Any) -> str:
            system, user = gateway.split_messages(messages)
            text = answer(feature, messages)
            used['calls'] += 1
            used['in'] += _tokens(system + user)
            used['out'] += _tokens(text) * OUTPUT_ALLOWANCE
            return text

        return model

    outcomes = run.save_account(work, model_for)
    for c in work:
        used['judge_calls'] += 1
        used['judge_in'] += _tokens(JUDGE_RULES + judge_prompt(c, outcomes[c.id].saved, outcomes[c.id].standing))
    return used


def estimate(
    dataset: Dataset, rates: tuple[float, float], judge_rates: tuple[float, float], workers: int
) -> dict[str, float]:
    context = multiprocessing.get_context('spawn')
    totals: dict[str, float] = {}
    with context.Pool(workers) as pool:
        for used in pool.imap_unordered(measure, run.accounts(dataset), chunksize=4):
            for key, value in used.items():
                totals[key] = totals.get(key, 0.0) + value
    # The judge reads each conversation twice: what the model answered, and what was saved.
    judge = 2 * (totals['judge_in'] * judge_rates[0] + totals['judge_calls'] * JUDGE_OUTPUT_TOKENS * judge_rates[1])
    return {
        **{key: round(value) for key, value in totals.items()},
        'record_usd': round((totals['in'] * rates[0] + totals['out'] * rates[1]) / 1e6, 2),
        'judge_usd': round(judge / 1e6, 2),
    }
