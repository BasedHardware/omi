package chatreadstore

import (
	"context"
	"errors"
)

// Reader groups the two read capabilities. Bind the Firestore method with
// Bind(store.ReadTenant), and supply redisx.Client.Get and ErrOwnerDeleting.
type Reader[C context.Context, L Live] struct {
	Read     func(C, L, func(Snapshot) error) error
	Get      func(C, string) (string, bool, error)
	Deleting error
}

// History resolves one private history page in a single deletion-fenced snapshot.
func (r Reader[C, L]) History(ctx C, live L, app, session string, limit, offset int) ([]Row, bool, error) {
	var rows []Row
	var found bool
	err := r.Read(ctx, live, func(s Snapshot) error {
		var err error
		rows, found, err = s.History(app, session, limit, offset)
		return err
	})
	return rows, found, err
}

// Shared retains request liveness while replacing the anonymous tenant with
// the Redis grant's owner. Neither the caller nor a query can choose the UID.
func (r Reader[C, L]) Shared(ctx C, token string, scope func(string) L) (string, string, []Row, bool, error) {
	value, ok, lookupErr := r.Get(ctx, "chat_share:"+token)
	available := lookupErr == nil && ok
	if !available {
		// Python get_chat_share treats Redis failures as expired links.
		return "", "", nil, false, nil
	}
	share, ok := ParseShare(value)
	if !ok {
		return "", "", nil, false, nil
	}
	owner := scope(share.UID)
	if owner.Tenant() != share.UID {
		return "", "", nil, false, nil
	}
	var rows []Row
	err := r.Read(ctx, owner, func(s Snapshot) error {
		var err error
		rows, err = s.Shared(share.IDs)
		return err
	})
	if err != nil {
		if errors.Is(err, r.Deleting) {
			return "", "", nil, false, nil
		}
		return "", "", nil, false, err
	}
	return share.UID, share.Name, rows, true, nil
}
