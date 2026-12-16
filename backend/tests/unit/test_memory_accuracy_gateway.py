"""The memory eval's live-model client: gateway endpoint resolution, secrets by file, and the fail-closed spend cap.

No network: chat models are injected fakes.
"""

import os
from types import SimpleNamespace

import pytest

from evals.memory_accuracy import gateway
from evals.memory_accuracy import run as run_module
from evals.memory_accuracy.contracts import load_days


class FakeChat:
    def __init__(self, usage=None, fail=False):
        self.usage, self.fail, self.calls = usage, fail, 0

    def invoke(self, messages):
        self.calls += 1
        if self.fail:
            raise RuntimeError('upstream 503')
        return SimpleNamespace(content='{"items": []}', usage_metadata=self.usage)


MESSAGES = [{'role': 'system', 'content': 's' * 300}, {'role': 'user', 'content': 'u' * 2700}]


def test_rate_cards_price_the_baseline_at_its_dearest_band():
    assert gateway.card_rates('gpt-6-luna') == pytest.approx((0.2, 0.9))
    assert gateway.card_rates('omi:auto:memory-l1') == pytest.approx((0.2, 0.9))
    assert gateway.card_rates('omi:auto:public-shared-conversation-chat') == pytest.approx((0.2, 0.9))
    assert gateway.card_rates('omi:auto:dream-verify') is not None
    assert gateway.card_rates('no-such-model') is None


def test_budget_reserves_worst_case_settles_usage_and_fails_closed():
    budget = gateway.Budget(cap_usd=0.01, rate_in=1.0, rate_out=1.0)
    chat = FakeChat(usage={'input_tokens': 1000, 'output_tokens': 100})
    client = gateway.BudgetedChat(None, 'm', budget, chat=chat)
    # Worst case: 3000 chars / 3 = 1000 input tokens + 8192 output tokens at $1/M = $0.009192.
    client.invoke(MESSAGES)
    assert budget.spent_usd == pytest.approx(0.0011) and budget.reserved_usd == pytest.approx(0.0)
    with pytest.raises(gateway.BudgetExceeded):
        client.invoke(MESSAGES)  # 0.0011 + 0.009192 > 0.01: refused before sending
    assert chat.calls == 1 and budget.summary()['refused_calls'] == 1

    failing = gateway.Budget(cap_usd=1.0, rate_in=1.0, rate_out=1.0)
    with pytest.raises(RuntimeError):
        gateway.BudgetedChat(None, 'm', failing, chat=FakeChat(fail=True)).invoke(MESSAGES)
    assert (
        failing.spent_usd == pytest.approx(0.009192) and failing.unpriced_calls == 1
    )  # no usage: charged the reservation


def test_budget_exceeded_stops_the_run_instead_of_scoring_an_empty_conversation():
    wrapped = RuntimeError('invoke')
    wrapped.__cause__ = gateway.BudgetExceeded('cap')
    assert gateway.over_budget(wrapped) and not gateway.over_budget(RuntimeError('other'))
    days = load_days()[:1]
    budget = gateway.Budget(cap_usd=1e-9, rate_in=1.0, rate_out=1.0)
    with pytest.raises(gateway.BudgetExceeded):
        run_module.predict_l1(days, lambda: gateway.BudgetedChat(None, 'm', budget, chat=FakeChat()), workers=1)


def test_endpoints(tmp_path, monkeypatch):
    for name in ('OMI_LLM_GATEWAY_URL', 'OMI_LLM_GATEWAY_SERVICE_TOKEN'):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(gateway.ClientConfigError):
        gateway.resolve_endpoint('gateway', 'gpt-6-luna')
    monkeypatch.setenv('OMI_LLM_GATEWAY_URL', 'http://gateway.local:9080/')
    monkeypatch.setenv('OMI_LLM_GATEWAY_SERVICE_TOKEN', 'env-token')
    endpoint = gateway.resolve_endpoint('gateway', 'gpt-6-luna')
    assert endpoint.base_url == 'http://gateway.local:9080/v1' and endpoint.api_key == 'env-token'
    assert gateway.resolve_endpoint('vertex', 'gemini-3.8-flash').base_url.endswith('/v1')
    assert gateway.resolve_endpoint('vertex', 'omi:auto:dream-verify').base_url.endswith('/v1')
    with pytest.raises(gateway.ClientConfigError):
        gateway.resolve_endpoint('vertex', 'gpt-6-luna')
    with pytest.raises(gateway.ClientConfigError):
        gateway.resolve_endpoint('vertex', 'omi:auto:memory-l1')

    token = tmp_path / 'token'
    token.write_text('file-token\n')
    token.chmod(0o644)
    with pytest.raises(gateway.ClientConfigError):
        gateway.resolve_endpoint('gateway', 'gpt-6-luna', token_file=token)
    token.chmod(0o600)
    assert gateway.resolve_endpoint('gateway', 'gpt-6-luna', token_file=token).api_key == 'file-token'
    link = tmp_path / 'link'
    os.symlink(token, link)
    with pytest.raises(gateway.ClientConfigError):
        gateway.read_token_file(link)
    with pytest.raises(gateway.ClientConfigError):
        gateway.resolve_endpoint('unknown', 'gpt-6-luna')


def test_run_cli_refuses_misuse_before_any_call(tmp_path, monkeypatch):
    monkeypatch.setenv('OMI_LLM_GATEWAY_URL', 'http://gateway.local:9080')
    monkeypatch.setenv('OMI_LLM_GATEWAY_SERVICE_TOKEN', 'env-token')
    assert run_module.main(['--arm', 'replay']) == 2  # no predictions to score
    assert run_module.main(['--arm', 'l1', '--model', 'unpriced-model']) == 2  # no rate card, no explicit prices
    assert run_module.main(['--arm', 'l1', '--budget-usd', '0']) == 2
    # A cap below one call's worst case stops the run with exit 3 before anything is sent.
    out = tmp_path / 'r.json'
    assert run_module.main(['--arm', 'l1', '--days', 'day_01', '--budget-usd', '0.0001', '--out', str(out)]) == 3
    assert not out.exists()


def test_subset_runs_do_not_compare_and_notes_failures_count_as_errors(tmp_path):
    from evals.memory_accuracy import compare
    from evals.memory_accuracy.metrics import score_conversation

    days = load_days()
    gold = run_module.gold_predictions(days)
    run_module.write_predictions(tmp_path / 'p.jsonl', {'clean': gold})
    for day in ('day_01', 'day_02'):
        argv = ['--arm', 'replay', '--condition', 'clean', '--predictions', str(tmp_path / 'p.jsonl')]
        assert run_module.main(argv + ['--days', day, '--out', str(tmp_path / f'{day}.json')]) == 0
    assert compare.main([str(tmp_path / 'day_01.json'), str(tmp_path / 'day_02.json')]) == 2

    conversation = days[0].conversations[0]
    row = score_conversation(days[0], conversation, {**gold[conversation.id], 'notes_error': 'RuntimeError: 503'})
    assert row['error'] == 'RuntimeError: 503'


def test_gateway_http_chat_wire_format_and_usage(monkeypatch):
    seen = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                'choices': [{'message': {'content': '{"items": []}'}}],
                'usage': {'prompt_tokens': 420, 'completion_tokens': 35},
            }

    def fake_post(url, *, headers, json, timeout):
        seen.update(url=url, headers=headers, json=json, timeout=timeout)
        return FakeResponse()

    monkeypatch.setattr(gateway.httpx, 'post', fake_post)
    endpoint = gateway.Endpoint('gateway', 'http://gateway.local:9080/v1', 'tok', {'X-Omi-Service-Caller': 'backend'})
    client = gateway._GatewayHttpChat(endpoint, 'gpt-6-luna', timeout=30.0)
    resp = client.invoke([SimpleNamespace(type='system', content='sys'), SimpleNamespace(type='human', content='hi')])
    assert seen['url'] == 'http://gateway.local:9080/v1/chat/completions'
    assert seen['headers']['Authorization'] == 'Bearer tok'
    assert seen['headers']['X-Omi-Service-Caller'] == 'backend'
    assert seen['json']['messages'] == [{'role': 'system', 'content': 'sys'}, {'role': 'user', 'content': 'hi'}]
    assert seen['json']['max_completion_tokens'] == gateway.MAX_OUTPUT_TOKENS
    assert 'max_tokens' not in seen['json']
    assert resp.content == '{"items": []}'
    assert resp.usage_metadata == {'input_tokens': 420, 'output_tokens': 35}
