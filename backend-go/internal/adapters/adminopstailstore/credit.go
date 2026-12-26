package adminopstailstore

import (
	"context"
	"encoding/hex"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const creditField = "support_transcription_credit"

// Credit reads just the customer's stored grants on the pinned plane.
func (s Store) Credit(ctx context.Context, c apix.Call, uid string) (any, bool, error) {
	if c.Principal().Class != apix.AuthSupportCaller {
		return nil, false, docstore.ErrOwnerMismatch
	}
	var fields map[string]any
	exists, err := s.DB.ReadTenantRoot(ctx, target{uid, c}, []string{creditField}, &fields)
	return fields[creditField], exists, err
}

// Revoke keeps the read, marker check and single grant removal in one attempt.
func (s Store) Revoke(ctx context.Context, c apix.Call, uid, key, before string) error {
	if c.Principal().Class != apix.AuthSupportCaller || before == "" {
		return docstore.ErrOwnerMismatch
	}
	ref, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	_, err = s.DB.FencedLimited(ctx, target{uid, c}, uid, 1, func(tx *docstore.Tx) error {
		var fields map[string]any
		found, readErr := tx.Get(ref, &fields)
		if readErr != nil {
			return readErr
		}
		grants, ok := fields[creditField].(map[string]any)
		if !found || !ok || adminopstail.Digest(grants) != before {
			return adminopstail.ErrCreditChanged
		}
		delete(grants, key)
		return tx.Update(ref, map[string]any{creditField: grants})
	})
	return err
}

// DeletionPending includes any deletion marker, even a completed one.
func (s Store) DeletionPending(ctx context.Context, c apix.Call, uid string) (bool, error) {
	if c.Principal().Class != apix.AuthSupportCaller {
		return false, docstore.ErrOwnerMismatch
	}
	marker, err := s.DB.ReadDeletionMarker(ctx, uid)
	return marker != nil, err
}

// Grant owes a release in the very transaction that stores the new coverage.
func (s Store) Grant(ctx context.Context, c apix.Call, uid, before string, stored map[string]any, now time.Time) error {
	if c.Principal().Class != apix.AuthSupportCaller || before == "" {
		return docstore.ErrOwnerMismatch
	}
	user, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	id, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	key := "cover-release:" + hex.EncodeToString(id[:])
	release, err := docstore.Doc("go_paid_releases", key)
	if err != nil {
		return err
	}
	_, err = s.DB.FencedLimited(ctx, target{uid, c}, uid, 1, func(tx *docstore.Tx) error {
		var fields map[string]any
		found, readErr := tx.Get(user, &fields)
		if readErr != nil {
			return readErr
		}
		if !found || adminopstail.Digest(fields[creditField]) != before {
			return adminopstail.ErrCreditChanged
		}
		if updateErr := tx.Update(user, map[string]any{creditField: stored}); updateErr != nil {
			return updateErr
		}
		return tx.Set(release, map[string]any{"uid": uid, "key": key, "armed_at": now, "due_at": now, "attempts": 0})
	})
	return err
}
