package rules

import (
	"errors"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"
)

// Profile is the phone-call profile of a plan. The set is closed.
type Profile string

// The profiles of the plan catalog's allocation_profiles.phone_calls.
const (
	ProfileFree Profile = "free"
	ProfilePaid Profile = "paid"
)

// Profiles returns every profile.
func Profiles() []Profile { return []Profile{ProfileFree, ProfilePaid} }

// Limits are a profile's phone-call limits. A nil number means unlimited.
type Limits struct {
	MonthlyCalls       *int64
	MaxDurationSeconds *int64
	AllowedCountries   []string
}

// Plan is the caller's valid plan as the billing unit resolves it: the profile and the
// catalog's limits for that profile.
type Plan struct {
	Profile  Profile
	Defaults Limits
}

// ErrConfigMalformed means the stored override of a profile's limits cannot be applied.
var ErrConfigMalformed = errors.New("phonecalls: stored phone-call override is malformed")

// Effective overlays the stored override for the plan's profile on its catalog limits.
// config is the phone_call_config/default document, nil when absent. Only the three known
// fields are honoured; a field that is present and null clears the limit; an override that
// is not a map is ignored. A number must be whole.
func Effective(plan Plan, config map[string]any) (Limits, error) {
	limits := plan.Defaults
	override, isMap := config[string(plan.Profile)+"_plan"].(map[string]any)
	if !isMap {
		return limits, nil
	}
	valid := true
	if value, present := override["monthly_call_limit"]; present {
		limits.MonthlyCalls, valid = wholeOrNone(value, valid)
	}
	if value, present := override["max_duration_seconds"]; present {
		limits.MaxDurationSeconds, valid = wholeOrNone(value, valid)
	}
	if value, present := override["allowed_countries"]; present {
		limits.AllowedCountries, valid = countryList(value, valid)
	}
	if !valid {
		return Limits{}, ErrConfigMalformed
	}
	return limits, nil
}

// wholeOrNone reads an override number: nil for a stored null, the number when it is
// whole. valid stays true only when it was true and the value is one of those.
func wholeOrNone(value any, valid bool) (*int64, bool) {
	switch typed := value.(type) {
	case nil:
		return nil, valid
	case int64:
		return &typed, valid
	case int:
		return new(int64(typed)), valid
	case float64:
		if typed == math.Trunc(typed) && math.Abs(typed) < 1<<53 {
			return new(int64(typed)), valid
		}
	}
	return nil, false
}

// countryList reads an override allowlist: a list of strings, or a stored null for none.
func countryList(value any, valid bool) ([]string, bool) {
	if value == nil {
		return nil, valid
	}
	items, isList := value.([]any)
	if !isList {
		return nil, false
	}
	countries := make([]string, 0, len(items))
	for _, item := range items {
		country, isText := item.(string)
		if !isText {
			return nil, false
		}
		countries = append(countries, country)
	}
	return countries, valid
}

// Quota is what one request knows about the caller's right to place calls.
type Quota struct {
	Paid bool
	// MonthlyLimit is nil when unlimited.
	MonthlyLimit *int64
	// Used is the calls reserved in the current month.
	Used int64
	// MaxDurationSeconds is nil when a call has no time limit.
	MaxDurationSeconds *int64
	AllowedCountries   []string
	// ResetAt is the epoch second the month's bucket rolls over.
	ResetAt int64
}

// UsageOnOutage is the month's use assumed when the counter cannot be read. The counter
// bounds a free allowance, not money owed, and Python reads it the same way.
const UsageOnOutage int64 = 0

// NewQuota combines the plan's effective limits with the month's use.
func NewQuota(profile Profile, limits Limits, used int64, now time.Time) Quota {
	return Quota{Paid: profile == ProfilePaid, MonthlyLimit: limits.MonthlyCalls, Used: used,
		MaxDurationSeconds: limits.MaxDurationSeconds, AllowedCountries: limits.AllowedCountries,
		ResetAt: ResetEpoch(now)}
}

// HasAccess reports whether the caller may place a call now: a paid plan always, a free
// plan while its limit is unlimited or not yet used up.
func (q Quota) HasAccess() bool {
	switch {
	case q.Paid || q.MonthlyLimit == nil:
		return true
	case *q.MonthlyLimit <= 0:
		return false
	}
	return q.Used < *q.MonthlyLimit
}

// Access is the outcome of the access gate. The set is closed.
type Access uint8

// The gate outcomes.
const (
	// AccessGranted lets the request through.
	AccessGranted Access = iota + 1
	// AccessPaidOnly is a free plan whose limit is zero: the feature needs a paid plan.
	AccessPaidOnly
	// AccessExhausted is a free plan that used its month's calls.
	AccessExhausted
)

// Gate decides the access gate every user route passes first.
func Gate(q Quota) Access {
	switch {
	case q.HasAccess():
		return AccessGranted
	case q.MonthlyLimit == nil || *q.MonthlyLimit <= 0:
		return AccessPaidOnly
	}
	return AccessExhausted
}

// DestinationAllowed reports whether the plan may call the number: always on a paid plan
// or with no allowlist, otherwise only when the number's dial prefix belongs to an allowed
// country. An unknown prefix is refused.
func DestinationAllowed(q Quota, to string) bool {
	if q.Paid || len(q.AllowedCountries) == 0 {
		return true
	}
	for _, country := range Countries(to) {
		if slices.ContainsFunc(q.AllowedCountries, func(allowed string) bool {
			return strings.ToUpper(allowed) == country
		}) {
			return true
		}
	}
	return false
}

// NeedsReservation reports whether a call spends one of the month's slots: a free plan
// with a finite limit.
func NeedsReservation(q Quota) bool { return !q.Paid && q.MonthlyLimit != nil }

// Reserved decides a reservation from the counter's value after it was incremented: the
// slot is kept only while the count stays within the limit.
func Reserved(usedAfter, limit int64) bool { return limit > 0 && usedAfter <= limit }

// TimeLimit is the dialled call's time limit in seconds, 0 for none.
func TimeLimit(q Quota) int64 {
	if q.MaxDurationSeconds == nil || *q.MaxDurationSeconds <= 0 {
		return 0
	}
	return *q.MaxDurationSeconds
}

// UsageTTL is how long a month's counter lives: past any month's end.
const UsageTTL = 40 * 24 * time.Hour

// UsageKey is the Redis key of the owner's counter for the month of now, in UTC.
func UsageKey(owner string, now time.Time) string {
	utc := now.UTC()
	month := strconv.Itoa(int(utc.Month()))
	if len(month) == 1 {
		month = "0" + month
	}
	return "phone_call_usage:" + owner + ":" + strconv.Itoa(utc.Year()) + "-" + month
}

// ResetEpoch is the epoch second the month of now ends, in UTC.
func ResetEpoch(now time.Time) int64 {
	utc := now.UTC()
	return time.Date(utc.Year(), utc.Month()+1, 1, 0, 0, 0, 0, time.UTC).Unix()
}

// CallReservationTTL is how long a call's reservation is remembered, so a repeated TwiML
// request for the same call does not spend a second slot.
const CallReservationTTL = time.Hour

// CallReservationKey is the Redis key that remembers a call's reservation.
func CallReservationKey(callSID string) string { return "phone_call_twiml:" + callSID }

// The values of a call's reservation key.
const (
	// CallReserved means the call holds a slot.
	CallReserved = "reserved"
	// CallRefused means the call asked and the month was used up.
	CallRefused = "refused"
)
