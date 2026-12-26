# Dream release channel

Only PUT /v1/users/release-channel is bound here. The client hint replaces
the old build even when the new one is missing. Model admission, operator
commands and report generation stay separate.

| Contract | Test |
| --- | --- |
| DREAM_AGENT_ENABLED uses the legacy parser unless CAPTURE_COVERAGE_MODE serves globally. | TestDefaultOff |
| Strict positive build, literal channel, forbidden extras, switch, activity, deletion and resulting documents | TestDreamCohort in cmd/apidreplay |

Record unit dream-cohort into ../backend-go/cmd/apidreplay/testdata/dream-cohort
from backend using the port_goldens recorder. Serving needs the shared activity
writer, access to dream_control/global and fenced owner merges. Keep it out of
the production allowlist.

The Dream scheduler runs a canary or drains work, and the summary retry
sweep reports actual claim outcomes. An admission-only acknowledgement
would lose the results used to decide retries. Leave those on Python.
Dream reports also need owner eligibility and budgeted target resolution
before they can share a mount with a Go reader.
