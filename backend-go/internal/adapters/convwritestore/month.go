package convwritestore

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"math"
	"math/big"
	"regexp"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type usageSettings struct {
	plane, epoch string
	total, cache int
}

var validEpoch = regexp.MustCompile("^[A-Za-z0-9_-]{1,64}$")

// ConfigureUsage takes only the two percentages that govern monthly reads.
func (s *Polls) ConfigureUsage(raw, epoch string) {
	s.usage = usageSettings{plane: s.usage.plane}
	var levers map[string]json.RawMessage
	if json.Unmarshal([]byte(raw), &levers) == nil {
		s.usage.total = percentage(levers["usage_month_total"])
		s.usage.cache = percentage(levers["usage_month_cache"])
	}
	if validEpoch.MatchString(epoch) {
		s.usage.epoch = epoch
	}
}

func percentage(raw json.RawMessage) int {
	var pct int
	if json.Unmarshal(raw, &pct) != nil || pct < 0 || pct > 100 {
		return 0
	}
	return pct
}

// config.firestore_read_levers uses the first 64 bits, modulo 100.
func selected(lever, uid string, pct int) bool {
	if pct == 0 || pct == 100 {
		return pct == 100
	}
	hash := sha256.Sum256([]byte(lever + ":" + uid))
	return int(binary.BigEndian.Uint64(hash[:8])%100) < pct
}

// A zero cutoff selects the full month for support credit. Publication of
// rebuilt totals and cache entries stays with Python's fenced writers.
func (s *Polls) monthlySeconds(ctx context.Context, tx docstore.TenantReadTx, uid string, month, cutoff time.Time) (*big.Int, error) {
	if selected("usage_month_cache", uid, s.usage.cache) {
		if seconds, hit := s.cachedSeconds(ctx, uid, month, cutoff); hit {
			if seconds == nil {
				return nil, convwrite.ErrRecovery
			}
			return seconds, nil
		}
	}
	if s.usage.epoch != "" && selected("usage_month_total", uid, s.usage.total) {
		var data row
		_, err := tx.Get([]string{"monthly_usage_totals", month.Format("2006-01")}, &data)
		if err != nil {
			return s.freshHourly(ctx, uid, month, cutoff)
		}
		if readyMonth(data, s.usage.epoch, month) {
			return projectedSeconds(data, month, cutoff)
		}
	}
	return hourlySeconds(tx, month, cutoff)
}

type monthOwner struct {
	uid  string
	live func() error
}

func (o monthOwner) Tenant() string { return o.uid }
func (o monthOwner) Err() error     { return o.live() }

// Python counts the hourly rows when the total cannot be read. The failed read
// may have spoiled its transaction, so the scan gets a fenced read of its own.
func (s *Polls) freshHourly(ctx context.Context, uid string, month, cutoff time.Time) (used *big.Int, err error) {
	err = s.Docs.ReadTenant(ctx, monthOwner{uid, ctx.Err}, func(tx docstore.TenantReadTx) error {
		used, err = hourlySeconds(tx, month, cutoff)
		return err
	})
	return used, err
}

func usageFields() []string {
	return []string{"transcription_seconds", "words_transcribed", "insights_gained", "memories_created", "speech_seconds"}
}

// _numeric_stats allows sparse counters and finite floats. The allowance
// itself requires integer seconds, even for a structurally ready projection.
func numericStats(stats row) bool {
	if stats == nil {
		return false
	}
	for _, key := range usageFields() {
		v, found := stats[key]
		if !found {
			continue
		}
		switch n := v.(type) {
		case int64:
		case float64:
			if math.IsNaN(n) || math.IsInf(n, 0) {
				return false
			}
		default:
			return false
		}
	}
	return true
}

func readyMonth(data row, epoch string, month time.Time) bool {
	days := obj(data["days"])
	if data["ready"] != true || number(data["schema_version"]) != 1 || data["epoch"] != epoch || days == nil || !numericStats(obj(data["totals"])) {
		return false
	}
	last := time.Date(month.Year(), month.Month()+1, 0, 0, 0, 0, 0, time.UTC).Format("02")
	for day, v := range days {
		if len(day) != 2 || day < "01" || day > last || day[1] < '0' || day[1] > '9' || !numericStats(obj(v)) {
			return false
		}
	}
	return true
}

func projectedSeconds(data row, month, cutoff time.Time) (*big.Int, error) {
	used := new(big.Int)
	if cutoff.IsZero() || cutoff.Before(monthStart(month)) {
		if !addUsage(used, obj(data["totals"])) {
			return nil, convwrite.ErrRecovery
		}
	} else {
		first := cutoff.Format("02")
		for day, v := range obj(data["days"]) {
			if day >= first && !addUsage(used, obj(v)) {
				return nil, convwrite.ErrRecovery
			}
		}
	}
	if used.Sign() < 0 {
		return nil, convwrite.ErrRecovery
	}
	return used, nil
}
