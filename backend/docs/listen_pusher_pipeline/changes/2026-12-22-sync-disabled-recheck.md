# Retry after an account cloud sync opt-out (#29267)

An explicit account opt-out can cause a recording privacy 409 even for
a recording that still allows sync. Older apps may post those bytes on
every pass. Newer apps can keep a terminal refusal after the owner opts
back in.

Both upload routes preserve the 409 code and body. Only a live privacy
walk with an explicit false account setting and an otherwise sync-enabled
source can mark a refusal with `X-Omi-Sync-Disabled: account`. The owner
memo checks new sources against the certified sync setting. Only when
a refusal could be reversible does it read the live account in the same
transaction to distinguish explicit false from null or zero.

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
