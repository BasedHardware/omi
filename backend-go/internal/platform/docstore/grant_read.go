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
// ShareTasksRequest, grants contain 1–20 tasks. A listed task whose source
// conversation is deleted is returned as missing. The adapter must still filter
// deleted and locked tasks and project public preview fields.
func (s *Store) ReadGrantedActionItems(ctx context.Context, token string, verify VerifyActionItemShare, listed func(row map[string]any) bool) ([]Snapshot, error) {
	if verify == nil || listed == nil || !grantID(token) {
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
	var rows []Snapshot
	err = s.ReadTenant(ctx, shareLive{err: ctx.Err, owner: grant.Owner}, func(tx TenantReadTx) error {
		var readErr error
		if rows, readErr = tx.GetMany("action_items", grant.TaskIDs); readErr != nil {
			return readErr
		}
		return dropDeletedSources(tx, rows, listed)
	})
	if err != nil {
		return nil, err
	}
	return rows, nil
}

// dropDeletedSources follows visible_action_items (backend/utils/action_item_visibility.py).
// The grant's size bounds the marker reads. A marker left by a merge hides the task too.
// As in Python, a task that is not listed is shown to nobody, so its source is not checked.
func dropDeletedSources(tx TenantReadTx, rows []Snapshot, listed func(map[string]any) bool) error {
	var ids []string
	var linked []int
	for i, row := range rows {
		source := row.Fields["conversation_id"]
		if source == nil || source == "" || !listed(row.Fields) {
			continue
		}
		id, ok := source.(string)
		if !ok {
			return ErrPath // It cannot be checked, so it cannot be shown.
		}
		ids, linked = append(ids, id), append(linked, i)
	}
	markers, err := tx.GetMany("deleted_conversations", ids)
	if err != nil {
		return err
	}
	for i, marker := range markers {
		if marker.Exists {
			rows[linked[i]] = Snapshot{}
		}
	}
	return nil
}

func grantID(id string) bool {
	return validSegment(id) && strings.TrimSpace(id) != ""
}
