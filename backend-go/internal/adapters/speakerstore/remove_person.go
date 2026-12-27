package speakerstore

import (
	"context"
	"crypto/rand"
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// DeletePerson revokes voice learning before removing the person.
// Both commits advance the generation when the person exists.
func (s *Store) DeletePerson(ctx context.Context, c apix.Call, id string, purge func(apix.Call) error) error {
	uid := c.Tenant()
	ref, err := docstore.Doc("users", uid, "people", id)
	if err != nil {
		return err
	}
	gen, err := docstore.Doc("users", uid, "people_meta", "generation")
	if err != nil {
		return err
	}
	version, err := s.revokePerson(ctx, c, id, ref, gen)
	if err != nil {
		return err
	}
	// Keep the row until the entire directory has been removed.
	if err = purge(c); err != nil {
		return err
	}
	return s.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		if gateErr := s.checkAccount(tx, uid); gateErr != nil {
			return gateErr
		}
		// A later edit may name objects added while the list was in flight.
		if !version.IsZero() {
			if deleteErr := tx.DeleteAtVersion(ref, version); deleteErr != nil {
				return deleteErr
			}
		}
		return tx.IncrementCounters(gen, fields{"generation": int64(1)})
	})
}

func (s *Store) revokePerson(ctx context.Context, c apix.Call, id string, ref, gen docstore.Ref) (time.Time, error) {
	uid := c.Tenant()
	var version time.Time
	var changed bool
	commit, err := s.docs.FencedCommitTime(ctx, c, uid, func(tx *docstore.Tx) error {
		if gateErr := s.checkAccount(tx, uid); gateErr != nil {
			return gateErr
		}
		var person fields
		current, readErr := tx.GetVersion(ref, &person)
		if readErr != nil {
			return readErr
		}
		if revokeErr := s.revokeVoice(tx, uid, id); revokeErr != nil {
			return revokeErr
		}
		// A retry can find an already revoked row. A no-op does not
		// advance its version to the transaction's commit time.
		version, changed = current, false
		if current.IsZero() {
			return nil
		}
		if _, hasPool := person["speaker_auto_enroll_pool"]; !hasPool && person["speaker_auto_enroll_revoked"] == true {
			return tx.IncrementCounters(gen, fields{"generation": int64(1)})
		}
		changed = true
		patch := fields{"speaker_auto_enroll_pool": docstore.DeleteField, "speaker_auto_enroll_revoked": true, "updated_at": s.Clock.Now().UTC()}
		if writeErr := tx.Update(ref, patch); writeErr != nil {
			return writeErr
		}
		return tx.IncrementCounters(gen, fields{"generation": int64(1)})
	})
	if changed {
		return commit, err
	}
	return version, err
}

const (
	// removalLife leaves the gate time for a storage call that is still running when it ends.
	removalLife = 12 * time.Second
	gateCall    = 3 * time.Second
	gateRetry   = 250 * time.Millisecond
	gateTries   = 8
)

// HoldAccount keeps a legal hold from landing until release runs. The returned context ends well
// before the gate expires, and an unfinished removal can be repeated. It waits briefly for
// another removal of the same owner, then reports ErrAccountBusy. An active hold does so at once.
func (s *Store) HoldAccount(ctx context.Context, c apix.Call) (context.Context, func(), error) {
	uid, token := c.Tenant(), rand.Text()
	work, stop := context.WithTimeout(ctx, removalLife)
	release := func() {
		stop()
		// The client may have left.
		late, cancel := context.WithTimeout(context.WithoutCancel(ctx), gateCall)
		defer cancel()
		if err := s.docs.ReleaseEraseGate(late, uid, token); err != nil {
			return // The gate expires on its own.
		}
	}
	for try := 1; ; try++ {
		held, err := s.docs.AcquireEraseGate(work, uid, token, s.Clock.Now())
		switch {
		case err == nil && !held:
			return work, release, nil
		case held || errors.Is(err, docstore.ErrEraseGateBusy) && try == gateTries:
			stop()
			return nil, nil, speakers.ErrAccountBusy
		case !errors.Is(err, docstore.ErrEraseGateBusy):
			// The commit may have landed without an answer.
			release()
			return nil, nil, err
		}
		select {
		case <-work.Done():
			stop()
			return nil, nil, work.Err()
		case <-s.Clock.After(gateRetry):
		}
	}
}

// MayDelete reports ErrAccountBusy while an account-wide deletion or hold has the account.
// Callers ask again before each stored object they remove.
func (s *Store) MayDelete(ctx context.Context, c apix.Call) error {
	uid := c.Tenant()
	return s.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error { return s.checkAccount(tx, uid) })
}

func (s *Store) checkAccount(tx *docstore.Tx, uid string) error {
	gate, err := docstore.Doc("legal_hold_deletion_gates", uid)
	if err != nil {
		return err
	}
	var row fields
	exists, err := tx.Get(gate, &row)
	if err != nil || !exists {
		return err
	}
	if s.CheckGate(row, uid, s.Clock.Now()) != nil {
		return speakers.ErrAccountBusy
	}
	return nil
}

func (s *Store) revokeVoice(tx *docstore.Tx, uid, id string) error {
	ref, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	var user fields
	found, err := tx.Get(ref, &user)
	if err != nil || !found {
		return err
	}
	const authority = "speaker_auto_enroll_authority"
	const people = "speaker_auto_enroll_people"
	tokens := fieldMap(user[authority])
	if tokens == nil {
		if truthy(user[authority]) {
			return speakers.ErrInvalidState
		}
		tokens = fields{}
	}
	delete(tokens, id)
	if len(tokens) > 400 {
		return speakers.ErrInvalidState
	}
	ids, ok := user[people].([]any)
	if !ok && truthy(user[people]) {
		return speakers.ErrInvalidState
	}
	patch := fields{authority: tokens, people: slices.DeleteFunc(append([]any{}, ids...), func(v any) bool { return v == id })}
	if err = s.revokeRecurring(tx, uid, id, user, patch); err != nil {
		return err
	}
	return tx.Update(ref, patch)
}

// DeleteDirectory enumerates and deletes the person's samples even on retry.
func (p *Profile) DeleteDirectory(ctx context.Context, c apix.Call, id string, allowed func(context.Context, apix.Call) error) error {
	if p.objects == nil || !docstore.StorableID(id) {
		return speakers.ErrInvalidState
	}
	if err := c.Err(); err != nil {
		return err
	}
	prefix := c.Tenant() + "/people_profiles/" + id + "/"
	paths, err := p.objects.List(ctx, prefix)
	if err != nil {
		return err
	}
	// Listed GCS keys are opaque. Do not clean or reinterpret their suffixes.
	return p.deleteMatching(ctx, c, paths, allowed, func(name string) bool { return strings.HasPrefix(name, prefix) })
}
