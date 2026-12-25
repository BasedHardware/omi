package reviewstore

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"slices"
	"strings"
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

// Changes reads, filters and projects one page without writing the journal.
func (s *ChangesStore) Changes(ctx context.Context, call apix.Call, cursor string) (review.ChangesPage, error) {
	uid := call.Tenant()
	var page review.ChangesPage
	since := s.clock.Now().Add(-journalAge)
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		rows, scanErr := journalRows(tx, uid, cursor, since)
		if scanErr != nil {
			return scanErr
		}
		decoded := make([]map[string]any, 0, len(rows))
		for _, row := range rows {
			fields, decodeErr := s.decodeJournal(uid, row.Fields)
			if decodeErr != nil {
				return decodeErr
			}
			decoded = append(decoded, fields)
		}
		showDream := false
		if slices.ContainsFunc(decoded[:min(len(decoded), journalSize)], requiresAudience) {
			var user map[string]any
			if _, readErr := tx.Get(nil, &user); readErr != nil {
				return readErr
			}
			showDream = s.audience.eligible(uid, user)
		}
		var projectionErr error
		page, projectionErr = projectChanges(tx, decoded, showDream)
		return projectionErr
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return review.ChangesPage{}, review.ChangesGateBusy()
	}
	return page, err
}

func journalRows(tx docstore.TenantReadTx, uid, cursor string, since time.Time) ([]docstore.ScanRow, error) {
	scan := docstore.GroupScan{
		Collection: "review_changes", Limit: journalSize + 1, FullDocument: true, DocumentIDDescending: true,
		Orders:  []docstore.ScanOrder{{Field: "created_at", Descending: true}},
		Filters: []docstore.Filter{{Field: "created_at", Operator: ">=", Value: since}},
	}
	if cursor != "" {
		after, err := journalCursor(tx, uid, cursor, since)
		if err != nil {
			return nil, err
		}
		scan.After, scan.AfterPath = []any{after.created}, after.path
	}
	return tx.ScanChildren(nil, scan)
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

// changeConversations lists the conversations a row names: in its refs, its edits and its
// transcript correction. The row quotes them, so one deleted conversation hides the row.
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
	return slices.DeleteFunc(ids, func(id string) bool { return id == "" })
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
	}
	deleted, err := tx.DeletedConversations(sources)
	if err != nil {
		return review.ChangesPage{}, err
	}
	for _, row := range shown {
		if slices.ContainsFunc(changeConversations(row), func(id string) bool { return deleted[id] }) {
			continue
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
