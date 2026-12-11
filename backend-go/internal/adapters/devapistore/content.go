package devapistore

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Store) ownerRead(ctx context.Context, call apix.Call, read func(*docstore.Tx, docstore.Ref) error) error {
	owner, err := docstore.Doc("users", call.Tenant())
	if err != nil {
		return err
	}
	return s.docs.FencedRead(ctx, call, call.Tenant(), func(tx *docstore.Tx) error { return read(tx, owner) })
}

func (s *Store) point(ctx context.Context, call apix.Call, path ...string) (developer.Document, error) {
	ref, err := docstore.Doc("users", call.Tenant(), path...)
	if err != nil {
		return nil, err
	}
	var result developer.Document
	err = s.ownerRead(ctx, call, func(tx *docstore.Tx, _ docstore.Ref) error {
		result = nil
		_, getErr := tx.Get(ref, &result)
		return getErr
	})
	return result, err
}

// Profile returns the released user-profile projection.
func (s *Store) Profile(ctx context.Context, call apix.Call) (developer.Document, error) {
	user, err := s.point(ctx, call)
	if err != nil {
		return nil, err
	}
	profile := objectField(user, "ai_user_profile")
	if textField(profile, "profile_text") == "" {
		return developer.Document{"profile": nil, "message": "No profile has been generated for this user yet."}, nil
	}
	return developer.Document{
		"profile_text": profile["profile_text"], "generated_at": profile["generated_at"], "data_sources_used": profile["data_sources_used"],
	}, nil
}

// People lists visible profiles without audio links or embeddings.
func (s *Store) People(ctx context.Context, call apix.Call) ([]developer.Document, error) {
	var people []developer.Document
	err := s.ownerRead(ctx, call, func(tx *docstore.Tx, owner docstore.Ref) error {
		people = []developer.Document{}
		scan := docstore.GroupScan{Collection: "people", Limit: 500,
			Fields: []string{"id", "name", "created_at", "speech_sample_transcripts", "is_dismissed"}}
		return pages(tx, owner, scan, func(rows []docstore.ScanRow) bool {
			for _, row := range rows {
				if row.Fields["is_dismissed"] == true {
					continue
				}
				samples := []any{}
				if stored, ok := row.Fields["speech_sample_transcripts"].([]any); ok {
					samples = append(samples, stored[:min(5, len(stored))]...)
				}
				people = append(people, developer.Document{
					"id": rowID(row.Path), "name": textField(row.Fields, "name"), "created_at": row.Fields["created_at"],
					"speech_sample_transcripts": samples,
				})
			}
			return false
		})
	})
	return people, err
}

func pages(tx *docstore.Tx, owner docstore.Ref, scan docstore.GroupScan, accept func([]docstore.ScanRow) bool) error {
	for {
		rows, err := tx.ScanChildren(owner, scan)
		if err != nil {
			return err
		}
		if accept(rows) || len(rows) < scan.Limit {
			return nil
		}
		row := rows[len(rows)-1]
		scan.AfterPath = row.Path
		scan.After = make([]any, len(scan.Orders))
		for i, order := range scan.Orders {
			scan.After[i] = row.Fields[order.Field]
		}
	}
}

// Summary reads one stored daily recap.
func (s *Store) Summary(ctx context.Context, call apix.Call, id string) (developer.Document, error) {
	row, err := s.point(ctx, call, "daily_summaries", id)
	if err != nil && !errors.Is(err, docstore.ErrPath) {
		return nil, err
	}
	if len(row) == 0 {
		return nil, &apix.Error{Status: 404, Reason: developer.ReasonMissing, Detail: "Daily summary not found"}
	}
	projected, valid := summary(row)
	if !valid {
		return nil, recapUnavailable()
	}
	return projected, nil
}

// Summaries filters unreadable recaps before applying the returned-item page window.
func (s *Store) Summaries(ctx context.Context, call apix.Call, q developer.SummaryQuery) ([]developer.Document, error) {
	var out []developer.Document
	var invalid int
	err := s.ownerRead(ctx, call, func(tx *docstore.Tx, owner docstore.Ref) error {
		out = make([]developer.Document, 0, q.Limit)
		skipped, scanned := 0, 0
		invalid = 0
		scan := docstore.GroupScan{
			Collection: "daily_summaries", Limit: min(500, q.Limit+min(q.Offset, 499)), FullDocument: true,
			Orders: []docstore.ScanOrder{{Field: "date", Descending: true}}, DocumentIDDescending: true,
		}
		scan.Filters = dateFilters("date", q.Start, q.End)
		err := pages(tx, owner, scan, func(rows []docstore.ScanRow) bool {
			scanned += len(rows)
			for _, row := range rows {
				if value, ok := summary(row.Fields); !ok {
					invalid++
				} else if skipped < q.Offset {
					skipped++
				} else {
					out = append(out, value)
					if len(out) == q.Limit {
						return true
					}
				}
			}
			return scanned >= 1000
		})
		if len(out) < q.Limit && scanned >= 1000 {
			return recapUnavailable()
		}
		return err
	})
	if err == nil && invalid > 0 && len(out) == 0 && q.Offset == 0 {
		err = recapUnavailable()
	}
	return out, err
}

func dateFilters(field, start, end string) []docstore.Filter {
	var filters []docstore.Filter
	if start != "" {
		filters = append(filters, docstore.Filter{Field: field, Operator: ">=", Value: start})
	}
	if end != "" {
		filters = append(filters, docstore.Filter{Field: field, Operator: "<=", Value: end})
	}
	return filters
}

func recapUnavailable() *apix.Error {
	return &apix.Error{Status: 503, Reason: developer.ReasonUnavailable, Detail: "Daily recap data is temporarily unavailable"}
}

func summary(row developer.Document) (developer.Document, bool) {
	out := maps.Clone(row)
	for _, key := range []string{"id", "date", "headline", "overview", "day_emoji"} {
		value, ok := row[key].(string)
		if row[key] != nil && !ok {
			return nil, false
		}
		out[key] = nil
		if ok {
			out[key] = value
		}
	}
	for _, key := range []string{"created_at", "window_start", "window_end"} {
		out[key] = timestamp(row[key])
		if row[key] != nil && timestamp(row[key]) == nil {
			return nil, false
		}
	}
	for _, key := range []string{"highlights", "action_items", "unresolved_questions", "decisions_made",
		"knowledge_nuggets", "memories_learned", "locations", "conversation_refs"} {
		list, ok := row[key].([]any)
		if row[key] != nil && (!ok || slices.ContainsFunc(list, invalidSummaryItem)) {
			return nil, false
		}
		out[key] = list
	}
	if _, present := out["stats"]; !present {
		out["stats"] = nil
	}
	if _, present := row["memories_learned"]; !present {
		out["memories_learned"] = []any{}
	}
	_, err := json.Marshal(out)
	return out, err == nil
}

func invalidSummaryItem(item any) bool {
	_, ok := item.(map[string]any)
	return !ok
}

func objectField(doc developer.Document, field string) developer.Document {
	if value, ok := doc[field].(map[string]any); ok {
		return value
	}
	return nil
}
