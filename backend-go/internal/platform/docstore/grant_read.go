package docstore

import (
	"context"
	"strings"
)

// ActionItemGrant is the scope stored by the share issuer. The only permitted
// collection is users/{Owner}/action_items. No path comes from the requester.
type ActionItemGrant struct {
	Owner   string
	TaskIDs []string
}

// VerifyActionItemShare must resolve the supplied token against the trusted
// share store and reject absent, expired or revoked shares.
type VerifyActionItemShare func(ctx context.Context, token string) (ActionItemGrant, error)

type shareLive struct {
	err   func() error
	owner string
}

func (l shareLive) Err() error     { return l.err() }
func (l shareLive) Tenant() string { return l.owner }

// ReadGrantedActionItems resolves the bearer grant before reading the owner's
// deletion marker and the granted tasks in one Firestore snapshot. As in
// ShareTasksRequest, grants contain 1–20 tasks. The adapter must still filter
// deleted and locked tasks and project public preview fields.
func (s *Store) ReadGrantedActionItems(ctx context.Context, token string, verify VerifyActionItemShare) ([]Snapshot, error) {
	if verify == nil || !grantID(token) {
		return nil, ErrPath
	}
	grant, err := verify(ctx, token)
	if err != nil {
		return nil, err
	}
	if !grantID(grant.Owner) || len(grant.TaskIDs) == 0 || len(grant.TaskIDs) > 20 {
		return nil, ErrPath
	}
	for _, id := range grant.TaskIDs {
		if !grantID(id) {
			return nil, ErrPath
		}
	}
	var result []Snapshot
	err = s.ReadTenant(ctx, shareLive{err: ctx.Err, owner: grant.Owner}, func(tx TenantReadTx) error {
		rows, readErr := tx.GetMany("action_items", grant.TaskIDs)
		result = rows
		return readErr
	})
	if err != nil {
		return nil, err
	}
	return result, nil
}

func grantID(id string) bool {
	return validSegment(id) && strings.TrimSpace(id) != ""
}
