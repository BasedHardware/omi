# What released apps need from today's server

People keep old versions for months. Each `.txt` here says what one released app sends and reads, taken from the
source at its tag. `tests/unit/test_released_clients.py` fails when today's API schema
(`docs/api-reference/app-client-openapi.json`) breaks one of them.

    python backend/scripts/released_clients.py check
    git fetch --depth 1 origin tag v1.0.622+1942-ios-cm
    python backend/scripts/released_clients.py add v1.0.622+1942-ios-cm

Add a phone, Mac or Windows release when it ships. Delete a file when nobody can still have that version: the server
sets no minimum version today (`MINIMUM_SUPPORTED_BUILDS` in `config/account_cutover.py` is 0 for every app).

## Reading a file

    GET /v1/conversations  query=limit,offset  ok=200  reads=ServerConversation
    shape ServerConversation: created_at id status?=completed|failed structured.title
    live segments_deleted
    push merge_completed

- `query`, `body`: what the app sends, or already had to send. `ok`: the only success codes it accepts.
- `reads`: the parsers it gives the answer to. `shape` lists what a parser cannot do without. `a.b` is `b` inside `a`.
  `status?=a|b` may be missing, but any other word fails the parse.
- `live`, `push`: events on the listen socket and silent push messages it handles.

`add` keeps only what that release's own server met, so a route or field missing here is not proof that no app uses it.
The Windows app reads answers without a parser, so its files hold routes only.

## When the check fails

An old app cannot be changed. Keep the old answer: leave the field in place, give a new word only to apps that know it,
make a new request field optional. If the break is meant and harmless, add the exact line to `accepted.json` with what a
person on that version sees. A reason that nothing needs any more fails the check too.

The check reads schemas. It cannot see a value whose meaning changed, or a rule inside a handler.
