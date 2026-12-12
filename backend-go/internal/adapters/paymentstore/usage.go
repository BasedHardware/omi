package paymentstore

import (
	"context"
	"errors"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

var errUsage = errors.New("payments: malformed chat usage")

// Overage reads the stored plan and sums that owner's UTC-month chat usage.
func (s *Store) Overage(ctx context.Context, call apix.Call) (string, payments.Usage, error) {
	now := s.clock.Now().UTC()
	start := time.Date(now.Year(), now.Month(), 1, 0, 0, 0, 0, time.UTC)
	end := start.AddDate(0, 1, 0)
	prefix := "users/" + call.Tenant() + "/llm_usage/"
	var plan string
	var usage payments.Usage
	err := s.read(ctx, call, func(tx *docstore.Tx, owner docstore.Ref) error {
		var user map[string]any
		if _, err := tx.Get(owner, &user); err != nil {
			return err
		}
		sub, err := rules.ParseSubscription(user, s.config.RetireProAlias)
		if err != nil {
			return err
		}
		plan = sub.Plan
		usage = payments.Usage{Reset: end.Unix()}
		return sumUsage(tx, owner, prefix+start.Format(time.DateOnly), prefix+end.Format(time.DateOnly), &usage)
	})
	return plan, usage, err
}

func sumUsage(tx *docstore.Tx, owner docstore.Ref, from, until string, usage *payments.Usage) error {
	query := docstore.GroupScan{Collection: "llm_usage", StartPath: from, FullDocument: true, Limit: 8}
	for {
		rows, err := tx.ScanChildren(owner, query)
		if err != nil {
			return err
		}
		for _, row := range rows {
			if row.Path >= until {
				return nil
			}
			if err := addUsage(usage, row.Fields); err != nil {
				return err
			}
		}
		if len(rows) < query.Limit {
			return nil
		}
		query.StartPath = ""
		query.AfterPath = rows[len(rows)-1].Path
	}
}

func hasCounter(fields map[string]any, bucket, name string) bool {
	_, flat := fields[bucket+"."+name]
	nested := field[map[string]any](fields, bucket)
	_, mapped := nested[name]
	return flat || mapped
}

func addUsage(usage *payments.Usage, fields map[string]any) error {
	realtime := hasCounter(fields, "desktop_chat_realtime", "quota_questions")
	backend := hasCounter(fields, "backend_chat", "quota_questions")
	keys := make([]string, 0, len(fields))
	for key := range fields {
		keys = append(keys, key)
	}
	slices.Sort(keys)
	for _, key := range keys {
		questions, cost, err := usageFields(key, fields[key], realtime, backend)
		if err != nil {
			return err
		}
		if (questions > 0 && usage.Questions > math.MaxInt64-questions) ||
			(questions < 0 && usage.Questions < math.MinInt64-questions) {
			return errUsage
		}
		usage.Questions += questions
		usage.Cost += cost
		if math.IsNaN(usage.Cost) || math.IsInf(usage.Cost, 0) {
			return errUsage
		}
	}
	return nil
}

func usageFields(key string, raw any, realtime, backend bool) (int64, float64, error) {
	if row, ok := raw.(map[string]any); ok {
		var questions int64
		var cost float64
		var err error
		switch {
		case key == "desktop_chat":
			questions, err = count(row["quota_questions"])
			if err != nil {
				return 0, 0, err
			}
			cost, err = nestedNumber(row["cost_usd"])
		case key == "backend_chat":
			questions, err = count(row["quota_questions"])
		case key == "desktop_chat_realtime" && !realtime:
			questions, err = count(row["call_count"])
		}
		return questions, cost, err
	}
	value, ok := numeric(raw)
	if !ok {
		return 0, 0, nil
	}
	switch {
	case key == "desktop_chat.quota_questions", key == "backend_chat.quota_questions",
		key == "desktop_chat_realtime.call_count" && !realtime,
		!backend && strings.HasPrefix(key, "chat.") && strings.HasSuffix(key, ".call_count"):
		return countAndCost(raw)
	case strings.HasPrefix(key, "desktop_chat") && strings.HasSuffix(key, ".cost_usd"):
		return 0, value, nil
	default:
		return 0, 0, nil
	}
}

func countAndCost(raw any) (int64, float64, error) {
	n, err := count(raw)
	return n, 0, err
}

func count(raw any) (int64, error) {
	switch value := raw.(type) {
	case int64:
		return value, nil
	case string:
		if value == "" {
			return 0, nil
		}
		n, err := strconv.ParseInt(strings.TrimSpace(value), 10, 64)
		if err != nil {
			return 0, errUsage
		}
		return n, nil
	}
	n, err := nestedNumber(raw)
	if err != nil || n < math.MinInt64 || n >= float64(math.MaxInt64) {
		return 0, errUsage
	}
	return int64(n), nil
}

func numeric(raw any) (float64, bool) {
	switch value := raw.(type) {
	case int64:
		return float64(value), true
	case float64:
		return value, true
	case bool:
		if value {
			return 1, true
		}
		return 0, true
	default:
		return 0, false
	}
}

func nestedNumber(raw any) (float64, error) {
	var n float64
	switch value := raw.(type) {
	case nil:
		return 0, nil
	case string:
		if value == "" {
			return 0, nil
		}
		var err error
		n, err = strconv.ParseFloat(strings.TrimSpace(value), 64)
		if err != nil {
			return 0, errUsage
		}
	default:
		var ok bool
		n, ok = numeric(raw)
		if !ok {
			return 0, errUsage
		}
	}
	if math.IsNaN(n) || math.IsInf(n, 0) {
		return 0, errUsage
	}
	return n, nil
}
