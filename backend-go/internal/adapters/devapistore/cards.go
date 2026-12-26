package devapistore

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const cardKind = "developer_conversations"

// Only the Developer card mask. No transcript, pictures, application output,
// private speaker data, attachments or conversation-detail hydration.
const cardFields = "recording id status discarded deleted dream_duplicate_of sync_merged_into sync_bridge_pending relevance_decision sync_relevance_user_kept has_photos starred folder_user_set created_at started_at finished_at arrival_at clock language is_locked data_protection_level user_title source structured geolocation folder_id home_hidden_reason pre_pairing_quarantined summary_blocked_reason home_transcription_pending_at home_transcription_deadline_at record_lane_owner record_projection_revision record_upload_failed finalization_status record_admitted_at home_transcription_queue_observed_at has_content episode_transcription_pending_at episode_transcription_deadline_at sync_content_revision server_batch_audio_received server_batch_audio_closed"

type cardPosition struct {
	Stamp  string `json:"ts,omitempty"`
	ID     string `json:"id,omitempty"`
	Offset int    `json:"offset,omitempty"`
}
type cardCursor struct {
	Version     int          `json:"v"`
	Kind        string       `json:"k"`
	Owner       string       `json:"u"`
	Position    cardPosition `json:"p"`
	Fingerprint string       `json:"f"`
}

func cardQuery(owner string, q developer.PageQuery) (docstore.GroupScan, cardCursor, error) {
	scan := docstore.GroupScan{Collection: "conversations", Fields: strings.Fields(cardFields),
		Filters: []docstore.Filter{{Field: "discarded", Operator: "==", Value: false}, {Field: "status", Operator: "==", Value: "completed"}},
		Orders:  []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true}
	if q.FolderID != "" {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "folder_id", Operator: "==", Value: q.FolderID})
	}
	if q.Starred != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "starred", Operator: "==", Value: *q.Starred})
	}
	if q.IncludeText || q.FolderID != "" || q.Starred != nil {
		scan.Fields = nil
		scan.FullDocument = true
	}
	categories := append([]string{}, q.Categories...)
	slices.Sort(categories)
	if len(categories) > 0 {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "structured.category", Operator: "in", Value: categories})
	}
	if q.Start != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "created_at", Operator: ">=", Value: *q.Start})
	}
	if q.End != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "created_at", Operator: "<=", Value: *q.End})
	}
	raw, err := pythonCursorJSON(developer.Document{"categories": categories, "start": screenCursorDate(q.Start), "end": screenCursorDate(q.End)})
	if err != nil {
		return scan, cardCursor{}, err
	}
	digest := sha256.Sum256(raw)
	cursor := cardCursor{Version: 1, Kind: cardKind, Owner: owner, Fingerprint: fmt.Sprintf("%x", digest[:8])}
	if q.Cursor != nil && !scan.FullDocument {
		if !cursor.resume(*q.Cursor, &scan) {
			return scan, cursor, &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "Invalid cursor"}
		}
	}
	return scan, cursor, nil
}

func (c cardCursor) resume(token string, scan *docstore.GroupScan) bool {
	if len(token) > 4096 || token == "" {
		return false
	}
	data, err := base64.RawURLEncoding.DecodeString(strings.TrimRight(token, "="))
	var got cardCursor
	if err != nil || json.Unmarshal(data, &got) != nil || got.Kind != c.Kind || got.Version != c.Version || got.Owner != c.Owner || got.Fingerprint != c.Fingerprint {
		return false
	}
	id := got.Position.ID
	if _, err = docstore.Doc("conversations", id); err != nil || strings.TrimSpace(id) == "" {
		return false
	}
	stamp, err := time.Parse(time.RFC3339Nano, got.Position.Stamp)
	if err != nil {
		return false
	}
	scan.After = []any{stamp}
	scan.AfterPath = "users/" + c.Owner + "/conversations/" + id
	return true
}

func (c cardCursor) encode(pos cardPosition) (string, error) {
	c.Position = pos
	raw, err := pythonCursorJSON(c)
	if err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(raw), nil
}

// CardProjection decides storage visibility before pagination. A nil visible
// row still consumes a slot (locked and malformed records are filtered later).
type CardProjection func(docstore.ScanRow, time.Time) (developer.Document, bool)

// FolderNames reads the existing ordered folder projection in the same snapshot.
type FolderNames func(docstore.TenantReadTx) (map[string]string, error)

// Cards binds the conversation and folder projections to one read-only snapshot.
func (s *Store) Cards(project CardProjection, folders FolderNames, full PrepareRows) developer.CardPage {
	return func(ctx context.Context, call apix.Call, q developer.PageQuery) (developer.Page, error) {
		owner := call.Tenant()
		scan, cursor, err := cardQuery(owner, q)
		scan.Offset = q.Offset
		if err != nil {
			return developer.Page{}, err
		}
		var page developer.Page
		at := s.now.Now()
		err = s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
			var e error
			page, e = s.scanCards(tx, scan, cursor, q.Limit, project, at)
			if e != nil {
				return e
			}
			if scan.FullDocument {
				if e = full(tx, owner, page.Rows, at); e != nil {
					return e
				}
				if e = speakers(tx, page.Rows, q.IncludeText); e != nil {
					return e
				}
			}
			return attachFolderNames(tx, page.Rows, folders)
		})
		return page, err
	}
}

func attachFolderNames(tx docstore.TenantReadTx, rows []developer.Document, folders FolderNames) error {
	var names map[string]string
	for _, row := range rows {
		id := textField(row, "folder_id")
		if id == "" {
			continue
		}
		if names == nil {
			var err error
			names, err = folders(tx)
			if err != nil {
				return err
			}
		}
		if name, ok := names[id]; ok {
			row["folder_name"] = name
		}
	}
	return nil
}

type cardWindow struct {
	page              developer.Page
	last, visibleLast cardPosition
	seen              int
	limit             int
	project           CardProjection
	now               time.Time
}

// Stop at the lookahead without advancing past it. Under a long hidden
// run resume at the last scanned position instead of claiming exhaustion.
func (s *Store) scanCards(tx docstore.TenantReadTx, scan docstore.GroupScan, cursor cardCursor, limit int, project CardProjection, now time.Time) (developer.Page, error) {
	remaining := s.listBudget - scan.Offset
	if scan.FullDocument && remaining < 0 {
		return developer.Page{Truncated: true, Progress: &developer.PageProgress{}}, nil
	}
	if !scan.FullDocument && scan.Offset > 0 && remaining < 2 {
		// Python reserves a marker read per card and emits a REST retry cursor if no card fits.
		cursor.Kind = "rest_get_conversations"
		retry, err := cursor.encode(cardPosition{Offset: scan.Offset})
		return developer.Page{Truncated: true, Progress: &developer.PageProgress{NextCursor: retry}}, err
	}
	if scan.Offset > 500 {
		found, err := seekCards(tx, &scan)
		if err != nil || !found {
			return developer.Page{Progress: &developer.PageProgress{}}, err
		}
	}
	w := cardWindow{limit: limit, project: project, now: now, page: developer.Page{Progress: &developer.PageProgress{}}}
	for left := 500; left > 0; {
		scan.Limit = min(left, limit+1-w.seen)
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return developer.Page{}, err
		}
		cards, err := w.cards(tx, rows)
		if err != nil {
			return developer.Page{}, err
		}
		if w.consume(cards) {
			break
		}
		if len(rows) < scan.Limit {
			return w.page, nil
		}
		left -= len(rows)
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return developer.Page{}, err
		}
	}
	return w.finish(cursor, scan.FullDocument)
}

func (w *cardWindow) finish(cursor cardCursor, full bool) (developer.Page, error) {
	if full {
		w.page.Progress.HasMore = true
		return w.page, nil
	}
	if w.last.ID != "" {
		token, err := cursor.encode(w.last)
		if err != nil {
			return developer.Page{}, err
		}
		w.page.Progress.NextCursor = token
	}
	return w.page, nil
}

// Firestore DatetimeWithNanoseconds.rfc3339 emits six digits for whole seconds.
func cardStamp(t time.Time) string {
	if t.Nanosecond() == 0 {
		return t.UTC().Format("2006-01-02T15:04:05.000000Z")
	}
	return t.UTC().Format(time.RFC3339Nano)
}

type card struct {
	docstore.ScanRow
	body    developer.Document
	visible bool
}

// cards projects a window's rows and reads the deletion markers of the visible ones in the same
// snapshot: a deleted conversation whose row still exists is hidden, not a taken slot.
func (w *cardWindow) cards(tx docstore.TenantReadTx, rows []docstore.ScanRow) ([]card, error) {
	cards := make([]card, len(rows))
	var ids []string
	var checked []int
	for i, r := range rows {
		delete(r.Fields, "apps_results")
		body, visible := w.project(r, w.now)
		cards[i] = card{r, body, visible}
		if visible {
			ids, checked = append(ids, rowID(r.Path)), append(checked, i)
		}
	}
	markers, err := deletedMarkers(tx, ids)
	if err != nil {
		return nil, &apix.Error{Status: 503, Reason: developer.ReasonUnavailable, Detail: "Conversations temporarily unavailable"}
	}
	for i, marker := range markers {
		if marker.Exists {
			cards[checked[i]].visible = false
		}
	}
	return cards, nil
}

func deletedMarkers(tx docstore.TenantReadTx, ids []string) ([]docstore.Snapshot, error) {
	fields := []string{"deleted_at"}
	// A single empty probe replaces multiple IN queries in the same snapshot.
	if len(ids) > 30 {
		rows, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: "deleted_conversations", Limit: 1, Fields: fields})
		if err != nil || len(rows) == 0 {
			return nil, err
		}
	}
	return tx.GetMasked("deleted_conversations", ids, fields)
}

func (w *cardWindow) consume(cards []card) bool {
	for _, r := range cards {
		ts, ok := r.Fields["created_at"].(time.Time)
		if !ok {
			w.last = cardPosition{}
			return true
		}
		if r.visible && w.seen == w.limit {
			w.last = w.visibleLast
			return true
		}
		w.page.Progress.Consumed++
		w.last = cardPosition{Stamp: cardStamp(ts), ID: rowID(r.Path)}
		if r.visible {
			w.seen++
			w.visibleLast = w.last
			if r.body != nil {
				w.page.Rows = append(w.page.Rows, r.body)
			}
		}
	}
	return false
}

func seekCards(tx docstore.TenantReadTx, scan *docstore.GroupScan) (bool, error) {
	// Firestore charges for skipped rows. For a deep offset, page only
	// the sort keys until the regular scan can resume at the exact row.

	skip := *scan
	skip.FullDocument, skip.Fields, skip.Offset = false, []string{"created_at"}, 0
	for left := scan.Offset; left > 0; {
		skip.Limit = min(left, 501)
		rows, err := tx.ScanChildren(nil, skip)
		if err != nil {
			return false, err
		}
		if len(rows) < skip.Limit {
			return false, nil
		}
		skip, err = skip.AfterRow(rows[len(rows)-1])
		if err != nil {
			return false, err
		}
		left -= len(rows)
	}
	scan.Offset, scan.After, scan.AfterPath = 0, skip.After, skip.AfterPath
	return true, nil
}
