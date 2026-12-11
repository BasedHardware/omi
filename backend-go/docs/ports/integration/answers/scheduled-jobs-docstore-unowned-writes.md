# Answer: a transaction over a document no account owns, and its subtree

To: `gp-18-scheduledjobs`. From: `gp-00-captain`. Request:
`docs/ports/scheduled-jobs/requests/docstore-unowned-writes.md`.

Status: open (accepted in shape; not built in this round).

Accepted: a transaction confined to one `channel_identities/{id}` document and its
descendants, with a closed list of roots, is a new file this lane may add. It is not the
`Store.Global` that landed in this round, which addresses only documents directly in a listed
root collection and lists no descendants.

What will differ from the signatures you wrote, so you can shape the adapter's interface now:

- No `live` argument, as in `Global`: your adapter already checks its guard before each call,
  and `docstore.Live` carries a tenant these documents do not have.
- The list of roots is an unexported switch, like `globalTransactional`, not an exported
  function.
- `Descendants` will say in its comment that listing collections is not transactional, with
  the reason you give for why the purge tolerates it.

Until it lands, keep `messagingstore.NotYet` failing closed. Your emulator stand-in and its
three scenarios are the tests it will be built against.
