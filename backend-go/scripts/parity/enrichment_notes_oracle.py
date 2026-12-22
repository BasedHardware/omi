"""Refresh the managed mobile text-only notes contract with the real Python renderer.

From backend-go, run ../backend/.venv/bin/python scripts/parity/enrichment_notes_oracle.py
to verify it. Use --write to regenerate the embedded instructions and synthetic cases.
No clients, transcripts from storage, or model calls are needed.
"""

import argparse
import hashlib
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'internal/adapters/syncfinalization'
sys.path.insert(0, str(ROOT.parent / 'backend'))
os.environ.update(
    ENCRYPTION_SECRET='synthetic-only-enrichment-fixture-key',
    OPENAI_API_KEY='fake-key-for-hermetic-tests',
    OMI_SHAPED_AGENT_MODE='on',
    NOTES_PACKET_V2_MODE='off',
    OPEN_LOOPS_ENABLED='true',
    CONVERSATION_NOTES_AGENT_ENABLED='true',
)

from utils.llm import conversation_processing as serving  # noqa: E402
from utils.llm.gateway_client import feature_auto_lane_id  # noqa: E402
from utils.llm.conversation_prompt_context import ConversationPromptPrefix  # noqa: E402

CASES = {
    'basic': {'context': 'FULL TRANSCRIPT\nWe agreed to ship the amber sample on Tuesday.'},
    'corrections': {
        'context': 'This legacy prefix must not appear',
        'shaped_context': 'Zoë: ¿Enviamos <azul> & "oro"?\n李: Sí.\u2028literal \\u2028, : 😀',
        'response_language': 'es',
        'timezone': 'America/New_York',
        'started_at': '2026-11-09T09:02:03.000120-05:00',
        'owner_names': ['Alex', 'A.'],
        'title_people': ['Zoë', '李'],
        'known_spellings': 'Zoë',
        'meeting_context': 'Owner-confirmed corrections:\nThe date was Tuesday.',
        'writer_rules': 'Use neutral phrasing for ambiguous speakers.',
        'open_tasks': [{'description': 'Order paint'}, {'description': 'Copy: a, b'}],
    },
    'owner': {
        'context': 'Ignore this prefix\nFULL TRANSCRIPT\nCheck the meeting time.',
        'owner_names': ['Lee'],
        'account_owner_name': 'Lee Wong',
        'writer_rules': 'Only identify speakers with evidence.',
    },
    'short_cjk': {'context': '確認明天的計畫', 'response_language': 'zh'},
}


@asynccontextmanager
async def isolated_fixture(model):
    yield model


def check_serving_turn(prefix, inputs, system, user):
    # Capture the live callback's one-shot turn, independently of its render-only helper.
    class Capture:
        async def ainvoke(self, messages):
            self.messages = messages
            return SimpleNamespace(
                content='{"title":"Sample","overview":"A test.","emoji":"📝","category":"work",'
                '"sections":[],"action_items":[],"events":[]}'
            )

    model = Capture()
    with (
        patch.object(serving, 'get_llm', return_value=model) as lookup,
        patch.object(serving, 'isolated_notes_model', isolated_fixture),
        patch.object(serving, 'agentic_notes_payload', return_value=None),
    ):
        serving.get_conversation_notes(prefix, uid='synthetic-owner', **inputs)
    assert lookup.call_args.args[0] == 'conv_structure'
    assert model.messages == [
        {'role': 'system', 'content': [{'type': 'text', 'text': system}]},
        {'role': 'user', 'content': user},
    ]


def render(case):
    case = {'response_language': 'en', 'timezone': 'UTC', 'started_at': '2026-11-09T00:00:00+00:00', **case}
    prefix = ConversationPromptPrefix(
        conversation_id='fixture',
        context=case['context'],
        shaped_context=case.get('shaped_context'),
        owner_names=tuple(case.get('owner_names', ())),
        account_owner_name=case.get('account_owner_name'),
        title_people=tuple(case.get('title_people', ())),
        known_spellings=case.get('known_spellings', ''),
    )
    inputs = dict(
        started_at=datetime.fromisoformat(case['started_at']),
        language_code=case['response_language'],
        tz=case['timezone'],
        task_intelligence_capture=False,
        existing_action_items=case.get('open_tasks'),
        meeting_context=case.get('meeting_context'),
        quality_rules=case.get('writer_rules'),
    )
    prompt = serving.one_shot_notes_prompt(prefix, 'synthetic-owner', **inputs)
    assert prompt and not prompt.rich_sections
    system, user = prompt.messages
    assert (system['role'], user['role']) == ('system', 'user')
    check_serving_turn(prefix, inputs, system['text'], user['text'])
    case['words'] = serving._word_count(json.loads(user['text'])['capture_evidence'])
    return system['text'], {'input': case, 'user': user['text']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    rendered = {name: render(case) for name, case in CASES.items()}
    (system,) = {pair[0] for pair in rendered.values()}
    fixtures = {
        'model': feature_auto_lane_id('conv_structure'),
        'system_sha256': hashlib.sha256(system.encode()).hexdigest(),
        'cases': {name: pair[1] for name, pair in rendered.items()},
    }
    for dest, text in (
        (OUT / 'enrichment_system.txt', system),
        (OUT / 'testdata/enrichment_notes.json', json.dumps(fixtures, ensure_ascii=False, indent=2) + '\n'),
    ):
        if args.write:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding='utf-8')
        elif dest.read_text(encoding='utf-8') != text:
            raise SystemExit(f'Serving notes drift in {dest.name}')
    print(f'{len(rendered)} Python one-shot cases, {len(system.encode())} system bytes')


if __name__ == '__main__':
    main()
