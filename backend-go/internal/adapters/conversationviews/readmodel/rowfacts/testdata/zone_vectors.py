"""Record what Python does with a non-string stored time_zone (SCA-9191, rowfacts).

Rerun from backend-go/internal/adapters/conversationviews/readmodel/rowfacts:
  git -C <omi object store> show origin/main:backend/utils/conversations/deterministic_minimum.py > /tmp/dm.py
  python3 -I testdata/zone_vectors.py /tmp/dm.py > testdata/zone_vectors.json

notifications.get_cached_user_time_zone returns `str(tz) if tz else ''` (then `or None`).
home_titles.neutralize_minimum_title passes it to deterministic_minimum.fallback_title,
whose _resolve_zone falls back to UTC (None) when ZoneInfo raises. Each vector records
the zone string Python derives and whether the rendered title equals the no-zone title.
"""

import ast
import json
import sys
from datetime import datetime, timezone

source = open(sys.argv[1]).read()
tree = ast.parse(source)
wanted = {'fallback_title', '_resolve_zone', 'DEFAULT_SOURCE_LABEL'}
nodes = [
    n
    for n in tree.body
    if (isinstance(n, ast.FunctionDef) and n.name in wanted)
    or (isinstance(n, (ast.Assign, ast.AnnAssign)) and 'DEFAULT_SOURCE_LABEL' in ast.unparse(n).split('=')[0])
]
scope = {'datetime': datetime, 'timezone': timezone, 'Optional': __import__('typing').Optional, 'tzinfo': __import__('datetime').tzinfo}
exec(compile(ast.Module(body=nodes, type_ignores=[]), 'deterministic_minimum', 'exec'), scope)
fallback_title = scope['fallback_title']

started = datetime(2026, 12, 1, 21, 5, tzinfo=timezone.utc)
utc_title = fallback_title(started, tz_name=None)
values = {
    'int': 5,
    'int-zero': 0,
    'int-negative': -8,
    'float': 1.5,
    'float-zero': 0.0,
    'bool-true': True,
    'bool-false': False,
    'dict': {'name': 'America/New_York'},
    'dict-empty': {},
    'list': ['America/New_York'],
    'list-empty': [],
}
vectors = []
for name, value in values.items():
    tz = str(value) if value else ''  # get_cached_user_time_zone's fetch
    zone = tz or None  # its return
    title = fallback_title(started, tz_name=zone)
    vectors.append({'name': name, 'value': value, 'tz_name': tz, 'same_as_utc': title == utc_title})
control = fallback_title(started, tz_name='America/New_York')
print(json.dumps({'utc_title': utc_title, 'control_differs': control != utc_title, 'vectors': vectors}, indent=1))
