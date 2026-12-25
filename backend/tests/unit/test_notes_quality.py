"""The notes, tasks and memories quality set: the data, the scorer on built answers, and the budgeted recorder.

The product is imported on fakes and under its own clock, so everything that saves runs in a fresh process.
"""

from collections import Counter
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from evals.notes_quality import answers, dataset, gateway, judge, run
from evals.notes_quality.runtime import Saved, SavedMemory, SavedTask
from evals.notes_quality.score import Score, score
from llm_gateway.gateway.config_loader import load_gateway_config
from llm_gateway.gateway.errors import GatewayError
from llm_gateway.gateway.resolver import resolve_lane
from testing.pipeline_lab.quality_eval import memory_gauge_receipt
from utils.conversations.owner_attribution import normalized_evidence_quote

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture(scope='module')
def data():
    return dataset.load()


@pytest.fixture(scope='module')
def english():
    rows = dataset._read(dataset.DATA.parent / 'same_everywhere.yaml')
    return next(dataset._build(row) for row in rows if row['lang'] == 'en')


def command(*args, **env):
    return subprocess.run(
        [sys.executable, '-W', 'ignore', '-m', 'evals.notes_quality', *map(str, args)],
        cwd=BACKEND,
        env={**os.environ, 'NO_PROXY': '127.0.0.1', 'no_proxy': '127.0.0.1', **env},
        capture_output=True,
        text=True,
        timeout=300,
    )


def test_the_set_covers_every_language_and_shape(data):
    invented = [c for c in data.conversations if not c.id.startswith(('day-', 'note-'))]
    languages = Counter(c.language for c in invented)
    assert len(invented) == 240 and set(languages) == set(dataset.LANGUAGES) and min(languages.values()) >= 12
    assert [len(p.conversations) for p in data.people] == [20] * 8
    assert set(dataset.SHAPES) == {shape for c in data.all for shape in c.shape}
    assert {c.heard for c in data.all} == set(dataset.HEARD)
    assert max(c.lines[-1].end for c in data.all) > 2.5 * 3600
    assert all(any(belief.old for belief in p.beliefs) for p in data.people)


def test_the_product_finds_every_quote_of_a_fact_in_the_transcript(data):
    lost = []
    for c in data.all:
        spoken = [f' {normalized_evidence_quote(line.text)} ' for line in c.lines]
        for fact in c.facts:
            quotes = [f' {normalized_evidence_quote(quote)} ' for quote in fact.quote]
            lost += [(c.id, quote) for quote in quotes if not any(quote in line for line in spoken)]
    assert lost == []


def test_a_mistake_costs_the_same_in_every_language_before_and_after_saving():
    done = command('selftest', '--quick', '--workers', '2')
    assert done.returncode == 0, done.stdout + done.stderr[-2000:]
    assert '0 problems' in done.stdout


def test_an_answer_that_nobody_said_is_refused():
    row = next(r for r in dataset._read(dataset.DATA.parent / 'same_everywhere.yaml') if r['lang'] == 'en')
    row['answer']['facts'][0]['quote'] = 'I love peanuts'
    with pytest.raises(dataset.DatasetError, match='not in any one line'):
        dataset._build(row)


def test_optional_tasks_and_dates_are_neither_asked_for_nor_wrong(english):
    chairs = dataset.Item('Bring the folding chairs', 'chair', who='A', due=(*english.tasks[0].due, None))
    extra = dataset.Item('Tell his mother', 'mother')
    c = replace(english, tasks=(chairs,), optional=(extra,))
    saved = Saved(False, 'Saturday', '', (SavedTask('Bring the chairs', None), SavedTask('Tell his mother', None)))
    row = score(c, saved, judge.AnchorJudge())
    assert row.tasks == 1.0 and not [p for p in row.problems if 'task' in p]


def test_the_model_judge_ignores_ids_that_do_not_exist_and_asks_once(english, tmp_path):
    saved = answers.perfect(english).unsaved()
    asked = []

    def ask(system, user):
        asked.append(user)
        raw = {'title': True, 'points': ['P1', 'P9'], 'false': [], 'tasks': {'T1': 0, 'T2': 7}, 'facts': ['F1']}
        return 'Here:\n' + json.dumps({**raw, 'tasks_wrong': [0, 5], 'credited': {'S1': 'maybe', 'S2': 'right'}})

    for _ in range(2):
        by = judge.ModelJudge('m', ask, tmp_path / 'verdicts.jsonl')
        verdict = by(english, saved, [m.text for m in saved.memories])
    assert len(asked) == 1
    assert verdict.points == (True, False) and verdict.task_found == (0, None) and verdict.task_wrong == ()
    assert verdict.fact_found == (True,) and verdict.credited == ('absent', 'right')


def test_a_fact_is_not_found_when_the_account_holds_no_memory(english, tmp_path):
    saved = replace(answers.perfect(english).unsaved(), memories=())
    by = judge.ModelJudge('m', lambda _system, _user: '{"title": true, "facts": ["F1"]}', tmp_path / 'verdicts.jsonl')
    assert by(english, saved, []).fact_found == (False,)
    assert by(english, saved, ['A memory from an earlier conversation']).fact_found == (True,)


def test_a_real_loss_is_a_regression_and_noise_is_not():
    def report(values):
        return run.Report(tuple(Score(str(i), 'en', v, None, None, None) for i, v in enumerate(values)), (), 'j')

    base = report([1.0, 0.5] * 20)
    assert run.worse(base, report([0.8, 0.3] * 20))['notes']['regressed']
    assert not run.worse(base, report([0.9, 0.6] * 20))['notes']['regressed']
    with pytest.raises(ValueError):
        run.worse(base, run.Report(base.scores, (), 'another'))


def test_the_gauge_receipt_holds_precision_and_recall_of_everything_saved(english):
    right = answers.perfect(english).unsaved()
    wrong = replace(right, memories=(*right.memories, SavedMemory('x', 'Nora moved to Lyon', True)))
    rows = (score(english, right, judge.AnchorJudge()), score(english, wrong, judge.AnchorJudge()))
    pooled = run.Report(rows, (), 'anchors').pooled
    assert pooled == {
        'memory_precision': pytest.approx(2 / 3, abs=1e-4),
        'memory_recall': 1.0,
        'action_item_precision': 1.0,
        'action_item_recall': 1.0,
    }
    receipt = memory_gauge_receipt(pooled, pooled, items=2, cost_usd=0.1, generated='now')
    assert set(receipt) == {'generated', 'cost_usd', 'items', 'luna', 'candidate'} and receipt['luna'] == pooled


# --- the recorder ------------------------------------------------------------------------------------------------


class FakeGateway:
    """Answers one conversation correctly, in the order the product asks, on the lanes the real gateway has."""

    def __init__(self, c, fail_first=False):
        texts = answers.perfect(c).texts()
        self.left = [texts['conv_structure'][0], texts['memory_l1'][0]]
        self.calls, self.fail, self.lanes = 0, fail_first, []
        outer, config = self, load_gateway_config()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                asked = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                outer.calls += 1
                if outer.fail:
                    outer.fail = False
                    self.send_error(503)
                    return
                try:
                    outer.lanes.append(resolve_lane(config, asked['model']).lane_id)
                except GatewayError:
                    self.send_error(400)
                    return
                body = {
                    'choices': [{'message': {'content': outer.left.pop(0)}}],
                    'usage': {'prompt_tokens': 1000, 'completion_tokens': 100},
                }
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *_args):
                pass

        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'


def test_record_keeps_answers_retries_resumes_and_scores_them(data, tmp_path):
    c = next(c for c in data.conversations if c.id == 'zh-03')
    server = FakeGateway(c, fail_first=True)
    out = tmp_path / 'run.jsonl'
    args = ('record', out, '--only', c.id, '--workers', '1', '--base-url', server.url)
    env = {'OMI_LLM_GATEWAY_SERVICE_TOKEN': 'test-token'}
    try:
        refused = command(*args, '--budget-usd', '0.0001', **env)
        assert refused.returncode == 3 and server.calls == 0 and not out.read_text()
        first = command(*args, **env)
        assert first.returncode == 0, first.stdout + first.stderr[-2000:]
        assert server.calls == 3 and json.loads(first.stdout)['recorded'] == 1
        assert server.lanes == ['omi:auto:conv-structure', 'omi:auto:memory-l1']
        again = command(*args, **env)
        assert again.returncode == 0 and server.calls == 3
    finally:
        server.server.shutdown()
        server.server.server_close()
    scored = command('score', out, '--judge', 'anchors', '--only', c.id, '--workers', '1', '--out', tmp_path / 's.json')
    assert scored.returncode == 0, scored.stdout + scored.stderr[-2000:]
    numbers = json.loads((tmp_path / 's.json').read_text())[0]
    assert numbers['answered']['total']['all'] == 100.0 and numbers['saved']['total']['all'] == 100.0


# --- the gateway client ------------------------------------------------------------------------------------------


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
    assert gateway.card_rates(gateway.SERVING) == pytest.approx((0.2, 0.9))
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


def test_the_reservation_counts_bytes_so_other_scripts_are_not_underpriced():
    budget = gateway.Budget(cap_usd=1.0, rate_in=1.0, rate_out=0.0)
    gateway.BudgetedChat(None, 'm', budget, chat=FakeChat()).invoke([{'role': 'user', 'content': '花' * 3000}])
    assert budget.spent_usd == pytest.approx(0.003)


def test_over_budget_is_found_behind_the_products_own_errors():
    wrapped = RuntimeError('invoke')
    wrapped.__cause__ = gateway.BudgetExceeded('cap')
    assert gateway.over_budget(wrapped) and not gateway.over_budget(RuntimeError('other'))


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
