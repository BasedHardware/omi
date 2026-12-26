package devapistore

import (
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Store) point(ctx context.Context, call apix.Call, path ...string) (developer.Document, error) {
	var result developer.Document
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		result = nil
		_, getErr := tx.Get(path, &result)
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
	if _, ok := profile["profile_text"].(string); !ok && profile["profile_text"] != nil {
		return nil, &apix.Error{Status: 500, Reason: developer.ReasonUnavailable, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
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
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		people = []developer.Document{}
		scan := docstore.GroupScan{Collection: "people", Limit: 500,
			Fields: []string{"id", "name", "created_at", "speech_sample_transcripts", "is_dismissed"}}
		return pages(tx, scan, 0, func(rows []docstore.ScanRow) bool {
			for _, row := range rows {
				if row.Fields["is_dismissed"] == true {
					continue
				}
				samples := []any{}
				if stored, ok := row.Fields["speech_sample_transcripts"].([]any); ok {
					samples = append(samples, stored[:min(5, len(stored))]...)
				}
				name, exists := row.Fields["name"]
				if !exists {
					name = ""
				}
				people = append(people, developer.Document{
					"id": rowID(row.Path), "name": name, "created_at": row.Fields["created_at"],
					"speech_sample_transcripts": samples,
				})
			}
			return false
		})
	})
	return people, err
}

func pages(tx docstore.TenantReadTx, scan docstore.GroupScan, budget int, accept func([]docstore.ScanRow) bool) error {
	for {
		if budget > 0 {
			scan.Limit = min(scan.Limit, budget)
		}
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return err
		}
		if accept(rows) || len(rows) < scan.Limit {
			return nil
		}
		if budget > 0 {
			budget -= len(rows)
			if budget == 0 {
				return recapUnavailable()
			}
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return err
		}
	}
}

// Summary reads one stored daily recap. A recap that names a deleted conversation is
// answered as missing, as get_daily_summary does (daily_summaries.py:147-172), which checks
// the markers before it validates the recap.
func (s *Store) Summary(ctx context.Context, call apix.Call, id string) (developer.Document, error) {
	var row developer.Document
	var gone bool
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		row, gone = nil, false
		// Only the recap's own id may be an invalid path, which Python reads as missing.
		if _, err := tx.Get([]string{"daily_summaries", id}, &row); err != nil || len(row) == 0 || hiddenSummary(row) {
			if errors.Is(err, docstore.ErrPath) {
				row, err = nil, nil
			}
			return err
		}
		deleted, err := recapMarkers(tx, recapSources(row), nil)
		gone = len(deleted) > 0
		return err
	})
	if err != nil {
		return nil, err
	}
	if len(row) == 0 || hiddenSummary(row) || gone {
		return nil, &apix.Error{Status: 404, Reason: developer.ReasonMissing, Detail: "Daily summary not found"}
	}
	projected, valid := summary(row)
	if !valid {
		return nil, recapUnavailable()
	}
	return projected, nil
}

// Summaries is get_daily_summaries with read_daily_summary_page's filter
// (daily_summaries.py:200-270, daily_summary_validation.py:73-110): hidden and unreadable
// recaps are dropped as they stream, readable ones wait in batches no larger than the rows
// the page still needs, at most 25, and each batch's deletion markers are read before the
// returned-row offset and limit apply. The scan and the marker reads share one document budget.
func (s *Store) Summaries(ctx context.Context, call apix.Call, q developer.SummaryQuery) ([]developer.Document, error) {
	var out []developer.Document
	var invalid int
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		out = make([]developer.Document, 0, q.Limit)
		skipped, left := 0, s.listBudget
		invalid = 0
		var pending, raw []developer.Document
		flush := func() error {
			var ids []string
			for _, row := range raw {
				ids = append(ids, recapSources(row)...)
			}
			deleted, err := recapMarkers(tx, ids, &left)
			if err != nil {
				return err
			}
			for i, value := range pending {
				switch {
				case slices.ContainsFunc(recapSources(raw[i]), func(id string) bool { return deleted[id] }):
				case skipped < q.Offset:
					skipped++
				case len(out) < q.Limit:
					out = append(out, value)
				}
			}
			pending, raw = pending[:0], raw[:0]
			return nil
		}
		scan := docstore.GroupScan{
			Collection: "daily_summaries", Limit: min(500, q.Limit+min(q.Offset, 499)), FullDocument: true,
			Orders: []docstore.ScanOrder{{Field: "date", Descending: true}}, DocumentIDDescending: true,
		}
		scan.Filters = dateFilters("date", q.Start, q.End)
		size := scan.Limit
		for {
			scan.Limit = min(size, left+1)
			rows, err := tx.ScanChildren(nil, scan)
			if err != nil {
				return err
			}
			for _, row := range rows {
				if left--; left < 0 {
					return recapUnavailable()
				}
				if hiddenSummary(row.Fields) {
					continue
				}
				value, ok := summary(row.Fields)
				if !ok {
					invalid++
					continue
				}
				pending, raw = append(pending, value), append(raw, row.Fields)
				if len(pending) >= min(25, q.Offset-skipped+q.Limit-len(out)) {
					if err := flush(); err != nil {
						return err
					}
					if len(out) >= q.Limit {
						return nil
					}
				}
			}
			if len(rows) < scan.Limit {
				break
			}
			if scan, err = scan.AfterRow(rows[len(rows)-1]); err != nil {
				return err
			}
		}
		if len(pending) > 0 {
			return flush()
		}
		return nil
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

// hiddenSummary is _is_hidden_daily_summary (backend/database/daily_summaries.py:56-57), whose
// quarantine test also reads home_hidden_reason (models/pre_pairing_quarantine.py:25-30).
func hiddenSummary(row developer.Document) bool {
	return row["hidden"] == true || row["pre_pairing_quarantined"] == true ||
		row["home_hidden_reason"] == "pre_account_untrusted_capture"
}

func objectField(doc developer.Document, field string) developer.Document {
	if value, ok := doc[field].(map[string]any); ok {
		return value
	}
	return nil
}
