package docstore

import (
	"context"
	"slices"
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
// ShareTasksRequest, grants contain 1–20 tasks. A listed task with no
// readable source conversation is returned as missing. The adapter must still filter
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

// dropDeletedSources follows visible_action_items (backend/utils/action_item_visibility.py):
// a task is shown while its own conversation is not deleted and at least one of its
// sources is still there. As in Python, a task that is not listed is shown to nobody, so
// its sources are not checked. The deletion markers are read in one call.
func dropDeletedSources(tx TenantReadTx, rows []Snapshot, listed func(map[string]any) bool) error {
	var ids []string
	linked := map[int][]string{}
	for i, row := range rows {
		if !listed(row.Fields) {
			continue
		}
		own := row.Fields["conversation_id"]
		if _, ok := own.(string); own != nil && !ok {
			return ErrPath // It cannot be checked, so it cannot be shown.
		}
		sources, named := taskSources(row.Fields)
		if !named {
			rows[i] = Snapshot{}
			continue
		}
		if len(sources) != 0 {
			ids, linked[i] = append(ids, sources...), sources
		}
	}
	markers, err := tx.GetMany("deleted_conversations", ids)
	if err != nil {
		return err
	}
	marked := make(map[string]Snapshot, len(ids))
	for i, marker := range markers {
		if marker.Exists {
			marked[ids[i]] = marker
		}
	}
	for i, sources := range linked {
		own, owned := rows[i].Fields["conversation_id"].(string)
		_, gone := marked[own]
		if owned && gone || !slices.ContainsFunc(sources, func(id string) bool {
			marker, deleted := marked[id]
			return !deleted || keptByMerge(marker.Fields)
		}) {
			rows[i] = Snapshot{}
		}
	}
	return nil
}

// taskSources mirrors task_sources. It reports false when a source other than
// conversation_id cannot name a conversation, which hides the task as in Python.
func taskSources(row map[string]any) (ids []string, named bool) {
	if own, ok := row["conversation_id"].(string); ok && own != "" {
		ids = append(ids, own)
	}
	others := []any{}
	if other := row["source_conversation_id"]; other != nil {
		others = append(others, other)
	}
	for _, field := range []string{"provenance", "evidence_refs"} {
		refs, ok := row[field].([]any)
		if !ok {
			continue
		}
		for _, ref := range refs {
			if fields, ok := ref.(map[string]any); ok && fields["kind"] == "conversation" {
				if id, ok := fields["id"].(string); ok {
					others = append(others, id)
				}
			}
		}
	}
	for _, other := range others {
		id, ok := other.(string)
		if !ok || !validSegment(id) {
			return nil, false
		}
		ids = append(ids, id)
	}
	return ids, true
}

// keptByMerge mirrors _kept_by_merge (backend/database/conversation_markers.py).
func keptByMerge(marker map[string]any) bool {
	for _, field := range []string{"kept_by_merge", "sync_merged_into"} {
		if v := marker[field]; v != nil && v != false && v != "" {
			return true
		}
	}
	return false
}

func grantID(id string) bool {
	return validSegment(id) && strings.TrimSpace(id) != ""
}
