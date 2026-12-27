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
	// journalSearch bounds how long one request reads on while every row is hidden.
	journalSearch = 8 * time.Second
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
// offers no next page below an empty one, so pages whose rows are all hidden are read past, up to
// the end of the 30 days. If the time for that runs out, the answer is to try again, never an empty
// first page with more behind it.
// A row that can't be read is left out. If nothing else is there to show, that is an error, not
// an empty feed.
func (s *ChangesStore) Changes(ctx context.Context, call apix.Call, cursor string) (review.ChangesPage, error) {
	uid := call.Tenant()
	var page review.ChangesPage
	damaged := false
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) (err error) {
		page, damaged, err = s.firstShown(tx, uid, cursor)
		return err
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, docstore.ErrDeletionsUnread) || errors.Is(err, errSearchTooLong) {
		return review.ChangesPage{}, review.ChangesGateBusy()
	}
	if err == nil && damaged && cursor == "" && len(page.Changes) == 0 {
		return review.ChangesPage{}, review.MalformedProjection()
	}
	return page, err
}

// firstShown reads on from the cursor to the first page with a change to show. It also reports whether
// it left out a row that can't be read.
func (s *ChangesStore) firstShown(tx docstore.TenantReadTx, uid, cursor string) (page review.ChangesPage, damaged bool, err error) {
	started := s.clock.Now()
	showDream := sync.OnceValues(func() (bool, error) {
		var user map[string]any
		_, readErr := tx.Get(nil, &user)
		return readErr == nil && s.audience.eligible(uid, user), readErr
	})
	scan, err := journalScan(tx, uid, cursor, started.Add(-journalAge))
	for err == nil {
		var rows []docstore.ScanRow
		if rows, err = tx.ScanChildren(nil, scan); err != nil {
			break
		}
		var unread bool
		page, unread, err = s.journalPage(tx, uid, rows, showDream)
		damaged = damaged || unread
		if err != nil || len(page.Changes) > 0 || len(rows) <= journalSize {
			break
		}
		if s.clock.Now().Sub(started) > journalSearch {
			if cursor == "" || page.NextCursor == nil {
				err = errSearchTooLong
			}
			break // The app goes on from a later page, even an empty one.
		}
		scan, err = scan.AfterRow(rows[journalSize-1])
	}
	return page, damaged, err
}

// journalPage also reports whether it left out a row that can't be read.
func (s *ChangesStore) journalPage(tx docstore.TenantReadTx, uid string, rows []docstore.ScanRow, showDream func() (bool, error)) (page review.ChangesPage, damaged bool, err error) {
	decoded := make([]map[string]any, 0, journalSize)
	var last *string // The cursor behind these rows. What follows it is left out, so none is shown twice.
	for _, row := range rows[:min(journalSize, len(rows))] {
		fields, unread := s.decodeJournal(uid, row.Fields)
		id, named := asObject(fields["change"])["change_id"].(string)
		if unread != nil || named && !strings.HasSuffix(row.Path, "/"+journalDocument(id)) {
			damaged = true // Under another ID it can be neither undone nor continued from.
			continue
		}
		if named {
			last = &id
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
		page.NextCursor = last
	}
	return page, damaged || unread, err
}

var errSearchTooLong = errors.New("reviewstore: no change to show found in time")

// journalDocument is the document ID that every writer gives a change.
func journalDocument(change string) string {
	sum := sha256.Sum256([]byte(change))
	return hex.EncodeToString(sum[:])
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
	id := journalDocument(cursor)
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
// A named conversation without a row counts too, because deleting an import names none, and so does an
// import that came after the change: it can have the ID of the one that the change was made to.
func sourceDeleted(row map[string]any, from sources) bool {
	made, dated := row["created_at"].(time.Time)
	return slices.ContainsFunc(changeConversations(row), func(id string) bool {
		imported, again := from.imported[id]
		return from.deleted[id] || from.absent[id] || again && (!dated || imported.After(made))
	}) || slices.ContainsFunc(shownMemories(row), func(memory any) bool { return from.deleted.All(memoryConversations(memory)) })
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

// sources is what is known of the conversations that a page of changes came from.
type sources struct {
	deleted  docstore.DeletedSet
	absent   docstore.DeletedSet  // Neither a marker nor a row, and in no merged conversation.
	imported map[string]time.Time // When each stored import was written.
}

// conversationSources is DeletedConversations with the ones that carry the pre-pairing mark counted as
// deleted: a change must not show their words either. A conversation whose row was merged away is
// followed to the one that took over its words, and so is a named one without a row. others are the
// ones that only a task or a memory came from: those are still there themselves.
func conversationSources(tx docstore.TenantReadTx, named, others []string) (sources, error) {
	deleted, err := tx.DeletedConversations(slices.Concat(named, others))
	if err != nil {
		return sources{}, err
	}
	var stored, moved []string
	for id, marked := range deleted {
		if !marked {
			stored = append(stored, id)
		}
	}
	rows, err := tx.GetMasked("conversations", stored, append(playback.PairingReadFields(), "deleted", "imported"))
	if err != nil {
		return sources{}, errors.Join(docstore.ErrDeletionsUnread, err)
	}
	from := sources{deleted: deleted, imported: map[string]time.Time{}}
	for i, row := range rows {
		deleted[stored[i]] = playback.Quarantined(row.Fields)
		if !row.Exists && slices.Contains(named, stored[i]) || row.Fields["deleted"] == true {
			moved = append(moved, stored[i])
		} else if row.Fields["imported"] == true {
			from.imported[stored[i]] = row.CreateTime
		}
	}
	gone, missing, err := tx.GoneConversations(moved)
	if err != nil {
		return sources{}, errors.Join(docstore.ErrDeletionsUnread, err)
	}
	maps.Copy(deleted, gone)
	from.absent = missing
	deleted[earlyTask] = true
	return from, nil
}

func applied(row map[string]any) bool {
	phase, present := row["phase"]
	return !present || phase == "applied"
}

// visibleChanges keeps the applied changes that this reader may see and that show nothing of a deleted or marked conversation.
func visibleChanges(tx docstore.TenantReadTx, rows []map[string]any, showDream bool) ([]map[string]any, error) {
	var shown []map[string]any
	var named, others []string
	for _, row := range rows {
		if !applied(row) || !showDream && requiresAudience(row) {
			continue
		}
		shown = append(shown, row)
		named = append(named, changeConversations(row)...)
		for _, memory := range shownMemories(row) {
			others = append(others, memoryConversations(memory)...)
		}
	}
	tasks, err := taskConversations(tx, shown)
	if err != nil {
		return nil, err
	}
	from, err := conversationSources(tx, named, slices.AppendSeq(others, maps.Values(tasks)))
	if err != nil {
		return nil, err
	}
	if shown, err = withoutWithheld(tx, shown); err != nil {
		return nil, err
	}
	newest := sync.OnceValues(tx.NewestDeletion)
	begun := sync.OnceValues(func() (map[time.Time][]docstore.ScanRow, error) { return conversationsBegun(tx, shown) })
	var visible []map[string]any
	for _, row := range shown {
		hidden := sourceDeleted(row, from)
		if !hidden {
			if hidden, err = taskDeleted(row, tasks, from.deleted, newest); err != nil {
				return nil, err
			}
		}
		if hidden {
			continue
		}
		if err := dropUnnamedSpeech(row, from.deleted, newest, begun); err != nil {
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
