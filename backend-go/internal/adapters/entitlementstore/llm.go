package entitlementstore

import (
	"context"
	"errors"
	"math"
	"net/http"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

var errUsage = errors.New("entitlements: malformed usage")

// UsageStore reads the owner’s LLM and hourly usage.
type UsageStore struct{ docs *docstore.Store }

// NewUsage binds usage reads to a fenced document store.
func NewUsage(docs *docstore.Store) *UsageStore { return &UsageStore{docs: docs} }

const pageSize = 500

func scan(tx *docstore.Tx, owner docstore.Ref, query docstore.GroupScan, visit func(docstore.ScanRow) error) error {
	query.Limit = pageSize
	for {
		rows, err := tx.ScanChildren(owner, query)
		if err != nil {
			return err
		}
		for _, row := range rows {
			if err := visit(row); err != nil {
				return err
			}
		}
		if len(rows) < pageSize {
			return nil
		}
		query.AfterPath = rows[len(rows)-1].Path
	}
}

// Summary aggregates features from the inclusive document-key cutoff.
func (s *UsageStore) Summary(ctx context.Context, call apix.Call, cutoff string) (entitlements.Summary, error) {
	tenant := call.Tenant()
	var summary entitlements.Summary
	err := read(ctx, s.docs, call, func(tx *docstore.Tx, owner docstore.Ref) error {
		summary = entitlements.Summary{Tokens: make(map[string]entitlements.Tokens)}
		base := "users/" + tenant + "/llm_usage/"
		group := docstore.GroupScan{Collection: "llm_usage", Fields: []string{"__name__"}, AfterPath: base + cutoff}
		add := func(id string) error {
			ref, err := docstore.Doc("users", tenant, "llm_usage", id)
			if err != nil {
				return err
			}
			var fields map[string]any
			if _, err := tx.Get(ref, &fields); err != nil {
				return err
			}
			return addFeatures(&summary, fields)
		}
		if err := add(cutoff); err != nil {
			return err
		}
		return scan(tx, owner, group, func(row docstore.ScanRow) error {
			return add(strings.TrimPrefix(row.Path, base))
		})
	})
	return summary, usageError(err)
}

func addFeatures(summary *entitlements.Summary, fields map[string]any) error {
	// Firestore stores map keys in lexical order. Preserve first occurrence on token ties.
	names := make([]string, 0, len(fields))
	docFeatures := make(map[string]map[string]any)
	for name, raw := range fields {
		if models, ok := raw.(map[string]any); ok && name != "last_updated" {
			docFeatures[name] = models
			names = append(names, name)
		}
	}
	slices.Sort(names)
	for _, name := range names {
		tokens, seen := summary.Tokens[name]
		if !seen {
			summary.Order = append(summary.Order, name)
		}
		for _, raw := range docFeatures[name] {
			model, ok := raw.(map[string]any)
			if !ok {
				continue
			}
			for key, dest := range map[string]*int64{"input_tokens": &tokens.Input, "output_tokens": &tokens.Output, "call_count": &tokens.Calls} {
				value, ok := metricInt(model[key])
				if !ok {
					return errUsage
				}
				*dest += value
			}
		}
		summary.Tokens[name] = tokens
	}
	return nil
}

// Total sums the primary desktop chat cost across the owner’s usage history.
func (s *UsageStore) Total(ctx context.Context, call apix.Call) (float64, error) {
	var total float64
	err := read(ctx, s.docs, call, func(tx *docstore.Tx, owner docstore.Ref) error {
		total = 0
		query := docstore.GroupScan{Collection: "llm_usage", Fields: []string{"desktop_chat"}}
		return scan(tx, owner, query, func(row docstore.ScanRow) error {
			bucket, ok := row.Fields["desktop_chat"].(map[string]any)
			if !ok {
				return nil
			}
			value, ok := metricFloat(bucket["cost_usd"])
			if !ok {
				return errUsage
			}
			total += value
			return nil
		})
	})
	if err != nil {
		return 0, usageError(err)
	}
	// Formatting rounds the binary float to six places without first multiplying it.
	if math.IsNaN(total) || math.IsInf(total, 0) {
		return 0, usageError(errUsage)
	}
	return strconv.ParseFloat(strconv.FormatFloat(total, 'f', 6, 64), 64)
}

func metricFloat(raw any) (float64, bool) {
	switch v := raw.(type) {
	case nil:
		return 0, true
	case int64:
		return float64(v), true
	case float64:
		return v, !math.IsNaN(v) && !math.IsInf(v, 0)
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	case string:
		if v == "" {
			return 0, true
		}
		n, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
		return n, err == nil && !math.IsNaN(n) && !math.IsInf(n, 0)
	default:
		return 0, false
	}
}

func metricInt(raw any) (int64, bool) {
	switch v := raw.(type) {
	case int64:
		return v, true
	case string:
		if v == "" {
			return 0, true
		}
		n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64)
		return n, err == nil
	}
	n, ok := metricFloat(raw)
	return int64(n), ok && n >= math.MinInt64 && n < float64(math.MaxInt64)
}

func usageError(err error) error {
	if err == nil || errors.Is(err, docstore.ErrOwnerDeleting) ||
		errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
		return err
	}
	return &apix.Error{Status: http.StatusInternalServerError, Reason: entitlements.ReasonUsageUnavailable,
		Detail: "Internal Server Error"}
}
