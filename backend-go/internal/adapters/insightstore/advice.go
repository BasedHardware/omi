package insightstore

import (
	"context"
	"errors"
	"maps"
	"math"

	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func adviceFields() []string {
	return []string{
		"id", "content", "category", "reasoning", "source_app", "confidence", "context_summary",
		"current_activity", "created_at", "updated_at", "is_read", "is_dismissed",
	}
}

// CreateAdvice persists a new advice item.
func (s *Store) CreateAdvice(ctx context.Context, call apix.Call, draft insights.AdviceDraft) (insights.Advice, error) {
	id, now := s.id(), s.clock.Now().UTC().Truncate(time.Microsecond)
	data := map[string]any{
		"id": id, "content": draft.Content, "category": draft.Category, "reasoning": draft.Reasoning,
		"source_app": draft.SourceApp, "confidence": draft.Confidence, "context_summary": draft.ContextSummary,
		"current_activity": draft.CurrentActivity, "created_at": now, "updated_at": now,
		"is_read": false, "is_dismissed": false,
	}
	ref, err := child(call.Tenant(), "advice", id)
	if err == nil {
		err = s.docs.Fenced(ctx, call, call.Tenant(), func(tx *docstore.Tx) error { return tx.Create(ref, data) })
	}
	if err != nil {
		return insights.Advice{}, storageFailure(err, "Failed to create advice")
	}
	return insights.Advice{
		ID: id, Content: draft.Content, Category: draft.Category, Reasoning: draft.Reasoning,
		SourceApp: draft.SourceApp, Confidence: draft.Confidence, ContextSummary: draft.ContextSummary,
		CurrentActivity: draft.CurrentActivity, CreatedAt: adviceTime(now), UpdatedAt: adviceTime(now),
	}, nil
}

// ListAdvice reads a page under the deletion fence.
func (s *Store) ListAdvice(ctx context.Context, call apix.Call, req insights.AdviceQuery) ([]insights.Advice, error) {
	scan := docstore.GroupScan{
		Collection: "advice", Fields: adviceFields(), DocumentIDDescending: true,
		Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}},
	}
	if req.Category != "" {
		scan.Filters = append(scan.Filters, equal("category", req.Category))
	}
	if !req.IncludeDismissed {
		scan.Filters = append(scan.Filters, equal("is_dismissed", false))
	}
	var result []insights.Advice
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		rows, scanErr := advicePage(tx, scan, req)
		if scanErr != nil {
			return scanErr
		}
		result = make([]insights.Advice, 0, len(rows))
		for _, row := range rows {
			if item, ok := parseAdvice(rowID(row.Path), row.Fields); ok {
				result = append(result, item)
			}
		}
		return nil
	})
	if _, ok := errors.AsType[*apix.Error](err); ok {
		return nil, err
	}
	return result, storageFailure(err, "Failed to load advice")
}

func advicePage(tx docstore.TenantReadTx, scan docstore.GroupScan, req insights.AdviceQuery) ([]docstore.ScanRow, error) {
	result := make([]docstore.ScanRow, 0, req.Limit)
	scan.Offset = min(req.Offset, batchSize)
	skip := req.Offset - scan.Offset
	budget := maxScanRows - scan.Offset
	for len(result) < req.Limit {
		if budget == 0 {
			return nil, insights.Refuse(503, insights.Unavailable, "Failed to load advice")
		}
		scan.Limit = min(batchSize, budget, min(skip, batchSize)+req.Limit-len(result))
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, err
		}
		budget -= len(rows)
		used := min(skip, len(rows))
		skip -= used
		result = append(result, rows[used:]...)
		if len(rows) < scan.Limit {
			break
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return nil, err
		}
	}
	return result, nil
}

// PatchAdvice updates the supplied flags on one item.
func (s *Store) PatchAdvice(ctx context.Context, call apix.Call, req insights.AdvicePatch) (insights.Advice, error) {
	var result insights.Advice
	ref, err := child(call.Tenant(), "advice", req.ID)
	if err != nil {
		return result, missingAdvice()
	}
	fields := map[string]any{"updated_at": s.clock.Now().UTC().Truncate(time.Microsecond)}
	if req.IsRead != nil {
		fields["is_read"] = *req.IsRead
	}
	if req.IsDismissed != nil {
		fields["is_dismissed"] = *req.IsDismissed
	}
	var valid bool
	err = s.docs.Fenced(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		var data map[string]any
		exists, readErr := tx.Get(ref, &data)
		valid = false
		if readErr != nil || !exists {
			return readErr
		}
		maps.Copy(data, fields)
		result, valid = parseAdvice(req.ID, data)
		return tx.Update(ref, fields)
	})
	if err != nil {
		return result, storageFailure(err, "Failed to update advice")
	}
	if !valid {
		return result, missingAdvice()
	}
	return result, nil
}

// DeleteAdvice deletes an existing item and reports missing items.
func (s *Store) DeleteAdvice(ctx context.Context, call apix.Call, id string) (insights.Status, error) {
	ref, err := child(call.Tenant(), "advice", id)
	if err != nil {
		return insights.Status{}, missingAdvice()
	}
	var exists bool
	err = s.docs.Fenced(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		var data map[string]any
		var readErr error
		exists, readErr = tx.Get(ref, &data)
		if readErr != nil || !exists {
			return readErr
		}
		return tx.Delete(ref)
	})
	switch {
	case err != nil:
		return insights.Status{}, storageFailure(err, "Failed to delete advice")
	case !exists:
		return insights.Status{}, missingAdvice()
	default:
		return insights.Status{Status: "ok"}, nil
	}
}

// MarkAdviceRead marks explicitly unread items in committed batches.
func (s *Store) MarkAdviceRead(ctx context.Context, call apix.Call, _ struct{}) (insights.Status, error) {
	const detail = "Failed to mark advice as read"
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return insights.Status{}, storageFailure(err, detail)
	}
	scan := docstore.GroupScan{
		Collection: "advice", Fields: []string{"is_read"},
		Filters: []docstore.Filter{equal("is_read", false)}, Limit: batchSize,
	}
	total := 0
	for {
		count := 0
		now := s.clock.Now().UTC().Truncate(time.Microsecond)
		err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
			rows, scanErr := tx.ScanChildren(parent, scan)
			if scanErr != nil {
				return scanErr
			}
			for _, row := range rows {
				ref, refErr := child(owner, scan.Collection, rowID(row.Path))
				if refErr != nil {
					return refErr
				}
				if updateErr := tx.Update(ref, map[string]any{"is_read": true, "updated_at": now}); updateErr != nil {
					return updateErr
				}
			}
			count = len(rows)
			return nil
		})
		if err != nil {
			return insights.Status{}, storageFailure(err, detail)
		}
		total += count
		if count < scan.Limit {
			return insights.Status{Status: "marked " + strconv.Itoa(total) + " as read"}, nil
		}
	}
}

func missingAdvice() *apix.Error { return insights.Refuse(404, insights.Missing, "Advice not found") }

func parseAdvice(id string, data map[string]any) (insights.Advice, bool) {
	var a insights.Advice
	// read_boundary._payload_for uses setdefault, including for malformed IDs.
	if stored, exists := data["id"]; exists {
		var ok bool
		id, ok = stored.(string)
		if !ok {
			return a, false
		}
	}
	a.ID = id
	content, contentOK := data["content"].(string)
	category, categoryOK := data["category"].(string)
	a.Content, a.Category = content, category
	created, createdOK := storedTime(data["created_at"])
	updated, updatedOK := storedTime(data["updated_at"])
	if !contentOK || !categoryOK || !createdOK || !updatedOK {
		return a, false
	}
	a.CreatedAt, a.UpdatedAt = created, updated
	for _, field := range []struct {
		name string
		dst  **string
	}{{"reasoning", &a.Reasoning}, {"source_app", &a.SourceApp},
		{"context_summary", &a.ContextSummary}, {"current_activity", &a.CurrentActivity}} {
		if data[field.name] == nil {
			continue
		}
		v, ok := data[field.name].(string)
		if !ok {
			return a, false
		}
		*field.dst = &v
	}
	a.Confidence = 0.5
	if value, exists := data["confidence"]; exists {
		var ok bool
		a.Confidence, ok = storedConfidence(value)
		if !ok || !(a.Confidence >= 0 && a.Confidence <= 1) {
			return a, false
		}
	}
	var readOK, dismissedOK bool
	a.IsRead, readOK = storedBool(data, "is_read")
	a.IsDismissed, dismissedOK = storedBool(data, "is_dismissed")
	return a, readOK && dismissedOK
}

func storedBool(data map[string]any, name string) (bool, bool) {
	value, exists := data[name]
	if !exists {
		return false, true
	}
	switch v := value.(type) {
	case bool:
		return v, true
	case int64:
		return v == 1, v == 0 || v == 1
	case float64:
		return v == 1, v == 0 || v == 1
	case string:
		switch strings.ToLower(v) {
		case "1", "true", "t", "on", "yes", "y":
			return true, true
		case "0", "false", "f", "off", "no", "n":
			return false, true
		}
	}
	return false, false
}

func storedConfidence(raw any) (float64, bool) {
	switch v := raw.(type) {
	case float64:
		return v, true
	case int64:
		return float64(v), true
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	case string:
		n, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
		return n, err == nil
	default:
		return 0, false
	}
}

func storedTime(raw any) (string, bool) {
	switch v := raw.(type) {
	case time.Time:
		return adviceTime(v.UTC()), true
	case string:
		if stamp, err := time.Parse(time.RFC3339Nano, v); err == nil {
			return adviceTime(stamp), true
		}
		// Pydantic preserves the absence of a zone on legacy dates and datetimes.
		for _, layout := range []string{"2006-01-02T15:04:05", "2006-01-02 15:04:05", time.DateOnly} {
			if stamp, err := time.Parse(layout, v); err == nil {
				return strings.TrimSuffix(adviceTime(stamp), "Z"), true
			}
		}
	case int64:
		return storedTime(float64(v))
	case float64:
		if math.Abs(v) > 2e10 {
			v /= 1000
		}
		if v >= -62135596800 && v < 253402300800 {
			sec, fraction := math.Modf(v)
			return adviceTime(time.Unix(int64(sec), int64(math.Round(fraction*1e6))*1000).UTC()), true
		}
	}
	return "", false
}

func adviceTime(t time.Time) string {
	format := "2006-01-02T15:04:05"
	if t.Nanosecond()/1000 != 0 {
		format += ".000000"
	}
	return t.Format(format + "Z07:00")
}
