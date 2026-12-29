package memorystore

import (
	"context"
	"crypto/hmac"
	"encoding/base64"
	"encoding/json"
	"errors"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// History uses the universal memory cursor key with a distinct history envelope.
type History struct {
	Docs          *docstore.Store
	Clock         clock.Clock
	Cursors       MCPCursors
	ReviewArchive bool
	ReadBudget    time.Duration
	MaxDocuments  int
}

// LedgerHistory reads one canonical window and its conversation markers in one snapshot.
func (h History) LedgerHistory(ctx context.Context, c apix.Call, q memories.HistoryQuery) (memories.HistoryPage, error) {
	uid := c.Tenant()
	var page memories.HistoryPage
	after, err := h.historyPosition(uid, q.Cursor)
	if err != nil {
		return page, err
	}
	deadline := h.Clock.Now().Add(h.ReadBudget)
	err = h.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var e error
		page, e = h.historyPage(tx, uid, q, after, deadline)
		return e
	})
	if err != nil && !errors.Is(err, docstore.ErrOwnerDeleting) && !errors.Is(err, context.Canceled) {
		if e, ok := errors.AsType[*apix.Error](err); ok {
			return page, e
		}
		return page, historyUnavailable("Ledger history unavailable")
	}
	return page, err
}

func historyUnavailable(message string) error {
	return &apix.Error{Status: 503, Reason: memories.HistoryFailure, Detail: message}
}

func (h History) historyPage(tx docstore.TenantReadTx, uid string, q memories.HistoryQuery, after memoryPoint, deadline time.Time) (memories.HistoryPage, error) {
	page := memories.HistoryPage{Rows: []productRow{}}
	if deadline.Sub(h.Clock.Now()) <= 50*time.Millisecond {
		page.Truncated = true
		return page, nil
	}
	remaining := h.MaxDocuments
	scan := docstore.GroupScan{Collection: "memory_items", Orders: []docstore.ScanOrder{{Field: "updated_at", Descending: true}}, FullDocument: true, Limit: min(500, remaining) + 1}
	rows, err := tx.ScanChildren(nil, memoryAfter(scan, uid, after))
	if err != nil {
		return page, historyUnavailable("Canonical memory unavailable")
	}
	var admitted []fields
	var last memoryPoint
	for i, r := range rows {
		remaining--
		if remaining < 0 || !h.Clock.Now().Before(deadline) {
			page.Truncated = true
			break
		}
		source, ok := decodeReviewSource(r.Fields)
		if !ok || source.owner != uid || source.id != path.Base(r.Path) {
			return page, historyUnavailable("Canonical memory unavailable")
		}
		if i == 500 {
			page.Truncated = true
			break
		}
		if !historyPromotion(fields(r.Fields).object("promotion")) {
			return page, historyUnavailable("Canonical memory unavailable")
		}
		last = historyPoint(r.Fields)
		if historyEligible(r.Fields) {
			admitted = append(admitted, r.Fields)
		}
	}
	visible := admitted[min(q.Offset, len(admitted)):]
	if len(visible) > q.Limit {
		visible = visible[:q.Limit]
		last = historyPoint(visible[len(visible)-1])
		page.Truncated = true
	}
	if page.Truncated && last.ID != "" && h.Cursors.Key != "" {
		page.Cursor, err = h.historyCursor(uid, last)
		if err != nil {
			return page, err
		}
	}
	return h.historyRows(tx, page, visible, remaining, deadline)
}

func historyPoint(f fields) memoryPoint {
	stamp, _ := date(f["updated_at"])
	return memoryPoint{Stamp: stamp, ID: f.text("memory_id")}
}

func (h History) historyRows(tx docstore.TenantReadTx, page memories.HistoryPage, rows []fields, remaining int, deadline time.Time) (memories.HistoryPage, error) {
	var ids []string
	links := make([][]string, len(rows))
	for i, f := range rows {
		row, refs := historyRow(f, h.ReviewArchive)
		links[i] = refs
		ids = append(ids, refs...)
		page.Rows = append(page.Rows, row)
	}
	if len(ids) > 0 {
		slices.Sort(ids)
		ids = slices.Compact(ids)
		if len(ids) > remaining || deadline.Sub(h.Clock.Now()) <= 50*time.Millisecond {
			return page, historyUnavailable("Ledger history unavailable")
		}
	}
	deleted, err := tx.DeletedConversations(ids)
	if err != nil {
		return page, err
	}
	kept := page.Rows[:0]
	for i, row := range page.Rows {
		if !slices.ContainsFunc(links[i], func(id string) bool { return deleted[id] }) {
			kept = append(kept, row)
		}
	}
	page.Rows = kept
	return page, nil
}

func historyEligible(f fields) bool {
	if f["ledger_schema_version"] != "knowledge_ledger.v1" || f["processing_state"] != "processed" ||
		f["status"] == "hidden" || f["status"] == "tombstoned" || f["source_state"] == "tombstoned" || f["source_state"] == "purged" {
		return false
	}
	if restrictedLabels(f) {
		return false
	}
	promotion := f.object("promotion")
	if promotion.flag("is_locked") {
		return false
	}
	if !f.flag("intent_backed") {
		return f["write_reason"] == "legacy_migration"
	}
	return promotion["user_review"] == false || f["valid_to"] != nil || f["superseded_by"] != nil
}

func (h History) historyCursor(uid string, p memoryPoint) (string, error) {
	claims := productRow{"v": 1, "uid": uid, "updated_at": historyTime(p.Stamp), "memory_id": p.ID, "expires_at": h.Clock.Now().Add(h.Cursors.TTL).Unix()}
	raw, err := mcpoauth.CursorJSON(claims)
	if err != nil {
		return "", err
	}
	segment := base64.RawURLEncoding.EncodeToString(raw)
	return "umh." + segment + "." + base64.RawURLEncoding.EncodeToString(h.Cursors.sign([]byte(segment))), nil
}

func (h History) historyPosition(uid, token string) (memoryPoint, error) {
	invalid := func(reason string) (memoryPoint, error) {
		return memoryPoint{}, &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "invalid_or_stale_cursor:" + reason}
	}
	if token == "" {
		return memoryPoint{}, nil
	}
	if h.Cursors.Key == "" {
		return invalid("missing_secret")
	}
	parts := strings.Split(token, ".")
	if len(parts) != 3 || parts[0] != "umh" || strings.IndexFunc(token, func(r rune) bool { return r > 127 }) >= 0 {
		return invalid("malformed_cursor")
	}
	sig := base64.RawURLEncoding.EncodeToString(h.Cursors.sign([]byte(parts[1])))
	if !hmac.Equal([]byte(sig), []byte(parts[2])) {
		return invalid("invalid_signature")
	}
	raw, err := base64.RawURLEncoding.DecodeString(parts[1])
	var p struct {
		Version int       `json:"v"`
		UID     string    `json:"uid"`
		ID      string    `json:"memory_id"`
		Expires int64     `json:"expires_at"`
		Stamp   time.Time `json:"updated_at"`
	}
	if err != nil || json.Unmarshal(raw, &p) != nil || p.Version != 1 || p.UID != uid || p.Expires < h.Clock.Now().Unix() || p.Stamp.IsZero() || strings.TrimSpace(p.ID) == "" || strings.Contains(p.ID, "/") {
		return invalid("malformed_cursor")
	}
	return memoryPoint{ID: p.ID, Stamp: p.Stamp}, nil
}

func restrictedLabels(f fields) bool {
	labels, ok := f["sensitivity_labels"].([]any)
	if !ok {
		return true
	}
	for _, v := range labels {
		s, ok := v.(string)
		if !ok {
			return true
		}
		switch strings.ToLower(strings.TrimSpace(s)) {
		case "credential", "secret", "financial", "health", "intimate", "minor", "minors", "workplace_confidential", "identity_authentication":
			return true
		}
	}
	return false
}
