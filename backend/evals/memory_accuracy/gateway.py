"""Live model clients for the eval arms, behind a hard spend cap.

Providers (all OpenAI-compatible chat completions):
  gateway  the Omi LLM gateway: base URL from --base-url or OMI_LLM_GATEWAY_URL, service token from --token-file
           (an owner-only 0600 file) or OMI_LLM_GATEWAY_SERVICE_TOKEN. The model id picks the route, so
           `gpt-6-luna` is the production baseline and a Gemini id is the Vertex PT candidate.
  vertex   the same gateway transport, for a Gemini (Vertex PT) model id; it refuses any other model.
  openai   OpenAI directly: OPENAI_API_KEY, optional OPENAI_BASE_URL.

Secrets are read from the environment or a 0600 file at the moment of use, never from argv.

Every call reserves its worst case (input bytes / 3 tokens at the input rate plus the output ceiling at the output
rate) before it is sent and settles to the reported usage after. A call whose reservation would take the run past
`--budget-usd` raises `BudgetExceeded` and is never sent, so the cap fails closed. Rates come from the gateway's
rate cards (`llm_gateway/config/cost_rate_cards.yaml`, the highest band of every card for the model); a model
without a card needs explicit `--price-in` / `--price-out` (USD per million tokens).
"""

from __future__ import annotations

import argparse
import os
import stat
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import yaml

BACKEND = Path(__file__).resolve().parents[2]
RATE_CARDS = BACKEND / 'llm_gateway' / 'config' / 'cost_rate_cards.yaml'
DEFAULT_MODEL = os.environ.get('OMI_LUNA_MODEL', 'gpt-6-luna')
DEFAULT_BUDGET_USD = 2.0
MAX_OUTPUT_TOKENS = 8192
PROVIDERS = ('gateway', 'vertex', 'openai')


class BudgetExceeded(RuntimeError):
    """The next call could take the run past its cap. Never retried, never scored: the run stops."""


class ClientConfigError(RuntimeError):
    pass


def over_budget(exc: BaseException | None) -> bool:
    """True when `exc` or anything in its cause/context chain is a `BudgetExceeded` (the production extractor wraps
    model errors in its own exception)."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, BudgetExceeded):
            return True
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return False


def split_messages(messages: Sequence[Any]) -> tuple[str, str]:
    """(system text, user text) of a LangChain or dict message list."""

    def text(content: Any) -> str:
        if isinstance(content, list):
            return '\n'.join(str(p.get('text', '')) if isinstance(p, dict) else str(p) for p in content)
        return str(content)

    system: list[str] = []
    user: list[str] = []
    for message in messages:
        role = message.get('role') if isinstance(message, dict) else getattr(message, 'type', '')
        content = message.get('content') if isinstance(message, dict) else getattr(message, 'content', '')
        (system if role == 'system' else user).append(text(content))
    if not user:
        raise ValueError('no_user_message')
    return '\n\n'.join(system), '\n\n'.join(user)


def card_rates(model: str, path: Path = RATE_CARDS) -> tuple[float, float] | None:
    """(input, output) USD per million tokens: the highest band over every card for exactly this model."""
    cards = [
        c
        for c in (yaml.safe_load(path.read_text(encoding='utf-8')) or {}).get('rate_cards', [])
        if c.get('model') == model
    ]
    if not cards:
        return None
    rate_in = max(
        max(c.get('input_micro_usd_per_million', 0), c.get('long_context_input_micro_usd_per_million', 0))
        for c in cards
    )
    rate_out = max(
        max(c.get('output_micro_usd_per_million', 0), c.get('long_context_output_micro_usd_per_million', 0))
        for c in cards
    )
    return rate_in / 1e6, rate_out / 1e6


@dataclass
class Budget:
    cap_usd: float
    rate_in: float  # USD per million input tokens
    rate_out: float  # USD per million output tokens
    spent_usd: float = 0.0
    reserved_usd: float = 0.0
    calls: int = 0
    refused: int = 0
    unpriced_calls: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def reserve(self, input_chars: int, max_output_tokens: int) -> float:
        worst = ((input_chars / 3.0) * self.rate_in + max_output_tokens * self.rate_out) / 1e6
        with self._lock:
            if self.spent_usd + self.reserved_usd + worst > self.cap_usd:
                self.refused += 1
                raise BudgetExceeded(
                    f'budget: next call could cost ${worst:.4f}; spent ${self.spent_usd:.4f} of ${self.cap_usd:.2f}'
                )
            self.reserved_usd += worst
        return worst

    def settle(self, reserved: float, usage: dict[str, Any] | None) -> None:
        """Replace a reservation with the priced usage; with no usage reported, the reservation is the cost."""
        with self._lock:
            self.reserved_usd -= reserved
            self.calls += 1
            if usage and (usage.get('input_tokens') or usage.get('output_tokens')):
                cost = (
                    usage.get('input_tokens', 0) * self.rate_in + usage.get('output_tokens', 0) * self.rate_out
                ) / 1e6
            else:
                self.unpriced_calls += 1
                cost = reserved
            self.spent_usd += cost

    def summary(self) -> dict[str, Any]:
        return {
            'cap_usd': self.cap_usd,
            'spent_usd': round(self.spent_usd, 4),
            'calls': self.calls,
            'refused_calls': self.refused,
            'unpriced_calls': self.unpriced_calls,
            'rates_usd_per_million': [self.rate_in, self.rate_out],
        }


def read_token_file(path: Path) -> str:
    try:
        info = os.lstat(path)
    except OSError:
        raise ClientConfigError('token file not found') from None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ClientConfigError('token file must be a regular file owned by you with mode 0600')
    value = path.read_text(encoding='utf-8').strip()
    if not value:
        raise ClientConfigError('token file is empty')
    return value


@dataclass
class Endpoint:
    provider: str
    base_url: str | None
    api_key: str
    headers: dict[str, str]


def resolve_endpoint(
    provider: str, model: str, *, base_url: str | None = None, token_file: Path | None = None
) -> Endpoint:
    if provider not in PROVIDERS:
        raise ClientConfigError(f'unknown provider {provider!r}')
    if provider == 'vertex' and not model.startswith('gemini'):
        raise ClientConfigError('--provider vertex serves Gemini model ids only; use --provider gateway')
    if provider == 'openai':
        key = read_token_file(token_file) if token_file else os.environ.get('OPENAI_API_KEY', '')
        if not key:
            raise ClientConfigError('--provider openai needs OPENAI_API_KEY or --token-file')
        return Endpoint(provider, base_url or os.environ.get('OPENAI_BASE_URL') or None, key, {})
    url = base_url or os.environ.get('OMI_LLM_GATEWAY_URL', '')
    if not url:
        raise ClientConfigError(f'--provider {provider} needs --base-url or OMI_LLM_GATEWAY_URL')
    token = read_token_file(token_file) if token_file else os.environ.get('OMI_LLM_GATEWAY_SERVICE_TOKEN', '')
    if not token:
        raise ClientConfigError(f'--provider {provider} needs --token-file or OMI_LLM_GATEWAY_SERVICE_TOKEN')
    url = url.rstrip('/')
    return Endpoint(provider, url if url.endswith('/v1') else url + '/v1', token, {'X-Omi-Service-Caller': 'backend'})


class BudgetedChat:
    """An `Invoker` (``.invoke(messages)``) over one endpoint and model, charged to a shared `Budget`."""

    def __init__(self, endpoint: Endpoint, model: str, budget: Budget, *, timeout: float = 180.0, chat: Any = None):
        self.model = model
        self.budget = budget
        if chat is None:
            from langchain_openai import ChatOpenAI

            chat = ChatOpenAI(
                model=model,
                api_key=endpoint.api_key,
                base_url=endpoint.base_url,
                default_headers=endpoint.headers or None,
                max_tokens=MAX_OUTPUT_TOKENS,
                max_retries=0,  # a retry would spend past the reservation; run.py retries through the budget
                timeout=timeout,
            )
        self.chat = chat

    def invoke(self, messages: Sequence[Any]) -> Any:
        system, user = split_messages(messages)
        reserved = self.budget.reserve(len(system) + len(user), MAX_OUTPUT_TOKENS)
        response = None
        try:
            response = self.chat.invoke(messages)
        finally:
            self.budget.settle(reserved, getattr(response, 'usage_metadata', None))
        return response


def add_arguments(parser: argparse.ArgumentParser, *, default_provider: str = 'gateway') -> None:
    parser.add_argument('--provider', choices=PROVIDERS, default=default_provider)
    parser.add_argument('--model', default=DEFAULT_MODEL, help='model id (default: OMI_LUNA_MODEL or gpt-6-luna)')
    parser.add_argument('--base-url', help='gateway or OpenAI-compatible base URL (default from the environment)')
    parser.add_argument(
        '--token-file', type=Path, help='owner-only 0600 file holding the token (never pass it in argv)'
    )
    parser.add_argument('--budget-usd', type=float, default=DEFAULT_BUDGET_USD, help='hard spend cap; fails closed')
    parser.add_argument('--price-in', type=float, help='USD per 1M input tokens, for a model without a rate card')
    parser.add_argument('--price-out', type=float, help='USD per 1M output tokens, for a model without a rate card')


def budget_from_args(args: argparse.Namespace, models: Sequence[str]) -> Budget:
    """One budget for the run, priced at the dearest of the models it may call."""
    if args.budget_usd <= 0:
        raise ClientConfigError('--budget-usd must be positive')
    if args.price_in is not None and args.price_out is not None:
        return Budget(args.budget_usd, args.price_in, args.price_out)
    rates = []
    for model in models:
        found = card_rates(model)
        if found is None:
            raise ClientConfigError(f'no rate card for {model!r}: pass --price-in and --price-out')
        rates.append(found)
    return Budget(args.budget_usd, max(r[0] for r in rates), max(r[1] for r in rates))
