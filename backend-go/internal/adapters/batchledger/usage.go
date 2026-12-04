package batchledger

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// FairUseRecorder binds the existing once-keyed speech accounting service.
type FairUseRecorder interface {
	RecordSpeech(ctx context.Context, owner, source, onceKey string, milliseconds int64) error
}

// SettleUsage verifies live authority and forwards an idempotent speech step.
func (l *Ledger) SettleUsage(ctx context.Context, g queue.Guarded, auth batch.Authority, step batch.UsageStep) error {
	if step.Milliseconds == 0 {
		return nil
	}
	if step.Milliseconds < 0 || (step.OnceKey != auth.ContentID && !strings.HasPrefix(step.OnceKey, auth.ContentID+":")) {
		return ErrInput
	}
	if l.config.FairUse == nil {
		return ErrProjectionDeferred
	}
	var source string
	err := l.workTxn(ctx, g, auth.Owner.ID, func(t transaction) error {
		if err := l.check(t, auth); err != nil {
			return err
		}
		row, _, err := l.statusRow(t, auth)
		if err != nil {
			return err
		}
		if row.Go.PrivacyBlocked || row.Status == "owner_cancelled" {
			return queue.ErrErased
		}
		source = "sync_fresh"
		if row.Go.Status["lane"] == "backfill" {
			source = "sync_backfill"
		}
		return nil
	})
	if err != nil {
		return err
	}
	if err := g.Err(); err != nil {
		return err
	}
	return l.config.FairUse.RecordSpeech(ctx, auth.Owner.ID, source, step.OnceKey, step.Milliseconds)
}

// HourlyBilling applies the hourly and monthly usage counters in the same
// transaction as the completion receipt (batch_pipeline_projection.py:1491).
type HourlyBilling struct{}

func (HourlyBilling) CommitBatchUsage(tx *docstore.Tx, receipt batch.CompletionReceipt) error {
	if len(receipt.Usage.Boundaries) == 0 || receipt.Usage.BilledSeconds <= 0 {
		return ErrInput
	}
	now := receipt.Usage.Boundaries[len(receipt.Usage.Boundaries)-1].At.UTC()
	at := now
	if receipt.UsagePeriod != "" && receipt.UsagePeriod != now.Format("2006-01") {
		var err error
		at, err = time.Parse("2006-01", receipt.UsagePeriod)
		if err != nil {
			return ErrInput
		}
	}
	return applyUsageCounters(tx, receipt.Authority.Owner.ID, now, at, receipt.Usage.BilledSeconds)
}

func applyUsageCounters(tx *docstore.Tx, uid string, now, at time.Time, seconds int64) error {
	user, err := readUsageRow(tx, "users", uid)
	if err != nil {
		return err
	}
	if len(user) == 0 {
		return queue.ErrErased
	}
	hourID, monthID := at.Format("2006-01-02-15"), at.Format("2006-01")
	hour, err := readUsageRow(tx, "users", uid, "hourly_usage", hourID)
	if err != nil {
		return err
	}
	month, err := readUsageRow(tx, "users", uid, "monthly_usage_totals", monthID)
	if err != nil {
		return err
	}
	hour["id"], hour["year"], hour["month"], hour["day"], hour["hour"], hour["last_updated"] =
		hourID, at.Year(), int(at.Month()), at.Day(), at.Hour(), now
	if err := addSpeech(hour, seconds); err != nil {
		return err
	}
	plan, _ := nested(user, "subscription")["plan"].(string)
	switch plan {
	case "basic", "pro", "unlimited":
	default:
		plan = "_unattributed"
	}
	planUsage := nested(nested(hour, "plan_usage"), plan)
	if err := addSpeech(planUsage, seconds); err != nil {
		return err
	}
	meta := nested(planUsage, "_metadata")
	meta["last_cost_status"] = "missing"
	if err := addCounter(nested(meta, "cost_status_counts"), "missing", 1); err != nil {
		return err
	}
	if err := addCounter(nested(meta, "cost_exclusions"), "provider_cost_not_recorded", 1); err != nil {
		return err
	}
	if err := addSpeech(nested(month, "totals"), seconds); err != nil {
		return err
	}
	if err := addSpeech(nested(nested(month, "days"), at.Format("02")), seconds); err != nil {
		return err
	}
	if err := setUsageRow(tx, hour, uid, "hourly_usage", hourID); err != nil {
		return err
	}
	return setUsageRow(tx, month, uid, "monthly_usage_totals", monthID)
}

func nested(row map[string]any, key string) map[string]any {
	if v, ok := row[key].(map[string]any); ok {
		return v
	}
	m := make(map[string]any)
	row[key] = m
	return m
}

func addSpeech(row map[string]any, n int64) error {
	if err := addCounter(row, "transcription_seconds", n); err != nil {
		return err
	}
	return addCounter(row, "speech_seconds", n)
}

func addCounter(row map[string]any, key string, n int64) error {
	switch old := row[key].(type) {
	case nil:
		row[key] = n
	case int64:
		row[key] = old + n
	case float64:
		row[key] = old + float64(n)
	default:
		return ErrConflict
	}
	return nil
}

func readUsageRow(tx *docstore.Tx, collection, id string, tail ...string) (map[string]any, error) {
	ref, err := docstore.Doc(collection, id, tail...)
	if err != nil {
		return nil, err
	}
	row := make(map[string]any)
	_, err = tx.Get(ref, &row)
	return row, err
}

func setUsageRow(tx *docstore.Tx, row map[string]any, uid, collection, id string) error {
	ref, err := docstore.Doc("users", uid, collection, id)
	if err != nil {
		return err
	}
	return tx.Set(ref, row)
}

var _ batch.ProjectionUsage = (*Ledger)(nil)
