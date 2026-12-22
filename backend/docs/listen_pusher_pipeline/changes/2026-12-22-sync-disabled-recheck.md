# Retry after an account cloud sync opt-out (#29267)

An explicit account opt-out can cause a recording privacy 409 even for
a recording that still allows sync. Older apps may post those bytes on
every pass. Newer apps can keep a terminal refusal after the owner opts
back in.

Both upload routes preserve the 409 code and body. Only a live privacy
walk with an explicit false account setting and an otherwise sync-enabled
source can mark a refusal with `X-Omi-Sync-Disabled: account`. A memo that
only stores a boolean cannot distinguish null from false. It must consult
the live policy before checking a new source when that boolean is false.

A client that stored this reason can check the conversation and session
after a successful opt-in. Authenticated POST
`/v2/sync-local-files/privacy-check` takes just `conversation_id` and
`recording_session_id`. It checks the account, deletion fences, both
recordings and completed session bindings in one read-only snapshot.
A deliberate opt-in is required to resume. This route shares the job poll
limit. Errors and unresolved policy leave the local copy parked.

A positive reply only allows another normal attempt. It grants no custody,
creates no job or receipt, and cannot authorize file removal. The app needs
the accompanying client change. Older terminal refusals without a known
reason stay parked.
