package conversationviews

import (
	"context"
	"fmt"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// The count ports backend/database/conversations.py get_conversations_count and
// conversation_visibility_counts.count_hidden; the noise counts port
// backend/database/hidden_noise_counts.py. Go also excludes either quarantine marker
// independently, even without home_hidden, in the same fenced snapshot.

const (
	conversationsCollection = "conversations"
	// layerScanBudget is count_layer's limit(10001): past 10,000 rows Python answers 503.
	layerScanBudget = 10000
	// noiseRowCap is HIDDEN_NOISE_ROW_CAP.
	noiseRowCap = 1000
)

// layerFields is count_layer's projection for a filtered count.
func layerFields() []string {
	return []string{"discarded", "status", "source", "structured.category", "folder_id", "starred", "created_at"}
}

// hiddenFields is HIDDEN_LAYER_FIELDS.
func hiddenFields() []string { return append(layerFields(), "recording", "home_hidden") }

// pendingFields is PENDING_LAYER_FIELDS.
func pendingFields() []string {
	return append(hiddenFields(), "sync_bridge_pending", "sync_relevance_user_kept", "has_photos", "photos", "user_title", "folder_user_set")
}

// noiseFields is HIDDEN_NOISE_FIELDS.
func noiseFields() []string {
	return []string{"pre_pairing_quarantined", "home_hidden_reason", "created_at", "discarded", "content_kind", "sync_relevance_user_kept", "deleted", "sync_merged_into", "status"}
}

// errPythonRaises is a count Python answers with its unhandled 500: a date bound compared
// with a stored value it cannot be compared with.
var errPythonRaises = fmt.Errorf("conversationviews: a count comparison: %w", conversations.ErrPythonRaises)

func equal(field string, value any) docstore.Filter {
	return docstore.Filter{Field: field, Operator: "==", Value: value}
}

// Count is the list filters' count() less the hidden rows that match them.
func (s *Store) Count(ctx context.Context, call apix.Call, f conversations.Filter) (int, error) {
	var count int
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var orders []docstore.ScanOrder
		if f.Start != nil || f.End != nil {
			orders = []docstore.ScanOrder{{Field: "created_at", Descending: true}}
		}
		base, err := tx.CountChildrenOrdered(conversationsCollection, orders, filterScan(f, 1, 0).Filters...)
		if err != nil {
			return err
		}
		hidden, err := hiddenCount{tx: tx, f: f, recordings: slices.Equal(f.Statuses, []string{"in_progress"}),
			now: float64(f.Now.UnixMicro()) / 1e6}.count()
		count = int(base) - hidden
		return err
	})
	return count, err
}

type hiddenCount struct {
	tx docstore.TenantReadTx
	f  conversations.Filter
	// recordings is include_recordings.
	recordings bool
	// now is bridge_pending.current_time().
	now float64
}

func (c hiddenCount) count() (int, error) {
	matching, err := c.layers()
	if err != nil {
		return 0, err
	}
	streams, err := c.streams()
	if err != nil {
		return 0, err
	}
	seen := make(map[string]bool)
	for _, stream := range streams {
		err = c.tx.StreamChildren(stream.query, func(row docstore.ScanRow) (bool, error) {
			id, data := path.Base(row.Path), row.Fields
			if seen[id] || stream.pendingOnly && !bridgeHidden(data, c.now) {
				return false, nil
			}
			seen[id] = true
			if !c.recordings && truthy(data["recording"]) || c.f.HideHome && truthy(data["home_hidden"]) {
				return false, nil
			}
			ok, matchErr := c.matches(data)
			if ok {
				matching++
			}
			return false, matchErr
		})
		if err != nil {
			return 0, err
		}
	}
	return matching, nil
}

// layers sums the recording and Home-hidden layers, as count_hidden does first.
func (c hiddenCount) layers() (int, error) {
	type term struct {
		sign   int
		fields []string
	}
	var terms []term
	if !c.recordings {
		terms = append(terms, term{1, []string{"recording"}})
	}
	if c.f.HideHome {
		terms = append(terms, term{1, []string{"home_hidden"}})
		if !c.recordings {
			terms = append(terms, term{-1, []string{"recording", "home_hidden"}})
		}
	}
	matching := 0
	for _, t := range terms {
		n, err := c.layer(t.fields...)
		if err != nil {
			return 0, err
		}
		matching += t.sign * n
	}
	return matching, nil
}

type hiddenStream struct {
	query docstore.Stream
	// pendingOnly rows count only while bridge_pending.hidden holds them.
	pendingOnly bool
}

// streams are count_hidden's deleted, duplicate and hold queries. The hold stream is sent
// only when a one-row probe finds an unexpired hold.
func (c hiddenCount) streams() ([]hiddenStream, error) {
	deleted := []docstore.Filter{equal("deleted", true)}
	if !c.f.IncludeDiscarded {
		deleted = append(deleted, equal("discarded", false))
	}
	streams := []hiddenStream{{query: docstore.Stream{Collection: conversationsCollection, Fields: hiddenFields(), Filters: deleted}}}
	// Both marker streams share the deleted/duplicate ID set. Rows already
	// subtracted by the recording or Home layers are skipped in count.
	for _, marker := range []docstore.Filter{equal("pre_pairing_quarantined", true), equal("home_hidden_reason", "pre_account_untrusted_capture")} {
		streams = append(streams, hiddenStream{query: docstore.Stream{Collection: conversationsCollection, Fields: hiddenFields(), Filters: []docstore.Filter{marker}}})
	}
	if c.f.IncludeDiscarded {
		return streams, nil
	}
	streams = append(streams, hiddenStream{query: docstore.Stream{Collection: conversationsCollection, Fields: hiddenFields(),
		Filters: []docstore.Filter{{Field: "dream_duplicate_of", Operator: ">", Value: ""}}}})
	// Python's probe reads the whole document; this one reads its name, for the same one
	// billed read.
	pending := []docstore.Filter{{Field: "sync_bridge_pending.expires_at", Operator: ">", Value: c.now}}
	held := false
	err := c.tx.StreamChildren(docstore.Stream{Collection: conversationsCollection, Fields: []string{"__name__"},
		Filters: pending, Limit: 1}, func(docstore.ScanRow) (bool, error) {
		held = true
		return true, nil
	})
	if held {
		streams = append(streams, hiddenStream{query: docstore.Stream{Collection: conversationsCollection,
			Fields: pendingFields(), Filters: pending}, pendingOnly: true})
	}
	return streams, err
}

// layer is count_layer: an aggregation when unfiltered, otherwise a stream of at most
// 10,001 rows checked against the list predicates.
func (c hiddenCount) layer(fields ...string) (int, error) {
	filters := make([]docstore.Filter, 0, len(fields)+1)
	for _, field := range fields {
		filters = append(filters, equal(field, true))
	}
	if !c.f.IncludeDiscarded {
		filters = append(filters, equal("discarded", false))
	}
	f := c.f
	if len(f.Statuses) == 0 && len(f.Sources) == 0 && f.Start == nil && f.End == nil && !f.FolderSet && f.Starred == nil {
		n, err := c.tx.CountChildren(conversationsCollection, filters...)
		return int(n), err
	}
	var rows []map[string]any
	err := c.tx.StreamChildren(docstore.Stream{Collection: conversationsCollection, Fields: layerFields(), Filters: filters,
		Limit: layerScanBudget + 1}, func(row docstore.ScanRow) (bool, error) {
		rows = append(rows, row.Fields)
		return false, nil
	})
	if err != nil {
		return 0, err
	}
	if len(rows) > layerScanBudget {
		return 0, conversations.ErrScanBudget
	}
	n := 0
	for _, data := range rows {
		// Python's `is starred`: only a stored boolean of that value.
		if f.Starred != nil && data["starred"] != *f.Starred {
			continue
		}
		ok, err := c.matches(data)
		if err != nil {
			return 0, err
		}
		if ok {
			n++
		}
	}
	return n, nil
}

// matches is matches_list_predicates, in its order.
func (c hiddenCount) matches(data map[string]any) (bool, error) {
	f := c.f
	listed := func(value any, values []string) bool {
		s, ok := value.(string)
		return ok && slices.Contains(values, s)
	}
	switch {
	case !f.IncludeDiscarded && data["discarded"] != false,
		len(f.Statuses) > 0 && !listed(data["status"], f.Statuses),
		len(f.Sources) > 0 && !listed(data["source"], f.Sources),
		f.FolderSet && data["folder_id"] != f.Folder,
		f.Starred != nil && truthy(data["starred"]) != *f.Starred:
		return false, nil
	}
	for _, bound := range []struct {
		at         *time.Time
		naive, end bool
	}{{f.Start, f.StartNaive, false}, {f.End, f.EndNaive, true}} {
		if bound.at == nil {
			continue
		}
		if data["created_at"] == nil {
			return false, nil
		}
		// A naive bound or a stored non-timestamp cannot be compared in Python.
		stamp, ok := data["created_at"].(time.Time)
		if !ok || bound.naive {
			return false, errPythonRaises
		}
		if !bound.end && stamp.Before(*bound.at) || bound.end && stamp.After(*bound.at) {
			return false, nil
		}
	}
	return true, nil
}

// bridgeHidden is bridge_pending.hidden: an unexpired hold on a row no user action protects.
func bridgeHidden(data map[string]any, now float64) bool {
	state, ok := data["sync_bridge_pending"].(map[string]any)
	if !ok || userCurated(data) {
		return false
	}
	switch deadline := state["expires_at"].(type) {
	case int64:
		return float64(deadline) > now
	case float64:
		return deadline > now
	}
	return false
}

// userCurated is fragment_visibility.is_user_curated, with Python's truthiness.
func userCurated(data map[string]any) bool {
	for _, field := range []string{"sync_relevance_user_kept", "has_photos", "photos", "user_title", "starred", "folder_user_set"} {
		if truthy(data[field]) {
			return true
		}
	}
	return false
}

// NoiseCounts buckets hidden noise and media by local day from at most 1,000 discarded rows.
func (s *Store) NoiseCounts(ctx context.Context, call apix.Call, q conversations.NoiseQuery) (conversations.NoiseCounts, error) {
	var result conversations.NoiseCounts
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		result = conversations.NoiseCounts{Days: []conversations.DayCount{}}
		buckets := make(map[string]int)
		scanned := 0
		err := tx.StreamChildren(docstore.Stream{
			Collection: conversationsCollection, Fields: noiseFields(),
			Filters: []docstore.Filter{
				equal("discarded", true),
				{Field: "created_at", Operator: ">=", Value: q.Start},
				{Field: "created_at", Operator: "<=", Value: q.End},
			},
			Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}},
			Limit:  noiseRowCap + 1,
		}, func(row docstore.ScanRow) (bool, error) {
			scanned++
			if scanned > noiseRowCap {
				return true, nil
			}
			data := row.Fields
			if playback.Quarantined(data) || data["discarded"] != true || data["content_kind"] != "media" && data["content_kind"] != "noise" ||
				truthy(data["sync_relevance_user_kept"]) || truthy(data["deleted"]) || truthy(data["sync_merged_into"]) ||
				data["status"] != "completed" && data["status"] != "processing" {
				return false, nil
			}
			stamp, ok := data["created_at"].(time.Time)
			if !ok {
				return false, errPythonRaises
			}
			buckets[rules.DayKey(stamp, q.Zone)]++
			return false, nil
		})
		if err != nil {
			return err
		}
		for date, count := range buckets {
			result.Days = append(result.Days, conversations.DayCount{Date: date, Count: count})
			result.Total += count
		}
		slices.SortFunc(result.Days, func(a, b conversations.DayCount) int { return strings.Compare(a.Date, b.Date) })
		result.Truncated = scanned > noiseRowCap
		return nil
	})
	return result, err
}
