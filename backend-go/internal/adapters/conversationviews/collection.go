package conversationviews

import (
	"context"
	"errors"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func filterScan(f conversations.Filter, limit, offset int) docstore.GroupScan {
	scan := conversationScan(limit, offset)
	add := func(field, op string, value any) {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: field, Operator: op, Value: value})
	}
	if !f.IncludeDiscarded {
		add("discarded", "==", false)
	}
	if f.Folder != "" {
		add("folder_id", "==", f.Folder)
	}
	if f.Starred != nil {
		add("starred", "==", *f.Starred)
	}
	for _, constraint := range []struct {
		field  string
		values []string
	}{{"source", f.Sources}, {"status", f.Statuses}} {
		switch len(constraint.values) {
		case 0:
		case 1:
			add(constraint.field, "==", constraint.values[0])
		default:
			add(constraint.field, "in", constraint.values)
		}
	}
	if f.Start != nil {
		add("created_at", ">=", *f.Start)
	}
	if f.End != nil {
		add("created_at", "<=", *f.End)
	}
	return scan
}

// List returns one bounded archive window.
func (s *Store) List(ctx context.Context, call apix.Call, f conversations.Filter) (conversations.Page, error) {
	// The draft has a bounded scan window. The Python route remains the serving path.
	if f.Limit < 1 || f.Limit > 1000 || f.Offset < 0 {
		return conversations.Page{}, ErrUnsupported
	}
	return s.readPage(ctx, call, filterScan(f, f.Limit, f.Offset), pageOptions{
		now: f.Now, archive: f.IncludeDiscarded, hideHome: f.HideHome, captures: slices.Equal(f.Statuses, []string{"in_progress"}),
	})
}

// Count counts candidates that pass the owner visibility filters.
func (s *Store) Count(ctx context.Context, call apix.Call, f conversations.Filter) (int, error) {
	scan := filterScan(f, 500, 0)
	// An order on created_at would exclude undated documents from unbounded counts.
	if f.Start == nil && f.End == nil {
		scan.Orders = nil
		scan.DocumentIDDescending = false
	}
	scan.Fields = append(scan.Fields, "deleted", "sync_merged_into", "status", "recording", "home_hidden", "dream_duplicate_of")
	if !f.IncludeDiscarded {
		scan.Fields = append(scan.Fields, "sync_bridge_pending", "sync_relevance_user_kept", "folder_user_set", "has_photos", "photos", "user_title", "starred")
	}
	count := 0
	err := s.walk(ctx, call, scan, 2000, func() { count = 0 }, func(fields map[string]any) {
		if !f.IncludeDiscarded && (dreamDuplicate(fields) || visibilityFields(fields).pending(f.Now)) || boolField(fields, "recording") && !slices.Equal(f.Statuses, []string{"in_progress"}) ||
			f.HideHome && boolField(fields, "home_hidden") {
			return
		}
		count++
	})
	return count, err
}

// NoiseCounts buckets hidden rows by local day and marks an exhausted scan.
func (s *Store) NoiseCounts(ctx context.Context, call apix.Call, q conversations.NoiseQuery) (conversations.NoiseCounts, error) {
	scan := conversationScan(500, 0)
	scan.Fields = append(scan.Fields, "deleted", "sync_merged_into", "status", "content_kind", "sync_relevance_user_kept")
	scan.Filters = []docstore.Filter{
		{Field: "discarded", Operator: "==", Value: true},
		{Field: "created_at", Operator: ">=", Value: q.Start},
		{Field: "created_at", Operator: "<=", Value: q.End},
	}
	buckets := make(map[string]int)
	result := conversations.NoiseCounts{Days: []conversations.DayCount{}}
	err := s.walk(ctx, call, scan, 1000, func() { clear(buckets) }, func(fields map[string]any) {
		kind := fields["content_kind"]
		status := fields["status"]
		stamp, ok := fields["created_at"].(time.Time)
		if ok && (kind == "media" || kind == "noise") && (status == "completed" || status == "processing") &&
			!boolField(fields, "sync_relevance_user_kept") {
			buckets[rules.DayKey(stamp, q.Zone)]++
		}
	})
	if errors.Is(err, ErrUnsupported) {
		result.Truncated, err = true, nil
	}
	for date, count := range buckets {
		result.Days = append(result.Days, conversations.DayCount{Date: date, Count: count})
		result.Total += count
	}
	slices.SortFunc(result.Days, func(a, b conversations.DayCount) int { return strings.Compare(a.Date, b.Date) })
	return result, err
}

func (s *Store) walk(ctx context.Context, call apix.Call, scan docstore.GroupScan, budget int, reset func(), visit func(map[string]any)) error {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return err
	}
	return s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		reset()
		return walkCandidates(tx, owner, parent, scan, budget, visit)
	})
}

func walkCandidates(tx *docstore.Tx, owner string, parent docstore.Ref, scan docstore.GroupScan, remaining int, visit func(map[string]any)) error {
	checkTombstones := true
	for {
		scan.Limit = min(500, remaining+1)
		rows, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return err
		}
		candidates := rows[:min(remaining, len(rows))]
		if scan.AfterPath == "" {
			checkTombstones, err = pageNeedsTombstoneChecks(tx, parent, len(candidates))
			if err != nil {
				return err
			}
		}
		if visitErr := visitCandidates(tx, owner, candidates, checkTombstones, visit); visitErr != nil {
			return visitErr
		}
		if len(rows) > remaining {
			return ErrUnsupported
		}
		remaining -= len(rows)
		if len(rows) < scan.Limit {
			return nil
		}
		last := rows[len(rows)-1]
		scan.AfterPath = last.Path
		if len(scan.Orders) > 0 {
			scan.After = []any{last.Fields["created_at"]}
		}
	}
}

func visitCandidates(tx *docstore.Tx, owner string, rows []docstore.ScanRow, checkTombstones bool, visit func(map[string]any)) error {
	for _, row := range rows {
		merged, isString := row.Fields["sync_merged_into"].(string)
		if row.Fields["deleted"] == true || isString && merged != "" {
			continue
		}
		if checkTombstones {
			tombstoned, err := hasTombstone(tx, owner, path.Base(row.Path))
			if err != nil {
				return err
			}
			if tombstoned {
				continue
			}
		}
		visit(row.Fields)
	}
	return nil
}

func boolField(fields map[string]any, key string) bool {
	return fields[key] == true
}

func hasTombstone(tx *docstore.Tx, owner, id string) (bool, error) {
	marker, err := docstore.Doc("users", owner, "deleted_conversations", id)
	if err != nil {
		return false, err
	}
	return tx.Get(marker, &struct{}{})
}
