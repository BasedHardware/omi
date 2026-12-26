package supportadminstore

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	fairState  = "fair_use_state"
	fairEvents = "fair_use_events"
)

// Flagged queries each configured group with a bounded read and keeps the
// newest global page. A document outside a user's own tree cannot qualify.
func (s *Store) Flagged(ctx context.Context, call apix.Call, stage string, limit int) ([]map[string]any, error) {
	filter := docstore.Filter{Field: "stage", Operator: "==", Value: stage}
	if stage == "" {
		filter.Operator, filter.Value = "in", []string{"warning", "throttle", "restrict"}
	}
	scan := docstore.GroupScan{Collection: fairState, Filters: []docstore.Filter{filter},
		Orders: []docstore.ScanOrder{{Field: "updated_at", Descending: true}}, Fields: supportadmin.FairStateProjection(), DocumentIDDescending: true, Limit: limit}
	var all []docstore.ScanRow
	for _, docs := range s.groups {
		if err := call.Err(); err != nil {
			return nil, err
		}
		rows, err := docs.ScanGroup(ctx, scan)
		if err != nil {
			return nil, err
		}
		current, err := s.currentRows(ctx, call, docs, rows)
		if err != nil {
			return nil, err
		}
		all = append(all, current...)
	}
	slices.SortStableFunc(all, compareFlagged)
	out := make([]map[string]any, min(limit, len(all)))
	for i := range out {
		out[i] = all[i].Fields
	}
	return out, nil
}

// A newer timestamp on a retired plane cannot establish authority.
func (s *Store) currentRows(ctx context.Context, call apix.Call, docs *docstore.Store, rows []docstore.ScanRow) ([]docstore.ScanRow, error) {
	all := rows[:0]
	for _, row := range rows {
		owner, id, ok := ownerPath(row.Path, fairState)
		if !ok || id != "current" {
			continue
		}
		if len(s.groups) > 1 {
			plane, err := s.targetPlane(ctx, call, owner)
			if err != nil {
				return nil, err
			}
			if plane.Docs != docs {
				continue
			}
		}
		row.Fields["uid"], row.Fields["id"] = owner.String(), id
		all = append(all, row)
	}
	return all, nil
}

func compareFlagged(a, b docstore.ScanRow) int {
	first, firstOK := a.Fields["updated_at"].(time.Time)
	second, secondOK := b.Fields["updated_at"].(time.Time)
	if firstOK && secondOK {
		if order := second.Compare(first); order != 0 {
			return order
		}
	}
	return strings.Compare(b.Path, a.Path)
}

// State reads only projected fields from the target plane.
func (s *Store) State(ctx context.Context, call apix.Call, uid supportadmin.TargetUID) (supportadmin.FairState, error) {
	plane, err := s.targetPlane(ctx, call, uid)
	if err != nil {
		return supportadmin.FairState{}, err
	}
	state, err := plane.Owners.ReadChild(ctx, call, uid, fairState, "current", supportadmin.FairStateProjection())
	if state.Version.IsZero() && err == nil {
		state.Fields = map[string]any{}
	}
	return state, err
}

// Events reads at most 50 recent projected events on the target plane.
func (s *Store) Events(ctx context.Context, call apix.Call, uid supportadmin.TargetUID) ([]map[string]any, error) {
	plane, err := s.targetPlane(ctx, call, uid)
	if err != nil {
		return nil, err
	}
	rows, err := plane.Owners.ScanChildren(ctx, call, uid, docstore.GroupScan{
		Collection: fairEvents, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}},
		Fields: supportadmin.FairEventProjection(), DocumentIDDescending: true, Limit: 50,
	})
	if err != nil {
		return nil, err
	}
	out := make([]map[string]any, 0, len(rows))
	for _, row := range rows {
		if owner, id, ok := ownerPath(row.Path, fairEvents); ok && owner == uid {
			row.Fields["id"] = id
			out = append(out, row.Fields)
		}
	}
	return out, nil
}

// FindCase returns the owner and event id from the indexed document path.
// The query projects only the case_ref already supplied by the caller.
func (s *Store) FindCase(ctx context.Context, call apix.Call, ref string) (supportadmin.CaseLocator, error) {
	scan := docstore.GroupScan{Collection: fairEvents, Filters: []docstore.Filter{{Field: "case_ref", Operator: "==", Value: ref}},
		Fields: []string{"case_ref"}, Limit: 1}
	// Only a directory spanning multiple planes needs to disambiguate matches.
	if len(s.groups) > 1 {
		scan.Limit = 2
	}
	var found supportadmin.CaseLocator
	for _, docs := range s.groups {
		if err := call.Err(); err != nil {
			return supportadmin.CaseLocator{}, err
		}
		rows, err := docs.ScanGroup(ctx, scan)
		if err != nil {
			return supportadmin.CaseLocator{}, err
		}
		for _, row := range rows {
			owner, id, ok := ownerPath(row.Path, fairEvents)
			candidate := supportadmin.CaseLocator{Owner: owner.String(), EventID: id}
			if !ok || (found.Owner != "" && found != candidate) {
				return supportadmin.CaseLocator{}, supportadmin.ErrNotFound
			}
			found = candidate
		}
	}
	if found.Owner == "" {
		return supportadmin.CaseLocator{}, supportadmin.ErrNotFound
	}
	return found, nil
}

// CaseEvent rechecks the case reference on the owner's authoritative plane.
func (s *Store) CaseEvent(ctx context.Context, call apix.Call, uid supportadmin.TargetUID, eventID, ref string, content bool) (map[string]any, error) {
	plane, err := s.targetPlane(ctx, call, uid)
	if err != nil {
		return nil, err
	}
	mask := []string{"case_ref", "created_at", "resolved_at"}
	if content {
		mask = supportadmin.FairEventProjection()
	}
	row, err := plane.Owners.ReadChild(ctx, call, uid, fairEvents, eventID, mask)
	if err != nil {
		return nil, err
	}
	if row.Fields["case_ref"] != ref {
		return nil, supportadmin.ErrNotFound
	}
	return row.Fields, nil
}

func ownerPath(path, collection string) (supportadmin.TargetUID, string, bool) {
	parts := strings.Split(path, "/")
	if len(parts) != 4 || parts[0] != "users" || parts[2] != collection || parts[3] == "" {
		return supportadmin.TargetUID{}, "", false
	}
	uid, ok := supportadmin.ParseTarget(parts[1])
	return uid, parts[3], ok
}
