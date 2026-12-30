"""Live model clients for the eval arms, behind a hard spend cap.

Providers (all OpenAI-compatible chat completions):
  gateway  the Omi LLM gateway: base URL from --base-url or OMI_LLM_GATEWAY_URL, service token from --token-file
           (an owner-only 0600 file) or OMI_LLM_GATEWAY_SERVICE_TOKEN. The model id picks the route, so
           `gpt-6-luna` is the production baseline and a Gemini id is the Vertex PT candidate.
  vertex   the same gateway transport, for a Gemini (Vertex PT) model id; it refuses any other model.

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
from types import SimpleNamespace
from typing import Any, Sequence

import httpx
import yaml

BACKEND = Path(__file__).resolve().parents[2]
GATEWAY_CONFIG = BACKEND / 'llm_gateway' / 'config'
RATE_CARDS = GATEWAY_CONFIG / 'cost_rate_cards.yaml'
ROUTE_OVERRIDES = GATEWAY_CONFIG / 'generated_route_overrides.yaml'
ROUTE_LANES = GATEWAY_CONFIG / 'lanes.yaml'
ROUTE_ARTIFACTS = GATEWAY_CONFIG / 'route_artifacts.yaml'
AUTO_LANE_PREFIX = 'omi:auto:'
DREAM_LANE_MODELS = {'omi:auto:dream-reasoning': 'gemini-3.8-flash', 'omi:auto:dream-verify': 'gemini-3.8-flash'}
DEFAULT_MODEL = os.environ.get('OMI_LUNA_MODEL', 'gpt-6-luna')
DEFAULT_BUDGET_USD = 2.0
MAX_OUTPUT_TOKENS = 8192
PROVIDERS = ('gateway', 'vertex')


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


def lane_model(model: str) -> str | None:
    """Resolve an ``omi:auto:<lane>`` gateway lane id to its configured primary model id, or None."""
    if not model.startswith(AUTO_LANE_PREFIX):
        return None
    if model in DREAM_LANE_MODELS:
        return DREAM_LANE_MODELS[model]
    slug = model.removeprefix(AUTO_LANE_PREFIX)
    if ROUTE_OVERRIDES.exists():
        for entry in (yaml.safe_load(ROUTE_OVERRIDES.read_text(encoding='utf-8')) or {}).get(
            'generated_route_overrides', []
        ):
            feature = str(entry.get('feature') or '').replace('_', '-')
            if feature == slug:
                primary = (entry.get('primary') or {}).get('model')
                if primary:
                    return str(primary)
    if ROUTE_LANES.exists() and ROUTE_ARTIFACTS.exists():
        active_route = None
        for entry in (yaml.safe_load(ROUTE_LANES.read_text(encoding='utf-8')) or {}).get('lanes', []):
            if entry.get('lane_id') == model:
                active_route = entry.get('active_route')
                break
        if active_route:
            for entry in (yaml.safe_load(ROUTE_ARTIFACTS.read_text(encoding='utf-8')) or {}).get('route_artifacts', []):
                if entry.get('route_artifact_id') == active_route:
                    primary = (entry.get('primary') or {}).get('model')
                    if primary:
                        return str(primary)
    return None


def card_rates(model: str, path: Path = RATE_CARDS) -> tuple[float, float] | None:
    """(input, output) USD per million tokens: the highest band over every card for this model or gateway lane."""
    resolved = lane_model(model) or model
    cards = [
        c
        for c in (yaml.safe_load(path.read_text(encoding='utf-8')) or {}).get('rate_cards', [])
        if c.get('model') == resolved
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
    if provider == 'vertex':
        resolved = lane_model(model) or model
        if not resolved.startswith('gemini'):
            raise ClientConfigError('--provider vertex serves Gemini models/lanes only; use --provider gateway')
    url = base_url or os.environ.get('OMI_LLM_GATEWAY_URL', '')
    if not url:
        raise ClientConfigError(f'--provider {provider} needs --base-url or OMI_LLM_GATEWAY_URL')
    token = read_token_file(token_file) if token_file else os.environ.get('OMI_LLM_GATEWAY_SERVICE_TOKEN', '')
    if not token:
        raise ClientConfigError(f'--provider {provider} needs --token-file or OMI_LLM_GATEWAY_SERVICE_TOKEN')
    url = url.rstrip('/')
    return Endpoint(provider, url if url.endswith('/v1') else url + '/v1', token, {'X-Omi-Service-Caller': 'backend'})


_ROLE_MAP = {'human': 'user', 'ai': 'assistant', 'system': 'system', 'user': 'user', 'assistant': 'assistant'}


def _wire_messages(messages: Sequence[Any]) -> list[dict[str, Any]]:
    wire: list[dict[str, Any]] = []
    for message in messages:
        raw_role = message.get('role') if isinstance(message, dict) else getattr(message, 'type', 'user')
        content = message.get('content') if isinstance(message, dict) else getattr(message, 'content', '')
        wire.append({'role': _ROLE_MAP.get(str(raw_role), 'user'), 'content': content})
    return wire


class _GatewayHttpChat:
    """Single-attempt OpenAI-compatible HTTP client targeting the configured Omi LLM gateway."""

    def __init__(self, endpoint: Endpoint, model: str, *, timeout: float = 180.0):
        if not endpoint.base_url:
            raise ClientConfigError('gateway base URL is required')
        self.url = endpoint.base_url.rstrip('/') + '/chat/completions'
        self.model = model
        self.timeout = timeout
        self.headers = {
            'Authorization': f'Bearer {endpoint.api_key}',
            'Content-Type': 'application/json',
            **endpoint.headers,
        }

    def invoke(self, messages: Sequence[Any]) -> SimpleNamespace:
        # Single attempt: retries would spend past the budget reservation (run.py retries through the budget).
        response = httpx.post(
            self.url,
            headers=self.headers,
            json={
                'model': self.model,
                'messages': _wire_messages(messages),
                'max_completion_tokens': MAX_OUTPUT_TOKENS,
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        body = response.json()
        choices = body.get('choices') or []
        content = ((choices[0].get('message') or {}).get('content') if choices else '') or ''
        raw_usage = body.get('usage') or {}
        usage = None
        if raw_usage.get('prompt_tokens') is not None or raw_usage.get('completion_tokens') is not None:
            usage = {
                'input_tokens': int(raw_usage.get('prompt_tokens') or 0),
                'output_tokens': int(raw_usage.get('completion_tokens') or 0),
            }
        return SimpleNamespace(content=content, usage_metadata=usage)


class BudgetedChat:
    """An `Invoker` (``.invoke(messages)``) over one endpoint and model, charged to a shared `Budget`."""

    def __init__(self, endpoint: Endpoint, model: str, budget: Budget, *, timeout: float = 180.0, chat: Any = None):
        self.model = model
        self.budget = budget
        self.chat = chat if chat is not None else _GatewayHttpChat(endpoint, model, timeout=timeout)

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
