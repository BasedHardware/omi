package speakerstailstore

import (
	"cmp"
	"context"
	"errors"
	"path"
	"slices"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// PickerRows binds the decoder and history gate to one read snapshot.
type PickerRows struct {
	Prepare func(string, row) (row, error)
	Hidden  func(row) bool
}

// Transcript reads the owner and all members in one fenced snapshot.
func (s *Store) Transcript(ctx context.Context, c apix.Call, q api.PickerQuery) (api.Transcript, error) {
	var result api.Transcript
	if !docstore.StorableID(q.ID) {
		return result, docstore.ErrPath
	}
	var rule string
	if s.HistoryRule != nil {
		rule = s.HistoryRule(ctx, c)
	}
	owner := c.Tenant()
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows := s.PickerRows(tx, owner, q, rule)
		anchor, err := rows.current(tx, q.ID)
		if err != nil {
			return err
		}
		rec, err := rows.discover(tx, anchor, s.RenameDisabled)
		if err != nil {
			return err
		}
		result, err = rows.project(rec, s.RepeatsDisabled)
		result.Enabled = !s.RenameDisabled
		return err
	})
	return result, fence(err)
}

func present(v any) bool {
	switch x := v.(type) {
	case []any:
		return len(x) > 0
	case row:
		return len(x) > 0
	case nil:
		return false
	case bool:
		return x
	case string:
		return x != ""
	case int64:
		return x != 0
	case float64:
		return x != 0
	}
	return true
}

func discarded(m row) bool {
	if present(m["discarded"]) {
		return true
	}
	if object(m["relevance_decision"])["verdict"] != "discard" {
		return false
	}
	for _, key := range []string{"sync_relevance_user_kept", "has_photos", "photos", "user_title", "starred", "folder_user_set"} {
		if present(m[key]) {
			return false
		}
	}
	return true
}

func (r PickerRows) product(id string, m row) (row, error) {
	m, err := r.Prepare(id, m)
	if err != nil {
		return nil, err
	}
	if present(m["recording"]) || playback.Quarantined(m) {
		return row{}, nil
	}
	return m, nil
}

func (r PickerRows) current(tx docstore.TenantReadTx, id string) (row, error) {
	seen := map[string]bool{}
	for docstore.StorableID(id) && !seen[id] && len(seen) < 16 {
		seen[id] = true
		var raw row
		ok, err := tx.Get([]string{"conversations", id}, &raw)
		if err != nil {
			return nil, err
		}
		if !ok {
			break
		}
		m, err := r.product(id, raw)
		if err != nil {
			return nil, err
		}
		if len(m) == 0 {
			break
		}
		if present(m["deleted"]) {
			id = str(m["sync_merged_into"])
			if present(m["sync_merged_into"]) && !docstore.StorableID(id) {
				return nil, docstore.ErrPath
			}
			continue
		}
		return openAnchor(tx, id, m)
	}
	return nil, api.ErrMissing
}

func openAnchor(tx docstore.TenantReadTx, id string, m row) (row, error) {
	if discarded(m) {
		return nil, api.ErrMissing
	}
	keys := markerIDs(id, m)
	gone, err := tx.DeletedConversations(keys)
	if err != nil {
		return nil, api.ErrMarkers
	}
	if slices.ContainsFunc(keys, func(key string) bool { return gone[key] }) {
		return nil, api.ErrMissing
	}
	if playback.Withdrawn(m) && !present(m["is_locked"]) { // a locked row is refused later, with 402
		return nil, api.ErrMissing
	}
	m["id"] = id
	return m, nil
}

func (r PickerRows) discover(tx docstore.TenantReadTx, a row, disabled bool) (recording, error) {
	rec := recording{[]row{a}, "partial"}
	derived := a["v3_derived"] == true
	if disabled && !derived {
		return rec, nil
	}
	if present(a["is_locked"]) {
		return rec, api.ErrLocked
	}
	if len(array(a["transcript_segments"])) > 10000 {
		return rec, api.ErrLimit
	}
	if derived {
		rec.coverage = "complete"
		return rec, nil
	}
	scopes := scopesOf(a)
	if len(scopes) == 0 || len(scopes) > 30 {
		return rec, nil
	}
	hits, complete, err := pickerMembers(tx, a, scopes)
	if err != nil || len(hits) > 64 {
		return rec, err
	}
	return r.includeMembers(tx, rec, hits, complete)
}

func (r PickerRows) includeMembers(tx docstore.TenantReadTx, rec recording, hits []docstore.ScanRow, complete bool) (recording, error) {
	a := rec.rows[0]
	count := len(array(a["transcript_segments"]))
	candidates := map[string]row{}
	var keys []string
	for _, doc := range hits {
		id := path.Base(doc.Path)
		if id == a["id"] {
			continue
		}
		m, err := r.product(id, doc.Fields)
		if err != nil {
			return rec, err
		}
		count += len(array(m["transcript_segments"]))
		if len(m) == 0 || present(m["deleted"]) || present(m["is_locked"]) || discarded(m) || playback.Withdrawn(m) {
			complete = false
			continue
		}
		candidates[id] = m
		keys = append(keys, markerIDs(id, m)...)
	}
	if count > 10000 {
		return rec, nil
	}
	gone, err := tx.DeletedConversations(keys)
	if err != nil {
		if errors.Is(err, docstore.ErrDeletionsUnread) {
			return rec, nil
		}
		return rec, err
	}
	for id, m := range candidates {
		if slices.ContainsFunc(markerIDs(id, m), func(key string) bool { return gone[key] }) {
			complete = false
			continue
		}
		m["id"] = id
		rec.rows = append(rec.rows, m)
	}
	if complete && len(rec.rows) == len(hits) && !slices.ContainsFunc(rec.rows, func(m row) bool { return m["recording_speaker_scopes_at_creation"] != true }) {
		rec.coverage = "complete"
	}
	return rec, nil
}

// Keep the documents returned by the index reads. A second point lookup
// for each candidate would see the same contents in this transaction.
func pickerMembers(tx docstore.TenantReadTx, a row, scopes []string) ([]docstore.ScanRow, bool, error) {
	filters := lineageFilters(a, scopes)
	seen := map[string]bool{}
	var docs []docstore.ScanRow
	complete := true
	for i, f := range filters {
		hits, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: "conversations", FullDocument: true, Limit: 65, Filters: []docstore.Filter{f}})
		if err != nil {
			return nil, false, err
		}
		for _, doc := range hits {
			id := path.Base(doc.Path)
			if seen[id] {
				continue
			}
			seen[id] = true
			docs = append(docs, doc)
			if len(docs) > 64 {
				return docs, false, nil
			}
			if i != 0 {
				complete = false
			}
		}
	}
	if !seen[str(a["id"])] {
		docs = append(docs, docstore.ScanRow{Path: str(a["id"])})
		complete = false
	}
	return docs, complete, nil
}

func (r PickerRows) project(rec recording, disableRepeats bool) (api.Transcript, error) {
	out := api.Transcript{Coverage: rec.coverage}
	starts := map[string]float64{}
	var origin float64
	first := true
	for _, member := range rec.rows {
		if err := validateLegacy(member); err != nil {
			return out, err
		}
	}
	visible := slices.DeleteFunc(rec.rows, r.Hidden)
	if len(visible) == 0 {
		return out, api.ErrLocked
	}
	for _, m := range visible {
		if present(m["is_locked"]) {
			return out, api.ErrLocked
		}
		value, ok, err := recordedTime(m)
		if err != nil {
			return out, err
		}
		if !ok {
			continue
		}
		starts[str(m["id"])] = value
		if first || value < origin {
			origin = value
			first = false
		}
	}
	slices.SortFunc(visible, func(a, b row) int {
		x, y := str(a["id"]), str(b["id"])
		return cmp.Or(cmp.Compare(starts[x], starts[y]), cmp.Compare(x, y))
	})
	for _, m := range visible {
		id := str(m["id"])
		var offset float64
		if at := starts[id]; at != 0 {
			offset = max(0, at-origin)
		}
		lines, err := pickerLines(id, m, disableRepeats, starts[id])
		if err != nil {
			return out, err
		}
		out.Conversations = append(out.Conversations, api.Member{ID: id, RecordingOffsetSeconds: apix.Float(offset), TranscriptSegments: lines})
	}
	return out, nil
}

func recordedTime(m row) (float64, bool, error) {
	raw := m["started_at"]
	if !present(raw) {
		raw = m["created_at"]
	}
	t := stamp(raw)
	if t.IsZero() {
		if text, ok := raw.(string); ok {
			var err error
			for _, layout := range []string{"2006-01-02T15:04:05", "2006-01-02", "2006-01-02 15:04:05", "2006-01-02T15:04"} {
				t, err = time.Parse(layout, text)
				if err == nil {
					break
				}
			}
			if err != nil {
				return 0, false, err
			}
		} else {
			return 0, false, nil
		}
	}
	value := float64(t.UnixMicro()) / 1e6
	return value, true, nil
}
