package rules

import (
	"encoding/json"
	"strconv"
	"strings"
	"time"
)

// SealCheck is the refusal half of seal_settled_day: a day may be sealed only when it is
// well formed, strictly before today (UTC), and has no acceptance in the last 15 minutes.
// current is the day document read in the sealing transaction, nil when there is none.
func SealCheck(day string, now time.Time, current *Day) *ContractError {
	parsed, ok := ParseDay(day)
	if !ok {
		return invalid("day must be YYYY-MM-DD")
	}
	if !parsed.Before(now.UTC().Truncate(24 * time.Hour)) {
		return invalid("refuse to seal an unsettled day")
	}
	if current == nil || current.LastAcceptedAt == "" {
		return nil
	}
	accepted, _, ok := ParseISO(current.LastAcceptedAt)
	if ok && now.Sub(accepted) < StaleAfterSeconds*time.Second {
		return &ContractError{
			Status: 409, Code: "telemetry_conflict", Message: "day has a recent acceptance; retry after writes settle",
		}
	}
	return nil
}

// Seal returns the sealed form of a day document: the one read, or a blank one.
func Seal(day string, now time.Time, current *Day) *Day {
	if current == nil {
		current = &Day{Day: day, Series: map[string]*Series{}, Voice: map[string]*VoiceRow{}}
	}
	current.RollupSealed = true
	current.SealedAt = IsoZ(now)
	return current
}

// SealDayRequest is the body check of the seal route: an object with a string day.
func SealDayRequest(payload any) (string, *ContractError) {
	body := as[map[string]any](payload)
	day, ok := body["day"].(string)
	if !ok {
		return "", invalid("body must carry day: YYYY-MM-DD")
	}
	return day, nil
}

// Enrollment is one roster entry to store.
type Enrollment struct {
	Owner   string
	Channel string
}

// EnrollRequest is the body check of the enroll route followed by enroll_channel's own.
func EnrollRequest(payload any) (Enrollment, *ContractError) {
	body := as[map[string]any](payload)
	owner, okOwner := body["owner"].(string)
	channel, okChannel := body["channel"].(string)
	if !okOwner || !okChannel {
		return Enrollment{}, invalid("body must carry owner and channel")
	}
	if strings.TrimSpace(owner) == "" {
		return Enrollment{}, &ContractError{Status: 401, Code: "telemetry_unauthorized", Message: "owner is required"}
	}
	if !InChannels(channel) {
		return Enrollment{}, invalid("channel must be production or beta")
	}
	return Enrollment{Owner: owner, Channel: channel}, nil
}

// Expired is the purge decision: a stored expires_at that is text, parses, and is not
// after now. A value without an offset is read as UTC. Anything else is kept.
func Expired(expiresAt any, now time.Time) bool {
	text, ok := expiresAt.(string)
	if !ok {
		return false
	}
	expiry, _, ok := ParseISO(text)
	return ok && !expiry.After(now.Truncate(time.Microsecond))
}

// HomeRowsMax is MAX_ROWS in backend/utils/home_rows_metric.py.
const HomeRowsMax = 500

// HomeRowCount is the body check of the home-rows route: row_count an integer 0 to 500.
func HomeRowCount(payload any) (int, *ContractError) {
	body := as[map[string]any](payload)
	number, ok := body["row_count"].(json.Number)
	if ok && IsIntegerLiteral(number) {
		if count, err := strconv.Atoi(number.String()); err == nil && count >= 0 && count <= HomeRowsMax {
			return count, nil
		}
	}
	return 0, invalid("row_count must be an integer from 0 to 500")
}

// HomeRowsPeak is the decision of observe_home_rows: given the owner's stored peak for the
// day (had false when there is none), whether this report opens a new user-day and how much
// it adds to the summed peaks. A report at or below the peak changes nothing.
func HomeRowsPeak(previous int, had bool, rowCount int) (newDay bool, delta int) {
	switch {
	case !had:
		return true, rowCount
	case rowCount > previous:
		return false, rowCount - previous
	default:
		return false, 0
	}
}
