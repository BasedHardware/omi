package listenlive

import (
	"context"
	"errors"
	"math"
	"slices"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"golang.org/x/text/cases"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

var errNoPlan = errors.New("listen: subscription absent")

// Bootstrap resolves the synthetic monthly policy with no BYOK,
// launch cutoff inside this month, or learned profile.
func (r *Replay) Bootstrap(ctx context.Context, language string, custom bool) (selected string, managed bool, err error) {
	r.custom = custom
	selected, managed, err = r.bootstrap(ctx, language)
	if !errors.Is(err, errNoPlan) {
		return selected, managed, err
	}
	err = r.store.Fenced(ctx, r, r.b.Owner, func(tx *docstore.Tx) error {
		ref, user, e := read(tx, "users", r.b.Owner)
		if e != nil {
			return e
		}
		if user == nil {
			return docstore.ErrMissing
		}
		if _, ok := user["subscription"]; ok {
			return nil
		}
		return tx.Merge(ref, row{"subscription": row{
			"plan": "basic", "status": "active", "cancel_at_period_end": false,
			"stripe_subscription_id": nil, "current_price_id": nil,
			"current_period_start": nil, "current_period_end": nil,
			"deprecated": false, "deprecation_message": nil,
		}})
	})
	if err != nil {
		return "", false, err
	}
	return r.bootstrap(ctx, language)
}

func (r *Replay) bootstrap(ctx context.Context, language string) (selected string, managed bool, err error) {
	now := r.wall.Now().UTC()
	err = r.store.ReadTenant(ctx, r, func(tx docstore.TenantReadTx) error {
		var user row
		exists, e := tx.Get(nil, &user)
		if e != nil {
			return e
		}
		if !exists {
			return docstore.ErrMissing
		}
		selected, e = r.replayLanguage(user, language)
		if e != nil {
			return e
		}
		if r.custom {
			managed = true
			return nil
		}
		if _, present := user["subscription"]; !present {
			return errNoPlan
		}
		plan, e := subscriptionPlan(user, now)
		if e != nil {
			return e
		}
		managed, e = monthlyAccess(tx, plan, now, user["support_transcription_credit"])
		r.plusWarning = e == nil && !managed && plan == "plus"
		return e
	})
	return selected, managed, err
}

func (r *Replay) replayLanguage(user row, language string) (string, error) {
	raw, present := user["transcription_preferences"]
	prefs, ok := raw.(row)
	if present && !ok || (prefs["uses_custom_stt"] == true) != r.custom || user["byok"] != nil {
		return "", ErrFenced
	}
	if err := r.loadTerms(prefs); err != nil {
		return "", err
	}
	switch language {
	case "multi", "auto":
		return "multi", nil
	case "en":
		if prefs["single_language_mode"] == true {
			return "en", nil
		}
		return "multi", nil
	}
	return "", ErrFenced
}

func (r *Replay) loadTerms(prefs row) error {
	r.terms = []string{"Omi"}
	if raw, exists := prefs["vocabulary"]; exists {
		terms, ok := raw.([]any)
		if !ok {
			return ErrFenced
		}
		for _, term := range terms {
			word, ok := term.(string)
			if !ok {
				return ErrFenced
			}
			if !slices.Contains(r.terms, word) {
				r.terms = append(r.terms, word)
				if len(r.terms) == 100 {
					break
				}
			}
		}
	}
	return nil
}

// ModulateTerms follows UserVocabulary.terms for a profile with only preferences.
func (r *Replay) ModulateTerms() []string {
	kept := make([]string, 0, len(r.terms))
	seen := make(map[string]bool)
	fold := cases.Fold()
	size := 2
	for _, term := range r.terms {
		term = strings.Join(strings.FieldsFunc(term, func(ch rune) bool {
			return unicode.IsSpace(ch) || unicode.Is(unicode.C, ch)
		}), " ")
		n := utf8.RuneCountInString(term)
		if n == 0 || n > 50 {
			continue
		}
		key := fold.String(term)
		if seen[key] {
			continue
		}
		seen[key] = true
		size += 4 + n + strings.Count(term, `"`) + strings.Count(term, `\`)
		if size >= 8000 {
			break
		}
		kept = append(kept, term)
	}
	return kept
}

func monthlyAccess(tx docstore.TenantReadTx, plan string, now time.Time, credit any) (bool, error) {
	var limit int64
	switch plan {
	case "basic":
		limit = 18000
	case "plus":
		limit = 90000
	case "unlimited", "unlimited_v2", "architect", "operator":
		return true, nil
	default:
		return false, nil
	}
	used, err := monthlyUsage(tx, now, true)
	if err != nil || used < limit {
		return err == nil, err
	}
	return supportAccess(tx, credit, now, used, limit)
}

func monthlyUsage(tx docstore.TenantReadTx, now time.Time, current bool) (int64, error) {
	var used int64
	query := docstore.Stream{Collection: "hourly_usage", Fields: []string{"transcription_seconds"}, Filters: []docstore.Filter{
		{Field: "year", Operator: "==", Value: now.Year()},
		{Field: "month", Operator: "==", Value: int(now.Month())},
	}}
	if current {
		query.Filters = append(query.Filters, docstore.Filter{Field: "id", Operator: ">=", Value: "2020-01-01-00"})
	}
	err := tx.StreamChildren(query, func(doc docstore.ScanRow) (bool, error) {
		raw, exists := doc.Fields["transcription_seconds"]
		seconds, ok := raw.(int64)
		if exists && (!ok || seconds < 0 || seconds > math.MaxInt64-used) {
			return false, ErrFenced
		}
		used += seconds
		return false, nil
	})
	return used, err
}

// PlusWarning distinguishes the Plus meter from Basic's silent limit.
func (r *Replay) PlusWarning() bool { return r.plusWarning }

func promoTime(value any) int64 {
	switch t := value.(type) {
	case time.Time:
		return t.Unix()
	case int64:
		return t
	case float64:
		return int64(t)
	}
	return 0
}

func promotedPlan(raw any, fallback string, now int64) string {
	d, ok := raw.(row)
	if !ok || d["status"] != nil && d["status"] != "active" || promoTime(d["expires_at"]) <= now {
		return fallback
	}
	if start := promoTime(d["granted_at"]); d["granted_at"] != nil && (start <= 0 || start > now) {
		return fallback
	}
	plan, ok := d["plan"].(string)
	if ok {
		switch plan {
		case "plus", "unlimited", "unlimited_v2", "architect", "operator":
			return plan
		}
	}
	return fallback
}

func subscriptionPlan(user row, now time.Time) (string, error) {
	sub, e := rules.ParseSubscription(user, false)
	if e != nil {
		return "", e
	}
	plan, e := sub.ValidPlan(now, nil)
	if e != nil {
		return "", e
	}
	if sub.Plan == rules.Basic || !sub.Active || (sub.End != nil && time.Unix(*sub.End, 0).Before(now)) {
		plan = promotedPlan(user["subscription_promo"], plan, now.Unix())
	}
	return plan, nil
}
