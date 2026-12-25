# Mobile changelog

Add one JSON file per user-facing mobile PR under `unreleased/`:

```json
{
  "change": "One user-friendly sentence"
}
```

Use a unique kebab-case filename, for example `20260924-chat-scrolling.json`.

## Platform-specific changes

A change that only applies to one platform must say so, or it ships to both
stores' release notes — and Apple rejects cross-platform release notes under
Guideline 2.3.10. Tag the fragment:

```json
{
  "change": "Recording controls appear on the Lock Screen and Dynamic Island",
  "platforms": ["ios"]
}
```

`platforms` is a non-empty list from `"ios"` and `"android"`. Omit it for
changes that apply to both. The tag survives collection into
`releases/<version>.json`, and `store-notes` drops the entry from the other
store's text. As a backstop, deriving store notes fails closed if the text
still names the other platform ("Android", "Google Play", "iOS", "iPhone",
"iPad", "Apple").

## When a fragment is required

Every PR that changes production code under `app/` must add a fragment, except
the small fixed set of internal release-control paths allowlisted in
`check-mobile-changelog.py`. The gate compares the PR diff — and the same diff
again on the post-merge push to `main`, where PR labels do not exist — so the
fragment is the only durable exemption.

Internal-only changes (CI, dependencies, release plumbing, refactors with no
user-visible effect) add an explicit exemption fragment instead of notes:

```json
{
  "kind": "none"
}
```

## Style

Write what the user can now do or what got better — impact first, no jargon.
Never say "refactor", "state management", "endpoint", or "cache layer". Keep a
release to a handful of short lines rather than an exhaustive list.

Good fragments:

- "Search across all your memories"
- "Export or delete multiple tasks at once"
- "Drag a task sideways to nest it under another"
- "Calls now show live transcription"

Fragments are stored verbatim: no compression or rewriting happens at authoring
or aggregation time. Fitting the App Store and Play character budgets happens
only when store submission text is derived at release time, and that derived
text is never written back into `releases/<version>.json`.

## Release flow

`python3 .github/scripts/mobile-changelog.py collect --version X.Y.Z` validates
every `unreleased/` fragment, writes `releases/<version>.json` (merging into an
existing release file when the marketing version is collected again), and
removes the consumed fragments. `store-notes --version X.Y.Z --store ios|android`
derives the submission text on demand; a release collected from only `none`
fragments yields "Bug fixes and improvements".

The daily store train builds a fresh, temporary snapshot for each store. It
selects fragments present in the exact candidate build source and merged after
that store's live boundary (iOS: the source of the exact live binary; Play: the
immutable notes-source receipt in the release name). It does not consume
fragments, append to a committed release file, or reuse the other store's version artifact. Manual
`collect` and `store-notes` remain the explicit durable release workflow above.
Detailed notes require an existing strict `v<version>+<build>-ios-cm`,
`-android-cm`, or legacy `-mobile-cm` tag for the exact candidate. The tag must
resolve uniquely to the first-parent history of the checkout. iOS also needs
that identity for its live version/build; mutable review/resubmission dates
are not source proof. Both fragment history and text are read at the candidate
commit, so newer checkout edits cannot appear in an older binary's notes.
Automatic builds without these source tags, conflicting tags, missing history,
unknown live boundaries, and empty platform deltas use "Bug fixes and
improvements". This change does not create tags or add a provider integration;
it does not claim detailed notes are available for untagged automatic builds.

Play train names carry `(g:<hex UTC epoch>,n:<hex UTC epoch or ->)` receipts.
`g` records the current exposure/observation step; `n` records the exact
candidate binary's source commit time. Publication observation and all
rollout hops preserve `n` and the exact notes, while refreshing `g`. Legacy
`(gate …)` names still control rollout waiting, but cannot prove a notes
boundary: they use generic notes until a new train release records one.
Two more hex digits directly after `n` mean that the train saw the release live
above a 5% share: they hold the hours from then to `g` (`ff` means 255 or more).
The weekly release limit reads its start from them. Names stay within Play's 50
characters for versions of up to 8 characters.
The receipts precede the existing automatic-review/rollout suffixes.

The direct GitHub Actions writer checks out full history and tags. The Codemagic
writer unshallows with tags before submission, without switching HEAD.
Missing history still fails closed to generic notes; a failed bootstrap fetch
stops submission. These are repository-only tests and do not publish a release.
