package batchconv

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"math"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// CLEANUP-NOTE: use Tx.ScanChildren directly once Platform provides this
// transaction query. Neither ScanGroup nor ScanCollection can scope the query
// to the owner's conversations or enroll its result in a write transaction.
type childScanner interface {
	ScanChildren(parent docstore.Ref, scan docstore.GroupScan) ([]docstore.ScanRow, error)
}

type selector struct {
	Start         time.Time `json:"start"`
	End           time.Time `json:"end"`
	RecordedStart time.Time `json:"recorded_start"`
	RecordedEnd   time.Time `json:"recorded_end"`
	Closest       bool      `json:"closest"`
	Live          bool      `json:"live"`
	Device        string    `json:"device"`
	Source        string    `json:"source"`
	ClockRun      string    `json:"clock_run"`
	ID            string    `json:"id"`
	Locked        bool      `json:"locked"`
	Untrusted     bool      `json:"untrusted"`
}

type candidateWitness struct {
	Selector selector `json:"selector"`
	Digest   [32]byte `json:"digest"`
}

// FindCandidates discovers metadata only. A split caller must carry the
// returned witness into ApplyWriteGroup for transactional validation.
func (s Store) FindCandidates(ctx context.Context, g queue.Guarded, query batch.CandidateQuery) (batch.ConversationReadSet, error) {
	filter, err := selection(query)
	if err != nil || (!filter.Closest && !filter.Live) {
		return batch.ConversationReadSet{}, err
	}
	var result batch.ConversationReadSet
	err = s.fenced(ctx, g, query.Authority.Owner.ID, func(r *Reader) error {
		var readErr error
		result, readErr = r.discover(filter)
		return readErr
	})
	return result, err
}

func selection(query batch.CandidateQuery) (selector, error) {
	part := query.Part
	if part.TargetConversationID != "" || query.Unit.TargetConversationID != "" {
		return selector{}, nil
	}
	span := selector{Closest: !query.Unit.UntrustedCapture, Untrusted: query.Unit.UntrustedCapture, Source: "omi"}
	live, coverage := true, false
	readContext(part.Context, "client_device_id", &span.Device)
	readContext(part.Context, "source", &span.Source)
	readContext(part.Context, "sync_clock_run", &span.ClockRun)
	readContext(part.Context, "is_locked", &span.Locked)
	readContext(part.Context, "id", &span.ID)
	readContext(query.Policy.Fields, "live_overlap", &live)
	readContext(query.Policy.Fields, "capture_coverage", &coverage)
	span.Live = (live && span.Device != "") || coverage
	if math.IsNaN(part.CaptureAt) || math.IsNaN(part.AudioEnd) ||
		math.Abs(part.CaptureAt) >= 1e11 || math.Abs(part.AudioEnd) >= 1e11 {
		return selector{}, ErrPlan
	}
	span.Start, span.End = partTime(part.CaptureAt), partTime(part.AudioEnd)
	readContext(part.Context, "started_at", &span.Start)
	readContext(part.Context, "finished_at", &span.End)
	span.RecordedStart, span.RecordedEnd = span.Start, span.End
	readContext(part.Context, "recorded_start", &span.RecordedStart)
	readContext(part.Context, "recorded_end", &span.RecordedEnd)
	if span.End.Before(span.Start) {
		return selector{}, ErrPlan
	}
	return span, nil
}

func readContext[T any](fields map[string]json.RawMessage, key string, dest *T) {
	if raw, ok := fields[key]; ok {
		var v T
		if json.Unmarshal(raw, &v) == nil {
			*dest = v
		}
	}
}

func partTime(seconds float64) time.Time {
	whole, fraction := math.Modf(seconds)
	return time.Unix(int64(whole), int64(math.Round(fraction*1e6))*1e3).UTC()
}

func (r *Reader) discover(filter selector) (batch.ConversationReadSet, error) {
	var set batch.ConversationReadSet
	if !filter.Closest && !filter.Live {
		return set, nil
	}
	if filter.Closest {
		if err := r.closest(filter, &set); err != nil {
			return set, err
		}
	}
	if filter.Live {
		if err := r.live(filter, &set); err != nil {
			return set, err
		}
	}
	sum, err := discoveryDigest(set)
	if err != nil {
		return set, err
	}
	raw, err := json.Marshal(candidateWitness{Selector: filter, Digest: sum})
	if err != nil {
		return set, ErrPlan
	}
	set.CandidateRevision = base64.RawURLEncoding.EncodeToString(raw)
	return set, nil
}

func (r *Reader) validateDiscovery(token string) error {
	raw, err := base64.RawURLEncoding.DecodeString(token)
	var witness candidateWitness
	if err != nil || json.Unmarshal(raw, &witness) != nil {
		return ErrPlan
	}
	actual, err := r.discover(witness.Selector)
	if err != nil {
		return err
	}
	sum, err := discoveryDigest(actual)
	if err != nil {
		return err
	}
	if sum != witness.Digest {
		return batch.ErrProjectionConflict
	}
	return nil
}

func discoveryDigest(set batch.ConversationReadSet) ([32]byte, error) {
	raw, err := json.Marshal(map[string]any{"rows": set.Documents, "candidates": set.CandidateIDs})
	if err != nil {
		return [32]byte{}, ErrPlan
	}
	return sha256.Sum256(raw), nil
}

func (r *Reader) closest(filter selector, set *batch.ConversationReadSet) error {
	// Python truncates both capture boundaries before adding the two minute window.
	start, end := time.Unix(filter.Start.Unix(), 0), time.Unix(filter.End.Unix(), 0)
	rows, err := r.scan(start.Add(-2*time.Minute), end.Add(2*time.Minute), 0, "database.conversations.get_closest_conversation_to_timestamps",
		[]string{"id", "started_at", "finished_at", "created_at", "deleted", "v3_derived"})
	if err != nil {
		return err
	}
	best := -1
	distance := time.Duration(math.MaxInt64)
	for i, row := range rows {
		if truthy(row.Fields["deleted"]) || truthy(row.Fields["v3_derived"]) {
			continue
		}
		a, b := value[time.Time](row.Fields, "started_at"), value[time.Time](row.Fields, "finished_at")
		near := min(a.Sub(start).Abs(), b.Sub(end).Abs())
		if near < distance {
			best, distance = i, near
		}
	}
	if best >= 0 {
		return candidate(set, "closest_candidate", rows[best])
	}
	return nil
}

func (r *Reader) live(filter selector, set *batch.ConversationReadSet) error {
	const limit = 128
	rows, err := r.scan(filter.Start, filter.End, limit, "database.sync_live_overlap.find_sync_live_overlap_candidates",
		[]string{"id", "v3_derived", "started_at", "finished_at", "recorded_start", "recorded_end", "clock", "source",
			"client_device_id", "capture_evidence", "external_data", "recording_session_id", "sync_clock_run",
			"is_locked", "deleted", "sync_merged_into", "status", "capture_time_trust"})
	if err != nil {
		return err
	}
	for _, row := range rows {
		if !discoverable(filter, row.Fields) {
			continue
		}
		if candidateErr := candidate(set, "live_candidate", row); candidateErr != nil {
			return candidateErr
		}
	}
	fields, err := wireFields(map[string]any{"live_page_full": len(rows) == limit, "lookup_complete": len(rows) < limit && filter.Device != ""})
	set.Documents = append(set.Documents, batch.ConversationDocument{
		Row: batch.ConversationRow{Collection: "candidate_lookup", ID: "live"}, Fields: fields,
	})
	return err
}

// Mirrors backend/utils/sync/live_overlap.py:143–170. The wall-clock test
// only admits a hint. Assignment still rechecks the full recorded snapshot.
func discoverable(filter selector, fields map[string]any) bool {
	status := value[string](fields, "status")
	if truthy(fields["deleted"]) || truthy(fields["v3_derived"]) || truthy(fields["sync_merged_into"]) ||
		!slices.Contains([]string{"completed", "in_progress", "processing"}, status) {
		return false
	}
	if filter.Untrusted || value[string](fields, "capture_time_trust") == "untrusted" {
		if id := value[string](fields, "id"); id == "" || id != filter.ID {
			return false
		}
	}
	if value[string](fields, "source") != filter.Source || value[string](fields, "client_device_id") != filter.Device ||
		value[string](fields, "sync_clock_run") != filter.ClockRun || truthy(fields["is_locked"]) != filter.Locked {
		return false
	}
	return overlaps(value[time.Time](fields, "started_at"), value[time.Time](fields, "finished_at"), filter.Start, filter.End) ||
		(filter.Device != "" && overlaps(value[time.Time](fields, "recorded_start"), value[time.Time](fields, "recorded_end"),
			filter.RecordedStart, filter.RecordedEnd))
}

func overlaps(a, b, start, end time.Time) bool {
	return a.Before(b) && start.Before(end) && a.Before(end) && start.Before(b)
}

func (r *Reader) scan(start, end time.Time, limit int, caller string, fields []string) ([]docstore.ScanRow, error) {
	scanner, ok := any(r.tx).(childScanner)
	if !ok {
		return nil, ErrDiscovery
	}
	parent, err := docstore.Doc("users", r.owner)
	if err != nil {
		return nil, err
	}
	// limit 0 means every overlapping row, as Python's unbounded query does;
	// page through ScanChildren's bounded pages up to scanMaxRows.
	page := limit
	if page <= 0 || page > scanPage {
		page = scanPage
	}
	for _, f := range []string{"created_at", "finished_at", "started_at"} {
		if !slices.Contains(fields, f) {
			fields = append(slices.Clone(fields), f)
		}
	}
	var rows []docstore.ScanRow
	scan := docstore.GroupScan{
		Collection: "conversations", Fields: fields, Limit: page,
		Filters: []docstore.Filter{{Field: "finished_at", Operator: ">=", Value: start}, {Field: "started_at", Operator: "<=", Value: end}},
		// Python orders by created_at only; Firestore then orders by the
		// inequality fields implicitly. ScanChildren appends a document-id key,
		// so those implicit orders must be explicit or the query is refused.
		Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true},
			{Field: "finished_at", Descending: true}, {Field: "started_at", Descending: true}},
	}
	for {
		got, err := scanner.ScanChildren(parent, scan)
		r.counts[caller] += max(1, len(got))
		if err != nil {
			return nil, err
		}
		rows = append(rows, got...)
		if (limit > 0 && len(rows) >= limit) || len(got) < page {
			if limit > 0 && len(rows) > limit {
				rows = rows[:limit]
			}
			return rows, nil
		}
		if len(rows) >= scanMaxRows {
			return nil, ErrDiscovery
		}
		last := got[len(got)-1]
		scan.After = []any{last.Fields["created_at"], last.Fields["finished_at"], last.Fields["started_at"]}
		scan.AfterPath = last.Path
	}
}

const (
	scanPage    = 500
	scanMaxRows = 5000
)

func candidate(set *batch.ConversationReadSet, collection string, row docstore.ScanRow) error {
	id := path.Base(row.Path)
	if id == "." || id == "/" || strings.Contains(id, "/") {
		return ErrPlan
	}
	fields, err := wireFields(row.Fields)
	if err != nil {
		return err
	}
	if !slices.Contains(set.CandidateIDs, id) {
		set.CandidateIDs = append(set.CandidateIDs, id)
	}
	set.Documents = append(set.Documents, batch.ConversationDocument{
		Row: batch.ConversationRow{Collection: collection, ID: id}, Fields: fields,
	})
	return nil
}
