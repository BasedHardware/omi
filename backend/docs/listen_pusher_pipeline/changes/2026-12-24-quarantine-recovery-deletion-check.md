# Quarantine recovery checks for deleted audio and asks less often

Quarantine recovery calls the vendors itself, so the provider stage's check for deleted audio
(`2026-12-24-vendor-send-deletion-check.md`) did not cover it. It now runs the same check before the
download and inside every `POST` that carries audio or starts a paid job, for the first and the second vendor.

| Outcome | What happens to the recovery |
|---|---|
| `deleted` | The unit is `failed_held` with the reason `audio_deleted`. Nothing requeues it on its own. No request, no charge. The recording goes on without it |
| `deleted`, and the store's own privacy fence says so too | The intent ends as `cancelled`, as before |
| `span_overlap`, `span_unknown`, nothing billable sent yet | The same intent goes back to `prepared`, unspent, with its audio. It carries `dispatch_cut`, so later pieces of the recording pass it |
| `unavailable`, nothing billable sent yet | The same intent goes back to `prepared`, unspent. Nothing passes it: the next read may allow it |
| The same outcomes after a request that may cost money | The unit is `failed_held` with its audio and the receipt `refused`, as when the allowance denies a second opinion |

A request costs nothing when it never connected, or when the vendor turned it away with 401, 402, 403 or 429.
Any other error, a 5xx or a lost answer may have been charged and counts as paid.

A refusal before the download can only return a `prepared` intent. If another delivery of the same wake has
started its paid request meanwhile, that attempt stays as it is and is not paid twice. A returned intent starts
again under the same token, so a reader that finds an old attempt abandoned ends only the attempt it read.

The request is checked with the decoded length, never the declared one. If the declared time is deleted right
up to its end, the audio is downloaded and decoded first, because live audio may follow the cut.

With the safety net and the multilingual mode both off, the first request is a language probe. It is checked
too, and a refused probe tries no other recognizer. If only the transcription after a paid probe is refused, the
attempt fails with its audio kept, like any other failed attempt, so the probe is not paid again.

A merge chain that is broken, loops or is too long no longer cancels an intent. It cancelled live audio for
good, although such a link can be repaired. All stores now keep the intent and it is `held`.

Refusals count in `omi_batch_pipeline_vendor_dispatch_blocked_total{outcome}` with those of the stage.

## Fewer wakes for a unit that stays held

A delivered wake that could not start used to come back after 120 seconds, forever. On 2026-12-24 about 205
units caused 119,656 wakes in 24 hours and one result. The pause now doubles with each held wake of the same
intent: 2, 4, 8, 16, then at most 30 minutes, with jitter from the second one on. After a payment, older
quarantined audio can therefore wait up to 30 minutes for its next try. A wake whose task could not be created
counts as well.

## Not covered

- The self-hosted recognizer is checked before the download, not again inside its request.
- Shadow recovery (off in every environment) and the operator speech redrive scripts.
- A refusal inside the request whose own write then fails leaves a spent intent. It is settled later like any
  lost result.
