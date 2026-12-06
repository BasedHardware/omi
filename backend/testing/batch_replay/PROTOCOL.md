# Offline batch replay protocol v1

Run **A/A** with `backend/testing/batch_replay/run.sh --aa --tier S`. Run the
same pinned inputs against a candidate with
`backend/testing/batch_replay/run.sh --candidate /path/to/batchreplayd --comparator /path/to/batchcompare --tier S`.

For quiet final-state qualification, the driver checks both outcome equivalence
and the Firestore budget. It compares read and write counts separately against
105% of the Python reference on the same prepared inputs, without harness
overhead. The driver passes these counters in both final snapshots and invokes
the Go comparator with `-require-firestore-budget`. Missing cost evidence
prevents a passing qualification.

The driver starts a fresh candidate for each case with
`--listen 127.0.0.1:0`. The process binds only loopback and prints exactly
one readiness line on stdout, `{"port":12345}`, after it starts serving.
Diagnostics go to stderr. The driver gives the candidate a private temporary
directory for its working directory, home and temporary files, and terminates
its process group on completion or failure. Environment variables for remote
services and credentials are absent. Candidate support currently requires
macOS sandbox-exec and a locally runnable binary with any required database
provisioning included in its launcher.

## HTTP

All requests use the loopback listener and return HTTP 200 on success.
A failed request terminates the case with setup status 2. The driver rejects
responses larger than 32 MiB and never follows redirects.

| Method and path | Request | Response |
| --- | --- | --- |
| `POST /replay/v1/step` | `{"step":{"do":"init","case":{...}}}` | `{}` |
| `POST /replay/v1/step` | `{"step":{...}}` containing one unmodified script step | `{}` |
| `GET /replay/v1/checkpoint` | No body | `{"step":2,"records":26}` |
| `GET /replay/v1/records` | No body | UTF-8 canonical `batch-decision/v1` JSONL with one newline after each record |

`init` supplies the digest-pinned corpus case, including its clock, policy,
audio references, recognition timeline key and script. It runs no script
steps and can occur only once. Step handling is synchronous. A response
acknowledges the requested action before the driver issues the next step.
An unsupported step or unsupported clock mode must return an error. Relative
timestamps are seconds from the case epoch. The final checkpoint is an extra
`{"do":"checkpoint"}` appended after the script.

On `checkpoint`, publish the strict decisions visible so far, including any
new status observations. The response gives the zero-based script index
(excluding `init`) and the number of records at that checkpoint in the
append-only stream. The count is nondecreasing and the final count equals
the number of streamed records. The comparator receives the complete stream,
including decisions emitted at each checkpoint. Within a subject, sequence
numbers increase in decision order even across boundary kinds.

Use the SHA-256 hex digest of the canonical case `policy` object as
`envelope.policy_digest`. Synthetic identities and ordering come from the
case. Production storage, services and providers are outside the protocol.
The simulator uses the public corpus timeline as its recognizer and a fixed
synthetic transcript digest key. Both sides derive the per-owner key with
HKDF-SHA256, salt equal to the UTF-8 owner ID, and info equal to
`omi-batch-shadow-digest-v1`. The input key is the UTF-8 string
`omi-batch-replay-v1-synthetic`.

## Result

Exit 0 means zero reported differences, 1 means differences including
unattributed writes, and 2 means an input or setup error or missing simulator
coverage. Output is aggregated
by synthetic case and tier. Candidate streams and the comparator report are
temporary. A/A compares decisions at each checkpoint and at the end. See
[the driver README](driver/README.md) for the simulator coverage.
