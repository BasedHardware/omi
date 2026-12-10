# v3 builder: one rule for an outline model call, and a first-open counter

Two changes. The first is off by default and changes nothing until `OMI_V3_OUTLINE_POLICY` is set. The
second is measurement only.

## `OMI_V3_OUTLINE_POLICY` (default `off`)

On main `service._reconcile_outlines` finds a stretch's stored outline by a key over the whole prompt: the
lines, the account background (profile, bound people, the day's earlier titles) and the preceding
conversation. A change to any of them sends unchanged lines to the model again. Whether to call is decided
by `outline_ready or on_open or preview_key`, written out in three places.

With the policy set, `service._outlines_by_lines` runs in its place:

| Value | What changes |
| --- | --- |
| `key` | An outline is stored and found by `context.lines_key` only (the lines and the preceding conversation; the account background is out of the key and is read only for a call). Stored outlines of stretches a pass did not visit are kept (`outline.with_unvisited`). The full-prompt key, the unpinned-language rekey and the two reliability experiments (`outline_keep_stored`, `outline_context_on_demand`) are not consulted. |
| `due` | `key`, and `outline_due.outline_due(group, stored, caller)` decides the call for a stretch that has a stored outline of other lines (its timing preview). |
| `due_np` | `due`, with the preceding conversation left out of the key. It stays in the prompt. |

`outline_due` answers `call`, `reuse` or `wait`:

- `wait`: the stretch is not outline-ready and the pass is not an open. As on main, the stored outline is
  shown if there is one, else the placeholder.
- `call`: there is no stored outline; or the stretch is locked; or a line before the stored outline's last
  conversation changed, arrived late or went missing; or a locked card starts inside that last conversation;
  or the stretch's words reached `OMI_V3_OUTLINE_DUE_GROWTH` (default 1.5) times the words the stored outline
  read.
- `reuse`: otherwise.

An open pass and a builder pass go through the same rule.

Compared with main at the serving timing (30-minute silence gap, 60-minute lock), where a stored preview is
reused without limit and carried into the locked card: `due` adds a call when an open stretch has grown past
the floor, and one at lock when its lines changed since the stored outline. Beyond what `key` saves, it removes none there. Its
purpose is that a locked card is never titled by an outline that did not read all of its lines.

A reused outline can only extend its last conversation, which is still open: the earlier conversations hold
exactly the lines the call read, and no locked card sits inside the last one. So it names the cards it named
when it was called and no others. The two-hour and size cuts apply to a reused outline as they do to a fresh
one.

Stored rows gain `lines_key`, and under `due` `words` and `head` (a hash of the lines before the last
conversation). Rows written by main lack them: after a switch from `off`, each stretch that is loaded again
is asked once more. The same holds for a switch back.

## `omi_conversations_v3_first_opens_total{age}`

An explicit open is `GET /v1/conversations/{id}` (not `status_poll=1`) or
`GET /v1/conversations/{id}/summary/stream` sent with `X-Omi-Recording-Detail: 1`. The first one for a
`v3_derived` conversation writes `v3_first_opened_at` on the conversation document and counts once, by the
time since the conversation ended: `lt1h`, `1to24h`, `1to7d`, `gt7d`.

- The request does not wait for the write and does not fail with it (`first_open.note` queues it on the
  database pool; errors are logged by type).
- Both routes of one open load the row before either writes, so the write is a transaction that reads the one
  field and writes only when it is absent: one small read and at most one write per conversation, and nothing
  once the field is set.
- `idle_backlog.opened_at` is a different marker (the idle-backlog title claim) and is not reused.
- The field is not in the API response model.
