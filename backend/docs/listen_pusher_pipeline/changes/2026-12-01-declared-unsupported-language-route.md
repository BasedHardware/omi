# A declared unsupported language keeps its vendor route

Contract: [batch admission language](../../listen_pusher_pipeline.mdx), the `multilingual_profile` paragraph.
Builds on [multilingual-profile routing](2026-11-26-multilingual-profile-routing.md) (PR 26431).

**Problem.** The multilingual-profile rule stops trusting a *supported* conversation pin (usually the app
language, `en`) for a multi-language user whose own live speech shows a language batch Parakeet cannot
transcribe. Its two intake lines (`_declared_language`, `profile_inherited_language`) drop every declaration
of such a user, though, also an unsupported one. A user who declares Japanese and speaks Japanese live is
exactly such a user. Before the rule their upload was routed by the declaration: `ja` took the vendor route
when it was admitted. Since the rule their upload is `multi`: it goes to the GPU route, each unit is probed,
the probe hears Japanese, the GPU worker refuses the unit (`unsupported_language`), and the unit waits for
the quarantine recovery sweep before a vendor transcribes it.

Measured on one production day after the rule reached the upload service: about 85% of the units GPU workers
refused for language belonged to users who themselves declare an unsupported language (Japanese about three
quarters of all). Units reaching GPU workers already marked "not for Parakeet" were about a seventh of all
units reaching them, six times the share two days earlier; language-probe audio rose about 4.6 times over the
same two days, and vendor route decisions for a declared unsupported language fell to about a third.

**Change.** Behind the per-account rule `declared_unsupported_language_route` (default off): for a
multilingual-profile user, when the declaration (`inherited_language`: the conversation's language first,
then the user's) is a known language Parakeet cannot serve, it stays the declaration and the inherited
language. `select_route` then gives the upload the vendor route at admission
(`policy.stt_route = provider`, `provider_reason = unsupported_language`), no language probe is spent on it
and none of its units is leased to a GPU worker. This is the routing such uploads had before PR 26431; the
"known and not Parakeet's" test is the one `batch_admission_language` already uses
(`known_unsupported_language`), with no language list of its own.

The kept declaration is one value for both intake lines: a conversation language that declares nothing
(`multi`, `auto`, an unknown code) does not hide the user's. So the route is the vendor's also when language
inheritance is switched off (`BATCH_PIPELINE_LANGUAGE_INHERITANCE_ENABLED=false`). That switch restores
per-unit detection input for every upload, so in that mode the units of a kept upload are still probed; only
the GPU lease and the refusal are saved.

Unchanged, with the rule on or off:
- a supported pin (conversation `en`, user `ja`) and an unknown declaration: still dropped and classified on
  audio, as PR 26431 intends;
- a user with no profile hits, and a user in single-language mode: their declaration was never dropped;
- an owner whose legacy sync is on: the admission exclusion decides before any declaration is used (a
  `batch_sync_v1` owner, which skips admission, gets the declared language on its units instead of a probe
  verdict; there is no vendor route while legacy is on);
- the record lane (`batch_live_v1`), which neither change touches.

Serving intake and shadow intake decide through one helper
(`config/batch_pipeline_language.unsupported_declaration_kept`). Shadow intake has no vendor route: it records
the kept declaration on the shadow row and still classifies the unit on its audio, as it did before PR 26431.

**The rule's read.** It is read only for an upload it can change (a multilingual-profile user with an
unsupported declaration), after `warm(uid)` so an account's first upload in a process is not missed. The
answer comes from the process's flag-store snapshot; no customer-database read is added to intake.

**Not covered.** A multilingual-profile user with a *supported* pin whose audio is in an unsupported language
(the Mandarin speaker with the `en` app language) still goes to the GPU, is probed and refused. Routing those
uploads by the probe's verdict is a separate change.

**Rollout.** No rule exists; a merge changes nothing. Admit accounts with the flag tool
(`scripts/omi_flags.py set declared_unsupported_language_route ...`), allow list first. Rollback: deactivate
the rule; uploads already admitted finish on the route they were given.

Readout. These series are fleet-wide: none has an account, cohort or declared-language label, so each moves
only in proportion to the share of such uploads that is admitted, and none can be cut to the admitted cohort.
- `omi_batch_pipeline_language_route_total{surface="worker",route="blocked"}` (labels `surface`,
  `language_class`, `route`): its share of worker units falls.
- `omi_batch_pipeline_vendor_route_decisions_total` (labels `route`, `reason`; one count per upload; `route`
  is `gpu` or a vendor name, `reason` is the selection reason such as `ordered` or `not_in_cohort`, never
  `unsupported_language`): the share of decisions whose `route` is a vendor rises, the `gpu` share falls. It
  is a route-mix signal, not a counter of declared unsupported languages.
- `omi_batch_pipeline_language_probe_audio_seconds_total` (label `outcome`): falls.
- The provider-stt queue: the same vendor calls happen today, later, through recovery.

Per account, the proof is the stored job rows of an admitted account's upload: `policy.stt_route = provider`,
`policy.provider_reason = unsupported_language`, and no worker refusal on its units. A unit sent to the vendor
at admission holds its place in the account's ordered log, which a refused unit does not; watch
admitted-to-text seconds for those uploads.

**Tests.** Unit: the helper against a copy of main's two functions over a matrix of declarations (off equals
main; on changes only an unsupported declaration, gives one kept value to both intake lines with inheritance
on or off, and with inheritance on equals the profile rule's kill switch for it), the real `accept_upload` on
and off and with inheritance off, shadow intake. Firestore emulator
(`tests/integration/test_batch_declared_unsupported_language_route_firestore.py`, in
`scripts/run-emulator-proofs.sh`): two accounts in one database, one admitted; a real upload, the stored job
rows, no probe, nothing in the GPU ring, the vendor stage, the ordered merge and the written conversation.
Pipeline lab: `stt_routing` now models an owner without legacy sync, with scenarios
`stt_route_declared_unsupported_language_vendor` (rule on) and
`stt_route_declared_unsupported_language_gpu_refused` (rule off).
