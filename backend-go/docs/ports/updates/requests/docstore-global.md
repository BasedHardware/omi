# Request: non-tenant document reads and transactions in `docstore`

From lane `gp-13-updates`, 2026-12-10. For: `gp-00-captain` (new files `internal/platform/docstore/global_*.go`, contracts §"Firestore, non-tenant data").

## What

Every document the updates unit stores is in a root collection and belongs to no tenant:

| Collection | Document id | Read by | Written by |
| --- | --- | --- | --- |
| `desktop_update_channels` | `macos-stable`, `macos-beta` | appcast, download routes | promote, promote-candidate, break-glass |
| `desktop_release_manifests` | release id | the same, `GET /v2/desktop/releases/{id}` | register, promote-candidate, break-glass |
| `desktop_beta_admission` | `control` | promote-candidate | reserve, admission, break-glass |
| `desktop_beta_breakglass_audits` | audit id | break-glass | break-glass |
| `desktop_preview_pointers` | slug | preview routes | publish, delist |
| `desktop_preview_manifests` | `<slug>:<source_sha>` | preview routes | publish |
| `desktop_update_policy` | `current` | update-policy | nobody in the backend |

`docstore.Reader` is closed to this lane by archcheck, and `Store.Fenced` needs an owner whose deletion marker it reads: there is no owner here.

## Signatures wanted

```go
// GlobalCollections is the closed allow-list of root collections that hold no tenant data.
// A Ref outside it is refused with ErrPath, so a global read can never reach users/**.
func GlobalCollections() []string

// ReadGlobal reads 1 to 100 documents of allow-listed root collections in one
// non-transactional batch, in input order. An absent document is a Snapshot with
// Exists false; an RPC failure is an error, never "absent".
func (s *Store) ReadGlobal(ctx context.Context, live Live, refs []Ref) ([]Snapshot, error)

// GlobalTx runs fn in one Firestore transaction over allow-listed root collections. It reads
// no deletion marker. fn may run more than once. A live.Err() before commit aborts.
func (s *Store) GlobalTx(ctx context.Context, live Live, fn func(*GlobalTx) error) error

// GlobalTx is one such transaction. Reads come before writes, as Firestore requires.
type GlobalTx struct{ /* unexported */ }

func (t *GlobalTx) Get(ref Ref) (Snapshot, error)       // fields as map[string]any, timestamps as time.Time
func (t *GlobalTx) Create(ref Ref, fields map[string]any) error // ErrExists when the document exists
func (t *GlobalTx) Set(ref Ref, fields map[string]any) error
func (t *GlobalTx) Delete(ref Ref) error

// ErrExists is returned by Create for a document that already exists.
var ErrExists = errors.New("docstore: document exists")
```

`Snapshot.Fields` as `map[string]any` is needed (not a struct destination): the manifest contract refuses unknown fields and distinguishes a missing field from null, so the rule must see the document as stored (`rules.ValidateManifest`, `rules.ReadControl`).

## Why transactions and not single writes

- A pointer move reads the pointer and the manifest and writes the pointer under an expected generation (`backend/database/desktop_update_channels.py:398-482`).
- Beta admission reads the control document, the pointer and the manifest, then writes pointer, manifest and control together (`:485-534`).
- Break-glass reads audit, control, pointer and both manifests, then writes the audit, the paused control and the pointer in one commit (`backend/database/desktop_beta_breakglass.py`, its four references at `:177-180`).
- Preview publish creates the manifest and advances the slug pointer together (`backend/database/desktop_previews.py:262-284`).

A transition that commits half is a channel that points at a manifest that does not exist.

## Until then

`internal/adapters/updatesstore` declares `PointerSource` and the unit declares `Previews` and `Policies`; nothing implements them. The nine routes over these documents are not built. The cost meter (`docstore` accounting) must count `ReadGlobal` and `GlobalTx` operations, or parity `cost_over` cannot be computed for this unit.
