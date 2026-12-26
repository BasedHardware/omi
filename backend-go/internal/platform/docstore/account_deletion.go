package docstore

import (
	"context"
	"errors"
	"time"

	"cloud.google.com/go/firestore"
)

// DeletionState is the small authority outside users. Callers may replace only
// the marker and destructive gate. They cannot write arbitrary tenant data.
type DeletionState struct {
	Marker, Gate, Hold map[string]any
}

// ChangeDeletion serializes admission, restore and worker transitions against
// Fenced writers and legal holds. The callback can be retried.
func (s *Store) ChangeDeletion(ctx context.Context, live Live, change func(DeletionState) (marker, gate map[string]any, err error)) error {
	return s.deletionTx(ctx, live, func(tx *Tx, state DeletionState) error {
		marker, gate, err := change(state)
		if err != nil {
			return err
		}
		if marker != nil {
			if err = tx.Set(Ref{MarkerCollection + "/" + tx.owner}, marker); err != nil {
				return err
			}
		}
		// Match Python's batch_privacy_late_intents: the completed wipe and
		// its post-window erasure obligation must survive or abort together.
		if marker["wipe_status"] == "completed" {
			updated, ok := marker["wipe_updated_at"].(time.Time)
			if !ok || updated.IsZero() {
				return errors.New("docstore: missing wipe completion time")
			}
			intent := s.client.Collection("batch_privacy_late_sweeps").NewDoc()
			if err := tx.Create(Ref{"batch_privacy_late_sweeps/" + intent.ID}, map[string]any{
				"uid": tx.owner, "reason": "account_deleted", "conversation_id": "",
				"changed_at": ServerTimestamp, "execute_at": updated.Add(10 * time.Minute),
			}); err != nil {
				return err
			}
		}
		if gate != nil {
			return tx.Set(Ref{"legal_hold_deletion_gates/" + tx.owner}, gate)
		}
		return nil
	})
}

func (s *Store) deletionTx(ctx context.Context, live Live, fn func(*Tx, DeletionState) error) error {
	uid := live.Tenant()
	if _, err := Doc("users", uid); err != nil {
		return err
	}
	var response firestore.CommitResponse
	var rotated map[string]struct{}
	err := s.client.RunTransaction(ctx, func(_ context.Context, raw *firestore.Transaction) error {
		if err := live.Err(); err != nil {
			return err
		}
		tx := &Tx{store: s, tx: raw, owner: uid}
		var state DeletionState
		for name, dst := range map[string]*map[string]any{MarkerCollection: &state.Marker, "legal_holds": &state.Hold, "legal_hold_deletion_gates": &state.Gate} {
			if _, err := tx.Get(Ref{name + "/" + uid}, dst); err != nil {
				return err
			}
		}
		if err := fn(tx, state); err != nil {
			return err
		}
		if err := live.Err(); err != nil {
			return err
		}
		if err := tx.rotatePrivacyTokens(); err != nil {
			return err
		}
		rotated = tx.privacyPaths
		return live.Err()
	}, firestore.WithCommitResponseTo(&response))
	if err == nil {
		s.notifyPrivacyCommits(ctx, rotated, &response)
	}
	return classify(err)
}

// HoldClear treats malformed hold authority as a refusal.
func (d DeletionState) HoldClear() bool {
	h := d.Hold
	return h == nil || (h["active"] == false && h["schema_version"] == "legal_hold.v1" && (h["issuer"] == "admin" || h["issuer"] == "legal_hold_service"))
}

// OwnsDeletion checks both authorities on every destructive commit.
func (d DeletionState) OwnsDeletion(uid, job, token string, now time.Time) bool {
	m, g := d.Marker, d.Gate
	until, hasLease := g["expires_at"].(time.Time)
	due, hasDue := m["wipe_due_at"].(time.Time)
	return hasLease && hasDue && d.HoldClear() && job != "" && token != "" && m["uid"] == uid && m["wipe_job_id"] == job &&
		m["wipe_status"] == "running" && m["go_lease"] == token && !due.IsZero() && !now.Before(due) &&
		g["uid"] == uid && g["kind"] == "account_deletion" && g["state"] == "running" && g["token"] == token && now.Before(until)
}

// ErrDeletionLease is returned if a page loses destructive authority.
var ErrDeletionLease = errors.New("docstore: deletion lease lost")

// PortabilityParents includes absent conversation documents with retained photos.
func (t *Tx) PortabilityParents(collection string) ([]string, error) {
	if collection != "goals" && collection != "workstreams" && collection != "conversations" {
		return nil, ErrPath
	}
	root, err := Doc("users", t.owner)
	if err != nil {
		return nil, err
	}
	refs, err := t.tx.DocumentRefs(t.store.client.Doc(root.path).Collection(collection)).GetAll()
	if err != nil {
		return nil, err
	}
	ids := make([]string, len(refs))
	for i, ref := range refs {
		ids[i] = ref.ID
	}
	return ids, nil
}

// DeletionOwner resolves only a unique marker. ChangeDeletion rechecks the
// owner, job and eligibility transactionally after the worker obtains its lock.
func (s *Store) DeletionOwner(ctx context.Context, job string) (string, error) {
	rows, err := s.client.Collection(MarkerCollection).Where("wipe_job_id", "==", job).Limit(2).Documents(ctx).GetAll()
	if err != nil {
		return "", classify(err)
	}
	if len(rows) != 1 || rows[0].Data()["uid"] != rows[0].Ref.ID {
		return "", nil
	}
	return rows[0].Ref.ID, nil
}
