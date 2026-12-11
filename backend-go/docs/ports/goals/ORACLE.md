# Goals oracle

| Rule | Python behavior | Cases |
| --- | --- | --- |
| goals.read | backend/database/goals.py:382-464 | Empty current, focus preference, active and ended lists, by ID and missing ID |
| goals.create | backend/models/goal.py:56-123, backend/database/goals.py:778-840 | Legacy aliases, canonical create, stale generation |
| goals.focus | backend/database/goals.py:896-1013 | Rank allocation, occupied rank, unfocus |
| goals.lifecycle | backend/database/goals.py:1015-1090,1221-1241 | Atomic detach and legacy soft-abandon |
| goals.detail | backend/database/workstreams.py:567-581 | Goal detail with linked task |
| goals.progress | backend/database/goals.py:1092-1219,637-650,687-702 | Event append/read, legacy progress and daily history |
| goals.patch | backend/database/goals.py:842-894 | Clear a metric, edit metadata and reject empty patch |
| goals.scores | backend/database/action_items.py:1179-1321 | Due-day scoring, created-week aggregates, and invalid dates |

Fixtures contain synthetic owners, rows and a fixed clock. The Captain registers the unit and runs the Python recorder. All responses and side effects remain pending recording.
