package reviewstore

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
func (s *ChangesStore) Changes(ctx context.Context, call apix.Call, cursor string) (review.ChangesPage, error) {
	uid := call.Tenant()
	var page review.ChangesPage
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
				page, readErr = s.journalPage(tx, uid, rows, showDream)
			}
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
	return page, err
}

func (s *ChangesStore) journalPage(tx docstore.TenantReadTx, uid string, rows []docstore.ScanRow, showDream func() (bool, error)) (review.ChangesPage, error) {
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
	return projectChanges(tx, decoded, show)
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

// dropUnnamedSpeech leaves the quoted speech, its conversation's title and date, and the reason
// that explains it out of the answer when the change does not name that conversation and one was
// deleted since, because it can be the same one. newest reads the latest deletion marker.
func dropUnnamedSpeech(row map[string]any, checked docstore.DeletedSet, newest func() ([]docstore.ScanRow, error)) error {
	change := asObject(row["change"])
	if change["context"] == nil || checked.Names(changeConversations(row)) {
		return nil
	}
	markers, err := newest()
	if err != nil || len(markers) == 0 {
		return err
	}
	deleted, known := markers[0].Fields["deleted_at"].(time.Time)
	created, dated := row["created_at"].(time.Time)
	if known && dated && deleted.Before(created.Add(-cleanupLead)) {
		return nil
	}
	delete(change, "context")
	delete(change, "reason")
	return nil
}

func projectChanges(tx docstore.TenantReadTx, rows []map[string]any, showDream bool) (review.ChangesPage, error) {
	page := review.ChangesPage{Changes: make([]review.Change, 0, min(journalSize, len(rows)))}
	var shown []map[string]any
	var sources []string
	for _, row := range rows[:min(journalSize, len(rows))] {
		phase, present := row["phase"]
		if present && phase != "applied" {
			continue
		}
		if !showDream && requiresAudience(row) {
			continue
		}
		shown = append(shown, row)
		sources = append(sources, changeConversations(row)...)
		for _, memory := range shownMemories(row) {
			sources = append(sources, memoryConversations(memory)...)
		}
	}
	deleted, err := tx.DeletedConversations(sources)
	if err != nil {
		return review.ChangesPage{}, err
	}
	newest := sync.OnceValues(tx.NewestDeletion)
	for _, row := range shown {
		if sourceDeleted(row, deleted) {
			continue
		}
		if err := dropUnnamedSpeech(row, deleted, newest); err != nil {
			return review.ChangesPage{}, err
		}
		change, err := projectChange(row)
		if err != nil {
			return review.ChangesPage{}, err
		}
		page.Changes = append(page.Changes, change)
	}
	if len(rows) > journalSize {
		cursor, ok := asObject(rows[journalSize-1]["change"])["change_id"].(string)
		if !ok {
			return review.ChangesPage{}, review.MalformedProjection()
		}
		page.NextCursor = &cursor
	}
	return page, nil
}
