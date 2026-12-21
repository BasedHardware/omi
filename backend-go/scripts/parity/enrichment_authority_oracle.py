"""Replay resolved mobile notes with the real Python authority and context readers."""

import argparse
import hashlib
import json
import os
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

host, _, port = os.environ.get('REDIS_TEST_ADDR', '').partition(':')
if host != '127.0.0.1' or not port.isdigit():
    raise SystemExit('Run with scripts/with-redis.sh scripts/with-firestore.sh')
os.environ.update(
    REDIS_DB_HOST=host,
    REDIS_DB_PORT=port,
    REDIS_DB_PASSWORD=os.environ['REDIS_TEST_PASSWORD'],
    OMI_SHAPED_AGENT_MODE='on',
    NOTES_PACKET_V2_MODE='off',
    OPEN_LOOPS_ENABLED='true',
    CONVERSATION_NOTES_AGENT_ENABLED='true',
    STT_CAP_DISPATCH_ENFORCEMENT='true',
    CLOUD_ADMISSION_GATE_ENABLED='true',
)

from enrichment_batch_oracle import OWNER, ROOT, AnonymousCredentials, firestore, replay
from enrichment_gateway_oracle import measure
from enrichment_notes_oracle import isolated_fixture, serving

TEXT = 'Remind me to ship the amber sample on Tuesday and send the final report to our design team.'
SUBSTANTIAL = ' '.join(f'We reviewed sample {i} and agreed to send the final report on Tuesday.' for i in range(9))


class Authority:
    def __init__(self, text):
        self.text = text

    def seed(self, user, row):
        self.start = row['started_at']
        account = {'plan': 'unlimited_v2', 'status': 'active', 'current_period_end': int(self.start.timestamp()) + 86400}
        user.update({'subscription': account, 'language': 'en', 'time_zone': 'UTC'})
        from models.conversation import Conversation

        row.update(client_platform='ios')
        row['transcript_segments'][0].update(text=self.text, end=35, speaker='SPEAKER_03', stt_provider='soniox')
        # Start with the real projection model defaults, then overlay the
        # session binding and server-owned summary fields from the producer.
        projected = Conversation(**row).model_dump()
        self.defaults = {key: value for key, value in projected.items() if key not in row}
        self.defaults['transcript_segments'] = projected['transcript_segments']
        row.update(self.defaults)
        if self.text == TEXT:
            row['has_photos'] = False
        from database.conversations import _protect_json_value

        for field in ('transcript_segments', 'user_corrections'):
            row[field] = _protect_json_value(row[field], OWNER, 'standard')
            row[field + '_compressed'] = True

    def install(self, stack, db):
        from database import _client, auth, calendar_meetings, notifications, users

        for module in (notifications, users, calendar_meetings):
            stack.enter_context(patch.object(module, 'db', db))
        stack.enter_context(patch.object(_client, '_customer_firestore_client', db))
        identity = SimpleNamespace(
            uid=OWNER,
            email=None,
            email_verified=True,
            phone_number=None,
            display_name='Alex Example',
            photo_url=None,
            disabled=False,
        )
        stack.enter_context(patch.object(auth, '_firebase_get_user', return_value=identity))
        stack.enter_context(patch.object(serving, 'get_llm', return_value=self))
        stack.enter_context(patch.object(serving, 'isolated_notes_model', isolated_fixture))

    async def ainvoke(self, messages, **kwargs):
        self.messages = messages
        return SimpleNamespace(
            content=json.dumps(
                {
                    'title': 'Amber sample',
                    'overview': 'Ship on Tuesday.',
                    'emoji': '📝',
                    'category': 'work',
                    'sections': [],
                    'action_items': [{'description': 'Ship sample', 'source_segment_ids': ['s0']}],
                    'events': [],
                }
            )
        )


def check_funding(db):
    # Batch execution enforcement is not live. Exercise the real allowance
    # resolver separately, outside the measured HTTP replay. No fixture grant
    # and no mocked subscription or grant reader.
    from config.plan_catalog import allocation_limit
    from utils import funded_processing

    now = int(datetime.now(UTC).timestamp())
    user = db.collection('users').document(OWNER)
    assert allocation_limit('unlimited_v2', 'transcription') is None
    assert allocation_limit('plus', 'transcription') == 90000
    for plan, end, funded in [
        ('unlimited_v2', now + 86400, True),
        ('unlimited_v2', 1, False),
        ('plus', now + 86400, False),
        ('basic', now + 86400, False),
    ]:
        user.set({'subscription': {'plan': plan, 'status': 'active', 'current_period_end': end}})
        kwargs = {} if funded else {'usage': {'transcription_seconds': 90000, 'speech_seconds': 90000}}
        with measure(db) as counts:
            allowed = funded_processing.allowance(OWNER, firestore_client=db, **kwargs)
        assert allowed.managed == funded, (plan, allowed)
        if funded:
            assert allowed.limit_seconds is None and counts == {'reads': 1}, (allowed, counts)
        print('Funding', plan, funded, counts)
    for invalid in ({'limits': {'transcription_seconds': 'unknown'}}, {'provider': 'unknown'}):
        sub = {'plan': 'unlimited_v2', 'status': 'active', 'current_period_end': now + 86400, **invalid}
        user.set({'subscription': sub})
        assert not funded_processing.allowance(OWNER, firestore_client=db).managed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    result = {}
    for name in ('python', 'effects', 'substantial', 'substantial_effects'):
        db = firestore.Client(project='demo-' + uuid4().hex[:12], credentials=AnonymousCredentials())
        authority = Authority(SUBSTANTIAL if name.startswith('substantial') else TEXT)
        try:
            result[name] = replay(db, name.endswith('effects'), authority=authority)
            if not name.endswith('effects'):
                system, user = authority.messages
                assert system['role'] == 'system' and user['role'] == 'user'
                prompt = (
                    user['content']
                    .replace(authority.start.isoformat(), '<start>')
                    .replace(authority.start.strftime('%a %-d %b %Y, %H:%M UTC'), '<local>')
                )
                assert '<start>' in prompt and '<local>' in prompt
                result[name]['prompt'] = hashlib.sha256(
                    (system['content'][0]['text'] + '\0' + prompt).encode()
                ).hexdigest()
            if name == 'python':
                result[name]['defaults'] = authority.defaults
                check_funding(db)
        finally:
            db.close()
    dest = ROOT / 'internal/adapters/finalizationdocs/testdata/enrichment_authority.json'
    text = json.dumps(result, sort_keys=True, indent=2) + '\n'
    if args.write:
        dest.write_text(text)
    elif dest.read_text() != text:
        raise SystemExit('Resolved enrichment budget drift')


if __name__ == '__main__':
    main()
