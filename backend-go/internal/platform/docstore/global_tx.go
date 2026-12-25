package docstore

import (
	"context"
	"fmt"
	"strings"

	"cloud.google.com/go/firestore"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// GlobalTx is one transaction over documents that belong to no account. Its methods are valid
// only inside the callback, and reads come before writes, as Firestore requires.
type GlobalTx struct {
	store *Store
	tx    *firestore.Transaction
}

// Global runs fn in one transaction over documents that belong to no account: a release
// channel pointer and the manifest it names, an admission control document. Everything fn
// writes commits together or not at all.
//
// It reads no deletion marker, because there is no owner whose marker to read. That is safe
// only while it cannot reach an account's data, so every reference fn passes must be a
// document directly in one of the root collections globalTransactional lists; any other
// reference fails with ErrPath before a call is made. The list is closed and grows by a
// request to the owner of this file, with the Python writer cited.
//
// Firestore aborts and reruns the transaction when a document fn read changes before the
// commit, so fn must be safe to repeat and must decide from what it reads in this run. An
// error fn returns ends the transaction, commits nothing and is returned unchanged.
func (s *Store) Global(ctx context.Context, fn func(*GlobalTx) error) error {
	return classify(s.client.RunTransaction(ctx, func(_ context.Context, tx *firestore.Transaction) error {
		return fn(&GlobalTx{store: s, tx: tx})
	}))
}

// Get reads a document into dst, a pointer to a struct or to a map[string]any. A map keeps a
// stored null apart from an absent field. It reports false when the document does not exist.
func (t *GlobalTx) Get(ref Ref, dst any) (bool, error) {
	doc, err := t.doc(ref)
	if err != nil {
		return false, err
	}
	snapshots, err := t.tx.GetAll([]*firestore.DocumentRef{doc})
	if status.Code(err) == codes.NotFound {
		// A failed RPC says nothing about whether this document exists.
		return false, classifyMarkerRead(err)
	}
	if err != nil {
		return false, err
	}
	if len(snapshots) != 1 || snapshots[0] == nil {
		return false, &CallError{Kind: KindRejected, Code: "UnexpectedSnapshotCount"}
	}
	if !snapshots[0].Exists() {
		return false, nil
	}
	if err := snapshots[0].DataTo(dst); err != nil {
		return false, &CallError{Kind: KindRejected, Code: "Undecodable"}
	}
	return true, nil
}

// Create writes a new document. The transaction fails with ErrExists if one is there.
func (t *GlobalTx) Create(ref Ref, value any) error {
	doc, err := t.doc(ref)
	if err != nil {
		return err
	}
	return t.tx.Create(doc, value)
}

// Set writes a document, replacing any that is there.
func (t *GlobalTx) Set(ref Ref, value any) error {
	doc, err := t.doc(ref)
	if err != nil {
		return err
	}
	return t.tx.Set(doc, value)
}

// Update changes the named fields of an existing document. The transaction fails with
// ErrMissing if there is none, so an update can never bring back a deleted document.
func (t *GlobalTx) Update(ref Ref, fields map[string]any) error {
	doc, err := t.doc(ref)
	if err != nil {
		return err
	}
	updates := make([]firestore.Update, 0, len(fields))
	for path, value := range fields {
		updates = append(updates, firestore.Update{Path: path, Value: value})
	}
	return t.tx.Update(doc, updates)
}

// Delete removes a document. Deleting one that is absent succeeds.
func (t *GlobalTx) Delete(ref Ref) error {
	doc, err := t.doc(ref)
	if err != nil {
		return err
	}
	return t.tx.Delete(doc)
}

func (t *GlobalTx) doc(ref Ref) (*firestore.DocumentRef, error) {
	collection, id, ok := strings.Cut(ref.path, "/")
	if !ok || id == "" || strings.Contains(id, "/") || !globalTransactional(collection) ||
		collection == "ops_kill_switches" && id != "late_rollover_upload" {
		return nil, fmt.Errorf("%w: not a document of a collection open to a global transaction", ErrPath)
	}
	return t.store.client.Doc(ref.path), nil
}

// globalTransactional is the closed list of root collections a global transaction may read
// and write. Each is written by the serving backend today with no deletion marker read, and
// none is keyed under an account's users/{uid}:
//
//   - desktop_update_channels, desktop_release_manifests, desktop_beta_admission:
//     backend/database/desktop_update_channels.py
//   - desktop_beta_breakglass_audits: backend/database/desktop_beta_breakglass.py
//   - desktop_preview_pointers, desktop_preview_manifests: backend/database/desktop_previews.py
//   - announcements: backend/database/announcements.py
//   - client_telemetry_days, client_telemetry_dedup, client_telemetry_observations,
//     client_telemetry_channel_roster: backend/database/client_telemetry.py. Fleet aggregates
//     and an operator's roster; the roster's document id is an account id, as Python stores it.
//   - support_actions, support_audit_log: backend/database/support_actions.py and
//     backend/utils/support_api_auth.py. The operator audit belongs to the pinned plane.
//   - llm_gateway_attempts: backend/database/llm_gateway_accounting.py. Only an attempt with
//     no account is created here; an attempt for an account is written through Fenced.
//   - ops_kill_switches: only late_rollover_upload, which backend/database/late_rollover_reads.py
//     reads. Operators write the others, which switch checkout and privacy caches.
//
// users and account_deletions can never be added: an account's data is written through
// Fenced, which reads the owner's deletion marker in the same transaction.
func globalTransactional(collection string) bool {
	switch collection {
	case "desktop_update_channels",
		"desktop_release_manifests",
		"desktop_beta_admission",
		"desktop_beta_breakglass_audits",
		"desktop_preview_pointers",
		"desktop_preview_manifests",
		"announcements",
		"client_telemetry_days",
		"client_telemetry_dedup",
		"client_telemetry_observations",
		"client_telemetry_channel_roster",
		"support_actions",
		"support_audit_log",
		"llm_gateway_attempts",
		"ops_kill_switches":
		return true
	default:
		return false
	}
}
