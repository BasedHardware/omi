"""Regenerate prompts_vectors.json from Python's own desktop_prompts handler.

From backend-go: ../backend/.venv/bin/python -I internal/api/adminopstail/testdata/prompts_vectors.py
The Firestore list is stubbed; everything else is backend/routers/desktop_prompts.py.
"""

import json
import sys
import types
from pathlib import Path

backend = Path(__file__).resolve().parents[5] / 'backend'
sys.path.insert(0, str(backend))
stub = types.ModuleType('database.serving_query_reads')
stub.list_active_desktop_prompt_snapshots = lambda: []
sys.modules['database.serving_query_reads'] = stub
auth = types.ModuleType('utils.other.endpoints')
auth.get_current_user_uid = lambda: None
sys.modules['utils.other.endpoints'] = auth
import routers.desktop_prompts as prompts  # noqa: E402


class Snap:
    def __init__(self, id, data):
        self.id, self.data = id, data

    def to_dict(self):
        return dict(self.data)


DOCS = [
    {'_id': 'a-stars', 'type': 'stars', 'question': 'Rate us?'},
    {'_id': 'b-nps', 'type': 'nps', 'question': 'Recommend?', 'max_per_day': 0, 'trigger': {'kind': 'chat_count', 'count': 3}},
    {'_id': 'c-choice', 'type': 'choice', 'question': 'Pick', 'options': ['1', '2', '3', '4', '5', '6', '7'], 'cta': {'label': 'Go', 'url': 'https://example.org'}},
    {'_id': 'd-beta', 'type': 'banner', 'question': 'Beta only', 'audience': {'channels': ['beta']}},
    {'_id': 'e-build', 'type': 'banner', 'question': 'New builds', 'audience': {'min_build': 500}},
    {'_id': 'f-half', 'type': 'stars', 'question': 'Half', 'audience': {'rollout_pct': 50}},
    {'_id': 'g-double', 'type': 'stars', 'question': 'Double pct', 'audience': {'rollout_pct': 30.0}, 'max_per_day': 2.0},
    {'_id': 'h-zero', 'type': 'stars', 'question': 'Nobody', 'audience': {'rollout_pct': 0}},
    {'_id': 'i-badtype', 'type': 'slider', 'question': 'No'},
    {'_id': 'j-noquestion', 'type': 'stars'},
    {'_id': 'k-renamed', 'id': 'k-explicit', 'type': 'stars', 'question': 'Explicit id'},
    {'_id': 'm-frac-build', 'type': 'banner', 'question': 'Fractional', 'audience': {'min_build': 499.5}},
    {'_id': 'l-empty-channels', 'type': 'nps', 'question': 'All', 'audience': {'channels': []}},
]
QUERIES = [
    {'uid': uid, 'channel': channel, 'build': build}
    for uid in ('user-a', 'user-b', 'user-c', 'user-d')
    for channel, build in (('stable', 0), ('beta', 499), ('beta', 500))
]

cases = []
for q in QUERIES:
    snaps = [Snap(d['_id'], {k: v for k, v in d.items() if k != '_id'}) for d in DOCS]
    stub.list_active_desktop_prompt_snapshots = lambda snaps=snaps: snaps
    prompts.list_active_desktop_prompt_snapshots = stub.list_active_desktop_prompt_snapshots
    got = prompts.get_desktop_prompts(channel=q['channel'], build=q['build'], uid=q['uid'])
    cases.append({**q, 'want': got.model_dump(mode='json')})
docs = [{**{k: v for k, v in d.items() if k != '_id'}, 'id': d.get('id', d['_id'])} for d in DOCS]
out = Path(__file__).with_name('prompts_vectors.json')
out.write_text(json.dumps({'docs': docs, 'cases': cases}, indent=1, sort_keys=True) + '\n')
print(out, len(cases))
