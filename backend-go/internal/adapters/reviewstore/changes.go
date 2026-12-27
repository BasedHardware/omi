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
	docs     *docstore.Store
	clock    clock.Clock
	codec    crypt.Codec
	audience DreamAudience
}

// NewChanges binds the review feed to its fenced store and Dream policy.
func NewChanges(docs *docstore.Store, clk clock.Clock, secret string, audience DreamAudience) *ChangesStore {
	return &ChangesStore{docs: docs, clock: clk, codec: crypt.New(secret), audience: audience}
}

// Changes returns the first page with a change to show, without writing the journal. The app
// offers no next page below an empty one, so a page whose rows are all hidden is read past.
// A row that can't be read is left out. If nothing else is there to show, that is an error, not
// an empty feed.
func (s *ChangesStore) Changes(ctx context.Context, call apix.Call, cursor string) (review.ChangesPage, error) {
	uid := call.Tenant()
	var page review.ChangesPage
	damaged := false
	since := s.clock.Now().Add(-journalAge)
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		showDream := sync.OnceValues(func() (bool, error) {
			var user map[string]any
			_, readErr := tx.Get(nil, &user)
			return readErr == nil && s.audience.eligible(uid, user), readErr
		})
		scan, scanErr := journalScan(tx, uid, cursor, since)
		for range journalPages {
			if scanErr != nil {
				return scanErr
			}
			rows, readErr := tx.ScanChildren(nil, scan)
			if readErr == nil {
				var unread bool
				page, unread, readErr = s.journalPage(tx, uid, rows, showDream)
				damaged = damaged || unread
			}
			if readErr != nil || len(page.Changes) > 0 || len(rows) <= journalSize {
				return readErr
			}
			scan, scanErr = scan.AfterRow(rows[journalSize-1])
		}
		return scanErr
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, docstore.ErrDeletionsUnread) {
		return review.ChangesPage{}, review.ChangesGateBusy()
	}
	if err == nil && damaged && cursor == "" && len(page.Changes) == 0 {
		return review.ChangesPage{}, review.MalformedProjection()
	}
	return page, err
}

// journalPage also reports whether it left out a row that can't be read.
func (s *ChangesStore) journalPage(tx docstore.TenantReadTx, uid string, rows []docstore.ScanRow, showDream func() (bool, error)) (page review.ChangesPage, damaged bool, err error) {
	decoded := make([]map[string]any, 0, journalSize)
	for _, row := range rows[:min(journalSize, len(rows))] {
		fields, unread := s.decodeJournal(uid, row.Fields)
		if unread != nil {
			damaged = true
			continue
		}
		decoded = append(decoded, fields)
	}
	show := false
	if slices.ContainsFunc(decoded, requiresAudience) {
		if show, err = showDream(); err != nil {
			return review.ChangesPage{}, damaged, err
		}
	}
	page, unread, err := projectChanges(tx, decoded, show)
	if err == nil && len(rows) > journalSize {
		page.NextCursor = lastChangeID(decoded)
	}
	return page, damaged || unread, err
}

// lastChangeID is the cursor behind these rows. The rows after it can't be read, so none is shown twice.
func lastChangeID(rows []map[string]any) *string {
	for _, row := range slices.Backward(rows) {
		if id, ok := asObject(row["change"])["change_id"].(string); ok {
			return &id
		}
	}
	return nil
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
// A named conversation without a row counts too: deleting an import leaves no marker.
func sourceDeleted(row map[string]any, deleted, absent docstore.DeletedSet) bool {
	return slices.ContainsFunc(changeConversations(row), func(id string) bool { return deleted[id] || absent[id] }) ||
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

// dropUnnamedSpeech leaves the quoted speech, its conversation's title and date, and the reason
// that explains it out of the answer when the change does not name that conversation and one was
// deleted since, because it can be the same one. The same if no conversation began when the quoted
// one did, because deleting an import leaves no marker.
func dropUnnamedSpeech(row map[string]any, checked docstore.DeletedSet, newest func() ([]docstore.ScanRow, error), living func() (map[time.Time]bool, error)) error {
	change := asObject(row["change"])
	if change["context"] == nil || checked.Names(changeConversations(row)) {
		return nil
	}
	gone, err := deletedSince(row, newest)
	if err != nil {
		return err
	}
	if !gone {
		starts, err := living()
		if err != nil {
			return err
		}
		start, dated := quotedStart(row)
		gone = !dated || !starts[start]
	}
	if !gone {
		return nil
	}
	delete(change, "context")
	delete(change, "reason")
	return nil
}

// quotedStart is the start of the conversation that a change quotes, as Python stored it with the quote.
func quotedStart(row map[string]any) (time.Time, bool) {
	switch date := asObject(asObject(row["change"])["context"])["conversation_date"].(type) {
	case time.Time:
		return date.UTC(), true
	case string:
		start, err := time.Parse(time.RFC3339Nano, date)
		return start.UTC(), err == nil
	}
	return time.Time{}, false
}

// livingStarts returns when the quoted conversations that are still there began. A page has no more
// rows than Firestore takes values in one "in" filter.
func livingStarts(tx docstore.TenantReadTx, rows []map[string]any) (map[time.Time]bool, error) {
	living := map[time.Time]bool{}
	var starts []time.Time
	for _, row := range rows {
		if start, dated := quotedStart(row); dated && !slices.Contains(starts, start) {
			starts = append(starts, start)
		}
	}
	if len(starts) == 0 {
		return living, nil
	}
	err := tx.StreamChildren(docstore.Stream{
		Collection: "conversations", Fields: []string{"started_at", "deleted"},
		Filters: []docstore.Filter{{Field: "started_at", Operator: "in", Value: starts}},
	}, func(row docstore.ScanRow) (bool, error) {
		if start, ok := row.Fields["started_at"].(time.Time); ok && row.Fields["deleted"] != true {
			living[start.UTC()] = true
		}
		return false, nil
	})
	if err != nil {
		return nil, errors.Join(docstore.ErrDeletionsUnread, err)
	}
	return living, nil
}

// changeTasks lists the tasks whose words a change shows.
func changeTasks(row map[string]any) []string {
	var ids []string
	for _, value := range list(asObject(row["change"])["refs"]) {
		if ref := asObject(value); ref["type"] == "task" {
			ids = append(ids, text(ref["id"]))
		}
	}
	for _, value := range list(row["edits"]) {
		if edit := asObject(value); edit["collection"] == "action_items" {
			ids = append(ids, text(edit["document_id"]))
		}
	}
	return slices.DeleteFunc(ids, func(id string) bool { return !docstore.StorableID(id) })
}

// earlyTask stands in for the conversation of a task that carries the pre-pairing mark itself.
// It is no document ID, so no stored conversation can have it.
const earlyTask = "/"

// taskConversations maps each stored task of these changes to its conversation.
func taskConversations(tx docstore.TenantReadTx, rows []map[string]any) (map[string]string, error) {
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

// goneConversations is DeletedConversations with the ones that carry the pre-pairing mark
// counted as deleted: a change must not show their words either. absent are the ones that have
// neither a marker nor a row.
func goneConversations(tx docstore.TenantReadTx, ids []string) (gone, absent docstore.DeletedSet, err error) {
	gone, err = tx.DeletedConversations(ids)
	if err != nil {
		return nil, nil, err
	}
	var stored []string
	for id, deleted := range gone {
		if !deleted {
			stored = append(stored, id)
		}
	}
	rows, err := tx.GetMasked("conversations", stored, playback.PairingReadFields())
	if err != nil {
		return nil, nil, errors.Join(docstore.ErrDeletionsUnread, err)
	}
	absent = docstore.DeletedSet{}
	for i, row := range rows {
		gone[stored[i]] = playback.Quarantined(row.Fields)
		absent[stored[i]] = !row.Exists
	}
	gone[earlyTask] = true
	return gone, absent, nil
}

func applied(row map[string]any) bool {
	phase, present := row["phase"]
	return !present || phase == "applied"
}

// visibleChanges keeps the applied changes that this reader may see and that show nothing of a deleted or marked conversation.
func visibleChanges(tx docstore.TenantReadTx, rows []map[string]any, showDream bool) ([]map[string]any, error) {
	var shown []map[string]any
	var sources []string
	for _, row := range rows {
		if !applied(row) || !showDream && requiresAudience(row) {
			continue
		}
		shown = append(shown, row)
		sources = append(sources, changeConversations(row)...)
		for _, memory := range shownMemories(row) {
			sources = append(sources, memoryConversations(memory)...)
		}
	}
	tasks, err := taskConversations(tx, shown)
	if err != nil {
		return nil, err
	}
	deleted, absent, err := goneConversations(tx, slices.AppendSeq(sources, maps.Values(tasks)))
	if err != nil {
		return nil, err
	}
	if shown, err = withoutWithheld(tx, shown); err != nil {
		return nil, err
	}
	newest := sync.OnceValues(tx.NewestDeletion)
	living := sync.OnceValues(func() (map[time.Time]bool, error) { return livingStarts(tx, shown) })
	var visible []map[string]any
	for _, row := range shown {
		hidden := sourceDeleted(row, deleted, absent)
		if !hidden {
			if hidden, err = taskDeleted(row, tasks, deleted, newest); err != nil {
				return nil, err
			}
		}
		if hidden {
			continue
		}
		if err := dropUnnamedSpeech(row, deleted, newest, living); err != nil {
			return nil, err
		}
		visible = append(visible, row)
	}
	return visible, nil
}

// projectChanges also reports whether it left out a row that has no valid change.
func projectChanges(tx docstore.TenantReadTx, rows []map[string]any, showDream bool) (page review.ChangesPage, damaged bool, err error) {
	visible, err := visibleChanges(tx, rows, showDream)
	if err != nil {
		return review.ChangesPage{}, false, err
	}
	page = review.ChangesPage{Changes: make([]review.Change, 0, len(visible))}
	for _, row := range visible {
		change, invalid := projectChange(row)
		if invalid != nil {
			damaged = true
			continue
		}
		page.Changes = append(page.Changes, change)
	}
	return page, damaged, nil
}
