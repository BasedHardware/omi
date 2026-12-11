# Goals oracle

| Rule | Python behavior | Cases |
| --- | --- | --- |
| goals.read | backend/database/goals.py:382-464 | Empty current, focus preference, active and ended lists, single goal, missing goal, authentication and read admission |
| goals.create | backend/models/goal.py:56-123, backend/database/goals.py:778-840 | Legacy aliases, canonical create with metric bounds and fractional horizon, stale and missing generation, deletion admission |
| goals.focus | backend/database/goals.py:896-1013 | Rank allocation, occupied rank, full focus set, replacement and unfocus |
| goals.lifecycle | backend/database/goals.py:1015-1090,1221-1241 | Atomic detach, retained links, legacy soft-abandon and task-list cache version |
| goals.detail | backend/database/workstreams.py:567-581 | Goal detail with linked tasks and active workstreams |
| goals.progress | backend/database/goals.py:1092-1219,637-650,687-702 | Metric and evidence append, evidence references, replay and conflict, event list and limit, legacy progress and daily history |
| goals.patch | backend/database/goals.py:842-894 | Metric clear, metadata edit, empty patch and missing goal |
| goals.scores | backend/database/action_items.py:1179-1321 | Due-day score, created-week aggregates, empty scores, tab selection and invalid dates |

The 44 fixtures cover all 18 registered routes and use synthetic owners and rows with a fixed clock. The recorder serves the Python
routes against a loopback Firestore emulator. Replay compares HTTP responses, changed documents,
observed Redis keys, effects, and read and write costs. `D1` accounts for the deletion-marker
read inside a fenced Go transaction. The request admission read and ordinary reads remain in
the comparison. Cases that observe the task-list version use a future fixture clock. The
recorder restores the wall clock before it reads Redis, so an old clock would expire the key
before the observation.

Reproduce with `make parity-record UNIT=goals`, `make parity-rerecord UNIT=goals`,
`make parity UNIT=goals`, `make parity-selftest UNIT=goals`, and `make parity-mutate UNIT=goals`.
