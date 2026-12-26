# Dream release channel

PUT /v1/users/release-channel follows backend/routers/dream_cohort.py.
Use the authenticated owner and the existing activity hook. Validate the
channel and optional strict positive integer before the feature check.
A disabled feature returns 404. No worker, model, quota or scheduler is involved.

## Reads and implicit state

DREAM_AGENT_ENABLED is opt-in. CAPTURE_COVERAGE_MODE=serve also admits
the true words used by config/refactor_modes.py. When enabled, refresh
dream_control/global at most once every ten seconds per instance. A missing
field permits recording. Only literal true permits it when the field exists.
A refresh failure retains the previous decision, initially disabled. The
read uses FencedRead, adding a marker check to the cold control lookup.

## Writes and crash points

Merge dream_release_channel and dream_app_build on users/{uid} in the
same fenced commit. Omission clears the build. A crash before the commit
leaves the previous pair. A lost 204 can be retried. The last commit wins
and the account deletion fence is checked even on a control cache hit.
Replay compares the response, both fields, activity and privacy side effects
on the emulator. No production routing is included.

## Crash and race table

| Interruption | Result |
| --- | --- |
| Process restart | The next enabled request refreshes the switch. |
| Deletion before commit | The marker read refuses the merge. |
| Competing clients | The later commit replaces both fields. |
| Lost response | A retry reasserts the supplied pair. |

## Request metrics

The combined registry check measures 10,068 possible request-counter series
with seven new bindings and one registration error reason. Raise the ceiling by 68 (0.68 percent)
to admit the full local registry. No label gains an unbounded value. A
selection that omits these units mounts no additional series.
