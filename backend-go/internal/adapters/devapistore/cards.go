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
const cardFields = "is_deleted v3_owner_deleted v3_recording_text_erased v3_text_erased v3_audio_erased v3_audio_purge_pending deleted_spans send_blocked_spans v3_recording_ids v3_derived external_data.merge_metadata merge_target_job_id claims recording id status discarded deleted dream_duplicate_of sync_merged_into sync_bridge_pending relevance_decision sync_relevance_user_kept has_photos starred folder_user_set created_at started_at finished_at arrival_at clock language is_locked data_protection_level user_title source structured geolocation folder_id home_hidden_reason pre_pairing_quarantined summary_blocked_reason home_transcription_pending_at record_lane_owner record_projection_revision go_recording_state record_upload_failed finalization_status record_admitted_at has_content episode_transcription_pending_at sync_content_revision server_batch_audio_received server_batch_audio_closed server_batch_audio_start server_batch_audio_end home_transcription_deadline_at episode_transcription_deadline_at home_transcription_queue_observed_at record_audio_partial record_upload_sessions summary_due_at summary_output_present summary_completed_at"

type cardPosition struct {
	Stamp string `json:"ts"`
	ID    string `json:"id"`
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
	if q.Cursor != nil {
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

// CardSources checks what stands behind a window of rows before they are projected.
type CardSources = func([]docstore.ScanRow) error

// CardProjection decides storage visibility before pagination. A nil visible
// row still consumes a slot (locked and malformed records are filtered later).
type CardProjection = func(docstore.ScanRow) (developer.Document, bool, error)

// FolderNames reads the existing ordered folder projection in the same snapshot.
type FolderNames func(docstore.TenantReadTx) (map[string]string, error)

// Cards binds the conversation and folder projections to one read-only snapshot. marker is the
// gate's deletion read (deletionmarkercache.Request): it is checked again after the snapshot,
// before a page is returned. It reads Firestore if Redis shows a marker writer or cannot
// answer; otherwise an answer is reused for at most Python's deletion_marker_cache TTL (30 s).
func (s *Store) Cards(marker docstore.MarkerRead, project func(docstore.TenantReadTx, string, time.Time) (CardSources, CardProjection), folders FolderNames, now func() time.Time) developer.CardPage {
	return func(ctx context.Context, call apix.Call, q developer.PageQuery) (developer.Page, error) {
		uid := call.Tenant()
		scan, cursor, err := cardQuery(uid, q)
		if err != nil {
			return developer.Page{}, err
		}
		var page developer.Page
		at := now()
		err = s.docs.ReadTenantThenCheck(ctx, call, marker, func(tx docstore.TenantReadTx) error {
			var e error
			sources, body := project(tx, uid, at)
			page, e = scanCards(tx, scan, cursor, q.Limit, sources, body)
			if e != nil {
				return e
			}
			return attachFolderNames(tx, page.Rows, folders)
		})
		if err != nil {
			return developer.Page{}, err // the check after the snapshot can refuse a page already read
		}
		return page, nil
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
	sources           CardSources
	project           CardProjection
}

// Stop at the lookahead without advancing past it. Under a long hidden
// run resume at the last scanned position instead of claiming exhaustion.
func scanCards(tx docstore.TenantReadTx, scan docstore.GroupScan, cursor cardCursor, limit int, sources CardSources, project CardProjection) (developer.Page, error) {
	w := cardWindow{limit: limit, sources: sources, project: project, page: developer.Page{Progress: &developer.PageProgress{}}}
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
	unavailable := &apix.Error{Status: 503, Reason: developer.ReasonUnavailable, Detail: "Conversations temporarily unavailable"}
	if err := w.sources(rows); err != nil {
		return nil, unavailable
	}
	cards := make([]card, len(rows))
	var ids []string
	var checked []int
	for i, r := range rows {
		body, visible, err := w.project(r)
		if err != nil {
			return nil, unavailable
		}
		cards[i] = card{r, body, visible}
		if visible {
			ids, checked = append(ids, rowID(r.Path)), append(checked, i)
		}
	}
	markers, err := deletedCards(tx, ids)
	if err != nil {
		return nil, unavailable
	}
	for i, marker := range markers {
		if marker.Exists {
			cards[checked[i]].visible = false
		}
	}
	return cards, nil
}

// deletedCards answers GetMany of the deletion markers, from ten ids at Python's cost
// (conversation_markers.deleted_ids): one read proves an empty collection, and then queries
// of 30 ids bill only the markers that exist.
func deletedCards(tx docstore.TenantReadTx, ids []string) ([]docstore.Snapshot, error) {
	const collection = "deleted_conversations"
	if len(ids) < 10 {
		return tx.GetMany(collection, ids)
	}
	fields := []string{"__name__"}
	found, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: collection, Fields: fields, Limit: 1})
	if err != nil || len(found) == 0 {
		return nil, err
	}
	return tx.GetMasked(collection, ids, fields)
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
