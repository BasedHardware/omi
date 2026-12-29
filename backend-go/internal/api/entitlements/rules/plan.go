// Package rules resolves stored subscription and catalog facts.
package rules

import (
	"errors"
	"math"
	"strconv"
	"strings"
	"time"
)

// Static plan catalog defaults, checked against the Python catalog.
const (
	Basic                    = "basic"
	BasicDisplayName         = "Free"
	BasicChatQuestions       = 30
	PlusTranscriptionSeconds = 90_000
	FreeMonthlyCalls         = 0
	FreeMaxDurationSeconds   = 300
)

// ErrSubscription reports a stored row that cannot be parsed.
var ErrSubscription = errors.New("entitlements: malformed subscription")

// ErrGrant reports an applicable grant that cannot be read.
var ErrGrant = errors.New("entitlements: malformed referral grant")

// UnlimitedTranscription reports whether the catalog grants uncapped transcription.
func UnlimitedTranscription(plan string) bool {
	switch plan {
	case "unlimited", "unlimited_v2", "architect", "operator":
		return true
	}
	return false
}

// PhoneProfile accepts a validated plan ID or the empty ID for an inactive subscription.
func PhoneProfile(plan string) string {
	switch plan {
	case "unlimited", "architect", "operator", "plus", "unlimited_v2":
		return "paid"
	default:
		return "free"
	}
}

// Subscription holds the parsed fields used to resolve access.
type Subscription struct {
	Plan              string
	Active            bool
	End               *int64
	CancelAtPeriodEnd bool
}

// ParseSubscription normalizes legacy plan IDs and validates the stored row.
func ParseSubscription(user map[string]any, retirePro bool) (Subscription, error) {
	raw, present := user["subscription"]
	if !present {
		return Subscription{Plan: Basic, Active: true}, nil
	}
	row, isMap := raw.(map[string]any)
	if !isMap {
		return Subscription{}, ErrSubscription
	}
	plan, valid := parsePlan(row, retirePro)
	active, statusOK := parseStatus(row)
	end, periodsOK := parsePeriods(row)
	cancel, renewalOK := parseRenewal(row, user["stripe_renewal_state"], plan)
	if !valid || !statusOK || !periodsOK || !renewalOK || !metadataValid(row) {
		return Subscription{}, ErrSubscription
	}
	return Subscription{Plan: plan, Active: active, End: end, CancelAtPeriodEnd: cancel}, nil
}

func parsePlan(row map[string]any, retirePro bool) (string, bool) {
	value, exists := row["plan"]
	if !exists {
		return Basic, true
	}
	plan, ok := value.(string)
	if !ok {
		return "", false
	}
	switch plan {
	case Basic, "free":
		return Basic, true
	case "unlimited", "architect", "operator", "plus", "unlimited_v2":
		return plan, true
	case "pro":
		return "architect", !retirePro
	default:
		return "", false
	}
}

func parseStatus(row map[string]any) (bool, bool) {
	value, exists := row["status"]
	switch value {
	case "active":
		return true, true
	case "inactive":
		return false, true
	default:
		return !exists, !exists
	}
}

func parsePeriods(row map[string]any) (*int64, bool) {
	var end *int64
	for _, key := range []string{"current_period_end", "current_period_start", "trial_start", "trial_end"} {
		if row[key] == nil {
			continue
		}
		n, ok := storedInt(row[key])
		if !ok {
			return nil, false
		}
		if key == "current_period_end" {
			end = &n
		}
	}
	return end, true
}

func parseRenewal(row map[string]any, raw any, plan string) (bool, bool) {
	cancel, exists := row["cancel_at_period_end"]
	if !exists {
		cancel = false
	}
	if plan == Basic || row["plan"] == nil || row["provider"] == "play" ||
		row["status"] == "canceled" || row["status"] == "incomplete_expired" {
		return storedBool(cancel)
	}
	renewal, isMap := raw.(map[string]any)
	if !isMap && !empty(raw) {
		return false, false
	}
	if id, ok := renewal["subscription_id"].(string); ok && id != "" && id == row["stripe_subscription_id"] {
		cancel = renewal["cancel_at_period_end"]
	}
	return storedBool(cancel)
}

func metadataValid(row map[string]any) bool {
	for _, key := range []string{"stripe_subscription_id", "current_price_id", "deprecation_message"} {
		if _, ok := row[key].(string); row[key] != nil && !ok {
			return false
		}
	}
	if row["provider"] != nil && row["provider"] != "play" {
		return false
	}
	for _, key := range []string{"deprecated", "prepaid"} {
		if value, exists := row[key]; exists && (key != "prepaid" || value != nil) {
			if _, ok := storedBool(value); !ok {
				return false
			}
		}
	}
	return optionalField(row, "features", validFeatures) && optionalField(row, "limits", validLimits)
}

func optionalField(row map[string]any, key string, valid func(any) bool) bool {
	value, exists := row[key]
	return !exists || valid(value)
}

func validFeatures(value any) bool {
	features, ok := value.([]any)
	if !ok {
		return false
	}
	for _, feature := range features {
		if _, ok := feature.(string); !ok {
			return false
		}
	}
	return true
}

func validLimits(value any) bool {
	limits, isMap := value.(map[string]any)
	if !isMap {
		return false
	}
	for _, key := range []string{"transcription_seconds", "words_transcribed", "insights_gained", "chat_questions_per_month"} {
		if limits[key] != nil {
			if _, ok := storedInt(limits[key]); !ok {
				return false
			}
		}
	}
	if value := limits["chat_cost_usd_per_month"]; value != nil {
		_, ok := number(value)
		return ok
	}
	return true
}

func empty(value any) bool {
	switch v := value.(type) {
	case nil:
		return true
	case bool:
		return !v
	case string:
		return v == ""
	case []any:
		return len(v) == 0
	default:
		n, ok := number(v)
		return ok && n == 0
	}
}

func number(value any) (float64, bool) {
	switch v := value.(type) {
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
		n, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
		return n, err == nil && !math.IsNaN(n) && !math.IsInf(n, 0)
	default:
		return 0, false
	}
}

func storedInt(value any) (int64, bool) {
	if n, ok := value.(int64); ok {
		return n, true
	}
	if s, ok := value.(string); ok {
		if n, err := strconv.ParseInt(strings.TrimSpace(s), 10, 64); err == nil {
			return n, true
		}
		// Pydantic accepts decimal spellings with an all-zero fractional part.
		whole, fraction, found := strings.Cut(strings.TrimSpace(s), ".")
		if !found || fraction == "" || strings.Trim(fraction, "0") != "" {
			return 0, false
		}
		n, err := strconv.ParseInt(whole, 10, 64)
		return n, err == nil
	}
	n, ok := number(value)
	return int64(n), ok && math.Trunc(n) == n && n > math.MinInt64 && n < float64(math.MaxInt64)
}

func storedBool(value any) (bool, bool) {
	if s, ok := value.(string); ok {
		switch strings.ToLower(s) {
		case "1", "true", "t", "on", "yes", "y":
			return true, true
		case "0", "false", "f", "off", "no", "n":
			return false, true
		default:
			return false, false
		}
	}
	n, ok := number(value)
	return n == 1, ok && (n == 0 || n == 1)
}

// ValidPlan returns the effective plan ID, or an empty ID for inactive basic.
func (s Subscription) ValidPlan(now time.Time, rawGrant any) (string, error) {
	if s.Plan == Basic || (s.End != nil && beforeNow(*s.End, now)) {
		promoted, err := grantActive(now, rawGrant)
		if err != nil {
			return "", err
		}
		if promoted {
			return "unlimited_v2", nil
		}
	}
	// Python's datetime rejects paid expiry timestamps outside years 1 through 9999.
	if s.Plan != Basic && s.End != nil && (*s.End < -62135596800 || *s.End > 253402300799) {
		return "", ErrSubscription
	}
	switch {
	case s.Plan == Basic && !s.Active:
		return "", nil
	case s.Plan == Basic || s.End == nil || *s.End == 0 || beforeNow(*s.End, now):
		return Basic, nil
	default:
		return s.Plan, nil
	}
}

func grantActive(now time.Time, raw any) (bool, error) {
	grant, ok := raw.(map[string]any)
	if !ok {
		if empty(raw) {
			return false, nil
		}
		return false, ErrGrant
	}
	start, startOK := grant["starts_at"].(int64)
	end, endOK := grant["ends_at"].(int64)
	if grant["campaign_id"] != "omi_pocket_match_v1" || grant["status"] != "active" ||
		!startOK || !endOK || now.Unix() < start || now.Unix() >= end {
		return false, nil
	}
	if coverage, exists := grant["paid_coverage"]; exists {
		intervals, ok := coverage.([]any)
		if !ok {
			return false, ErrGrant
		}
		for _, rawInterval := range intervals {
			interval, ok := rawInterval.(map[string]any)
			from, fromOK := interval["start"].(int64)
			to, toOK := interval["end"].(int64)
			if !ok || !fromOK || !toOK {
				return false, ErrGrant
			}
			if now.Unix() >= from && now.Unix() < to {
				return false, nil
			}
		}
	}
	return true, nil
}

func beforeNow(seconds int64, now time.Time) bool {
	return seconds < now.Unix() || (seconds == now.Unix() && now.Nanosecond() != 0)
}

// AccountPlan is the owner's plan as audio admission reserves it.
type AccountPlan struct {
	ID        string
	PaidUntil int64
	NewFree   bool
}

// ObserveAccountPlan resolves a users document at now. A plan without a paid
// period is Basic, and only then does the new-free grant apply.
func ObserveAccountPlan(user map[string]any, now time.Time) (AccountPlan, error) {
	sub, err := EffectiveSubscription(user, now, false)
	if err != nil {
		return AccountPlan{}, err
	}
	id, err := sub.ValidPlan(now, nil)
	if err != nil {
		return AccountPlan{}, err
	}
	if id != "" && id != Basic && sub.End != nil {
		return AccountPlan{ID: id, PaidUntil: *sub.End}, nil
	}
	return AccountPlan{ID: Basic, NewFree: user["new_free_transcription_grant"] == true}, nil
}

// EffectiveSubscription applies config/subscription_promo.py before the final
// period check. A commercial row without an end suppresses the promo even
// though ValidPlan subsequently falls back to Basic.
func EffectiveSubscription(user map[string]any, now time.Time, retirePro bool) (Subscription, error) {
	sub, err := ParseSubscription(user, retirePro)
	if err != nil || (sub.Plan != Basic && sub.Active && (sub.End == nil || !beforeNow(*sub.End, now))) {
		return sub, err
	}
	promo, ok := user["subscription_promo"].(map[string]any)
	if !ok {
		return sub, nil
	}
	id, valid := parsePlan(promo, true)
	if !valid || id == Basic || (promo["status"] != nil && promo["status"] != "active") {
		return sub, nil
	}
	end, err := promoTime(promo["expires_at"])
	if err != nil || end == 0 {
		return sub, err
	}
	start, err := promoTime(promo["granted_at"])
	if err != nil || (promo["granted_at"] != nil && start == 0) || start > now.Unix() || end <= now.Unix() {
		return sub, err
	}
	return Subscription{Plan: id, Active: true, End: &end}, nil
}

func promoTime(raw any) (int64, error) {
	var ts int64
	switch value := raw.(type) {
	case time.Time:
		ts = value.Unix()
	case int64:
		ts = value
	case float64:
		if math.IsNaN(value) || math.IsInf(value, 0) || value >= float64(math.MaxInt64) {
			return 0, ErrSubscription
		}
		ts = int64(value)
	}
	return max(ts, 0), nil
}
