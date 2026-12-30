package reviewstore

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"maps"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

const (
	journalSize = 30
	journalAge  = 30 * 24 * time.Hour
	// journalPages bounds the pages one request reads while every row is hidden.
	journalPages = 10
)

// DreamAudience holds the staged deployment's Python eligibility inputs.
type DreamAudience struct {
	Mode        string
	PaidPercent int
	Allowlisted func(string) bool
	PaidPlan    func(string) bool
}

func (a DreamAudience) eligible(uid string, user map[string]any) bool {
	if uid == "" || strings.HasPrefix(uid, "dream-canary-") ||
		truthy(user["dream_canary"]) || truthy(user["deleted"]) || truthy(user["deletion_requested_at"]) {
		return false
	}
	switch strings.ToLower(strings.TrimSpace(a.Mode)) {
	case "", "all":
		return true
	case "allowlist":
		return a.Allowlisted != nil && a.Allowlisted(uid)
	case "paid":
		if a.Allowlisted != nil && a.Allowlisted(uid) {
			return true
		}
		digest := sha256.Sum256([]byte("dream-agent-paid:" + uid))
		if a.PaidPercent < 1 || a.PaidPercent > 100 || int(binary.BigEndian.Uint32(digest[:])%100) >= a.PaidPercent {
			return false
		}
		plan := user["plan"]
		if subscription, exists := asObject(user["subscription"])["plan"]; exists {
			plan = subscription
		}
		return a.PaidPlan != nil && a.PaidPlan(text(plan))
	default:
		return false
	}
}

// ChangesStore owns the fenced journal scan and the Python envelope codec.
type ChangesStore struct {
	docs       *docstore.Store
	clock      clock.Clock
	codec      crypt.Codec
	audience   DreamAudience
	recordings RecordingReader
	hidden     *prometheus.CounterVec
}

// NewChanges binds the review feed to its fenced store and Dream policy.
func NewChanges(docs *docstore.Store, clk clock.Clock, secret string, audience DreamAudience, recordings RecordingReader) *ChangesStore {
	return &ChangesStore{docs: docs, clock: clk, codec: crypt.New(secret), audience: audience, recordings: recordings}
}

// maxRecordingReads bounds the recording, marker and part documents of one request, over all its pages.
const maxRecordingReads = 500

// journalRead is what the pages of one request share.
type journalRead struct {
	documents int // what is left of maxRecordingReads
	newest    func() ([]docstore.ScanRow, error)
	hidden    []string // the cause of each change left out by the recording check
}

// Changes returns the first page with a change to show, without writing the journal. The app
// offers no next page below an empty one, so a page whose rows are all hidden is read past.
func (s *ChangesStore) Changes(ctx context.Context, call apix.Call, cursor string) (review.ChangesPage, error) {
	uid := call.Tenant()
	var page review.ChangesPage
	var hidden []string
	since := s.clock.Now().Add(-journalAge)
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		showDream := sync.OnceValues(func() (bool, error) {
			var user map[string]any
			_, readErr := tx.Get(nil, &user)
			return readErr == nil && s.audience.eligible(uid, user), readErr
		})
		read := &journalRead{documents: maxRecordingReads, newest: sync.OnceValues(tx.NewestDeletion)}
		scan, scanErr := journalScan(tx, uid, cursor, since)
		for range journalPages {
			if scanErr != nil {
				return scanErr
			}
			rows, readErr := tx.ScanChildren(nil, scan)
			if readErr == nil {
				page, readErr = s.journalPage(ctx, tx, uid, rows, showDream, read)
			}
			hidden = read.hidden
			if readErr != nil || len(page.Changes) > 0 || page.NextCursor == nil {
				return readErr
			}
			scan, scanErr = scan.AfterRow(rows[journalSize-1])
		}
		return scanErr
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, docstore.ErrDeletionsUnread) {
		return review.ChangesPage{}, review.ChangesGateBusy()
	}
	if err == nil {
		s.countHidden(hidden)
	}
	return page, err
}

func (s *ChangesStore) journalPage(ctx context.Context, tx docstore.TenantReadTx, uid string, rows []docstore.ScanRow, showDream func() (bool, error), read *journalRead) (review.ChangesPage, error) {
	decoded := make([]map[string]any, 0, len(rows))
	for _, row := range rows {
		fields, err := s.decodeJournal(uid, row.Fields)
		if err != nil {
			return review.ChangesPage{}, err
		}
		decoded = append(decoded, fields)
	}
	show := false
	if slices.ContainsFunc(decoded[:min(len(decoded), journalSize)], requiresAudience) {
		var err error
		if show, err = showDream(); err != nil {
			return review.ChangesPage{}, err
		}
	}
	return s.projectChanges(ctx, tx, uid, decoded, show, read)
}

func journalScan(tx docstore.TenantReadTx, uid, cursor string, since time.Time) (docstore.GroupScan, error) {
	scan := docstore.GroupScan{
		Collection: "review_changes", Limit: journalSize + 1, FullDocument: true, DocumentIDDescending: true,
		Orders:  []docstore.ScanOrder{{Field: "created_at", Descending: true}},
		Filters: []docstore.Filter{{Field: "created_at", Operator: ">=", Value: since}},
	}
	if cursor != "" {
		after, err := journalCursor(tx, uid, cursor, since)
		if err != nil {
			return docstore.GroupScan{}, err
		}
		scan.After, scan.AfterPath = []any{after.created}, after.path
	}
	return scan, nil
}

type journalPosition struct {
	created time.Time
	path    string
}

func journalCursor(tx docstore.TenantReadTx, uid, cursor string, since time.Time) (journalPosition, error) {
	sum := sha256.Sum256([]byte(cursor))
	id := hex.EncodeToString(sum[:])
	var row map[string]any
	found, err := tx.Get([]string{"review_changes", id}, &row)
	if err != nil {
		return journalPosition{}, err
	}
	if !found {
		return journalPosition{}, review.InvalidChangeCursor()
	}
	created, ok := row["created_at"].(time.Time)
	if !ok {
		return journalPosition{}, review.MalformedProjection()
	}
	if created.Before(since) {
		return journalPosition{}, review.InvalidChangeCursor()
	}
	return journalPosition{created: created, path: "users/" + uid + "/review_changes/" + id}, nil
}

func requiresAudience(row map[string]any) bool {
	phase, present := row["phase"]
	key := text(row["edit_key"])
	return (!present || phase == "applied") && (strings.HasPrefix(key, "agent:") || strings.HasPrefix(key, "dream:"))
}

// changeConversations lists the conversations a row names: in its refs, its edits, its
// transcript correction and the evidence of a memory cleanup. The row quotes them, so one
// deleted conversation hides the row.
func changeConversations(row map[string]any) []string {
	ids := []string{text(asObject(row["transcript_overlay"])["conversation_id"])}
	for _, value := range list(asObject(row["change"])["refs"]) {
		if ref := asObject(value); ref["type"] == "conversation" {
			ids = append(ids, text(ref["id"]))
		}
	}
	for _, value := range list(row["edits"]) {
		if edit := asObject(value); edit["collection"] == "conversations" {
			ids = append(ids, text(edit["document_id"]))
		}
	}
	for _, value := range list(asObject(asObject(row["memory_hygiene"])["edit"])["evidence"]) {
		ref, _, _ := strings.Cut(text(value), "#")
		if id, cited := strings.CutPrefix(ref, "conversations/"); cited {
			ids = append(ids, id)
		}
	}
	return ids
}

// shownMemories lists the memories whose words a change shows, as they were stored: the one it
// rewrote or closed, each one it merged, and the one that replaced a closed one.
func shownMemories(row map[string]any) []any {
	memories, merged := row["before"].([]any)
	if !merged {
		memories = []any{row["before"]}
	}
	return slices.Concat(memories, objectValues(asObject(row["memory_hygiene"])["before"]))
}

// memoryConversations lists the conversations that a stored memory came from.
func memoryConversations(memory any) []string {
	var ids []string
	for _, value := range list(asObject(memory)["evidence"]) {
		evidence := asObject(value)
		id := text(evidence["conversation_id"])
		if id == "" && evidence["source_type"] == "conversation" {
			id = text(evidence["source_id"]) // A ledger write (merge, rewrite) and the legacy backfill keep only this one.
		}
		ids = append(ids, id)
	}
	return ids
}

// sourceDeleted hides a change that names a deleted conversation, or that shows a memory with no
// conversation left. The change shows the words of each memory, so each one is judged alone.
func sourceDeleted(row map[string]any, deleted docstore.DeletedSet) bool {
	return slices.ContainsFunc(changeConversations(row), func(id string) bool { return deleted[id] }) ||
		slices.ContainsFunc(shownMemories(row), func(memory any) bool { return deleted.All(memoryConversations(memory)) })
}

// cleanupLead covers the time between a cleanup reading a conversation and writing its change.
const cleanupLead = 24 * time.Hour

// deletedSince reports whether a conversation was deleted since the change was made, or that this
// cannot be told. newest reads the latest deletion marker.
func deletedSince(row map[string]any, newest func() ([]docstore.ScanRow, error)) (bool, error) {
	markers, err := newest()
	if err != nil || len(markers) == 0 {
		return false, err
	}
	deleted, known := markers[0].Fields["deleted_at"].(time.Time)
	created, dated := row["created_at"].(time.Time)
	return !known || !dated || !deleted.Before(created.Add(-cleanupLead)), nil
}

// changeTasks lists the tasks whose words a change shows.
func changeTasks(row map[string]any) []string { return changeItems(row, "task", "action_items") }

func changePeople(row map[string]any) []string { return changeItems(row, "person", "people") }

func changeItems(row map[string]any, kind, collection string) []string {
	var ids []string
	for _, value := range list(asObject(row["change"])["refs"]) {
		if ref := asObject(value); ref["type"] == kind {
			ids = append(ids, text(ref["id"]))
		}
	}
	for _, value := range list(row["edits"]) {
		if edit := asObject(value); edit["collection"] == collection {
			ids = append(ids, text(edit["document_id"]))
		}
	}
	return slices.DeleteFunc(ids, func(id string) bool { return !docstore.StorableID(id) })
}

// earlyTask stands in for the conversation of a task that carries the pre-pairing mark itself.
// It is no document ID, so no stored conversation can have it.
const earlyTask = "/"

// taskConversations maps each stored task of these changes to its conversation.
func taskConversations(tx docstore.TenantReadTx, rows []map[string]any, live map[string]bool) (map[string]string, error) {
	var ids []string
	for _, row := range rows {
		ids = append(ids, changeTasks(row)...)
	}
	slices.Sort(ids)
	ids = slices.Compact(ids)
	found := make(map[string]string, len(ids))
	for chunk := range slices.Chunk(ids, 100) {
		tasks, err := tx.GetMany("action_items", chunk)
		if err != nil {
			return nil, errors.Join(docstore.ErrDeletionsUnread, err)
		}
		for i, task := range tasks {
			if task.Exists {
				live["task/"+chunk[i]] = visibleItem(task)
				found[chunk[i]] = text(task.Fields["conversation_id"])
				if playback.Quarantined(task.Fields) {
					found[chunk[i]] = earlyTask
				}
			}
		}
	}
	return found, nil
}

// taskDeleted hides a change that shows a task of a deleted conversation. Deleting a conversation
// removes its tasks, so a task that is gone counts when a conversation was deleted since.
func taskDeleted(row map[string]any, tasks map[string]string, deleted docstore.DeletedSet, newest func() ([]docstore.ScanRow, error)) (bool, error) {
	missing := false
	for _, id := range changeTasks(row) {
		conversation, stored := tasks[id]
		if deleted[conversation] {
			return true, nil
		}
		missing = missing || !stored
	}
	if !missing {
		return false, nil
	}
	return deletedSince(row, newest)
}

// Read the capture with the pairing mark only for directly named cards.
func (s *ChangesStore) goneConversations(tx docstore.TenantReadTx, ids []string, named map[string]bool, p *recordingPage) (docstore.DeletedSet, error) {
	gone, err := tx.DeletedConversations(ids)
	if err != nil {
		return nil, err
	}
	p.marked = maps.Clone(gone)
	for _, direct := range []bool{false, true} {
		var batch []string
		for id, deleted := range gone {
			if !deleted && named[id] == direct {
				batch = append(batch, id)
			}
		}
		fields := playback.PairingReadFields()
		if direct {
			fields = s.recordings.ReviewFields()
		}
		rows, readErr := tx.GetMasked("conversations", batch, fields)
		if readErr != nil {
			return nil, errors.Join(docstore.ErrDeletionsUnread, readErr)
		}
		for i, row := range rows {
			id := batch[i]
			gone[id] = playback.Quarantined(row.Fields)
			if direct && !gone[id] {
				p.cards[id] = row
			}
		}
	}
	gone[earlyTask] = true
	return gone, nil
}

func applied(row map[string]any) bool {
	phase, present := row["phase"]
	return !present || phase == "applied"
}

func changeSources(rows []map[string]any, showDream bool) ([]map[string]any, []string, map[string]bool) {
	var shown []map[string]any
	var sources []string
	named := map[string]bool{}
	for _, row := range rows {
		if !applied(row) || !showDream && requiresAudience(row) {
			continue
		}
		shown = append(shown, row)
		for _, id := range changeConversations(row) {
			named[id] = true
		}
		for _, memory := range shownMemories(row) {
			sources = append(sources, memoryConversations(memory)...)
		}
	}
	return shown, sources, named
}

// visibleChanges keeps the applied changes that this reader may see and that show nothing of a deleted or marked conversation.
func (s *ChangesStore) visibleChanges(ctx context.Context, tx docstore.TenantReadTx, uid string, rows []map[string]any, showDream bool, read *journalRead) ([]review.Change, error) {
	shown, sources, named := changeSources(rows, showDream)
	p := recordingPage{cards: map[string]docstore.Snapshot{}, live: map[string]bool{}}
	tasks, err := taskConversations(tx, shown, p.live)
	if err != nil {
		return nil, err
	}
	sources = slices.AppendSeq(sources, maps.Keys(named))
	deleted, err := s.goneConversations(tx, slices.AppendSeq(sources, maps.Values(tasks)), named, &p)
	if err != nil {
		return nil, err
	}
	if shown, err = withoutWithheld(tx, shown, p.live); err != nil {
		return nil, err
	}
	var eligible []map[string]any
	for _, row := range shown {
		hidden := sourceDeleted(row, deleted)
		if !hidden {
			if hidden, err = taskDeleted(row, tasks, deleted, read.newest); err != nil {
				return nil, err
			}
		}
		if hidden {
			continue
		}
		eligible = append(eligible, row)
	}
	return s.projectRows(ctx, tx, uid, p, eligible, read)
}

func (s *ChangesStore) projectChanges(ctx context.Context, tx docstore.TenantReadTx, uid string, rows []map[string]any, showDream bool, read *journalRead) (review.ChangesPage, error) {
	visible, err := s.visibleChanges(ctx, tx, uid, rows[:min(journalSize, len(rows))], showDream, read)
	if err != nil {
		return review.ChangesPage{}, err
	}
	page := review.ChangesPage{Changes: visible}
	if len(rows) > journalSize {
		cursor, ok := asObject(rows[journalSize-1]["change"])["change_id"].(string)
		if !ok {
			return review.ChangesPage{}, review.MalformedProjection()
		}
		page.NextCursor = &cursor
	}
	return page, nil
}
