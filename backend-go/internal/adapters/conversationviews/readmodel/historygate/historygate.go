// Package historygate decides whether a free account's old conversation is out of its reach:
// the detail read's half of Python's utils/conversations/history_gate.py. The Omi flag rule
// free-history-30d switches it on. Both run backend/tests/fixtures/history_gate_cases.json.
//
// Every value it cannot read shows the conversation.
package historygate

import (
	"encoding/json"
	"math"
	"strings"
	"time"
)

const (
	// Key is the flag rule.
	Key = "free-history-30d"
	// MaxFlagAge is how long an unconfirmed flag snapshot still counts: an "off" must not be
	// outlived by a snapshot the store could not refresh.
	MaxFlagAge = 180 * time.Second

	maxDays      = 3650
	renewalGrace = 7 * 24 * time.Hour
	byokTTL      = 7 * 24 * time.Hour
	// notice is how long before its first hidden note an account must have been told.
	notice      = 7 * 24 * time.Hour
	noticeField = "free_history_notice_at"
	// startsField is the date the account was shown.
	startsField = "free_history_starts_at"

	audienceAllFree   = "all_free"
	audienceLapsedPro = "lapsed_pro"

	stageNotice = "notice"
	stageHide   = "hide"
)

// Settings is the rule's payload.
type Settings struct {
	Days     int
	Audience string
	// Hide is false while the rule only tells accounts (Python's notice stage).
	Hide bool
	// Starts is the first instant at which the rule's date has begun in every time zone.
	Starts time.Time
	// MinVersion is, per app, the first version that can word a hidden note.
	MinVersion map[string]Version
}

// ParseSettings reads the payload; false means it is not exactly understood.
func ParseSettings(payload string) (Settings, bool) {
	var raw map[string]any
	decoder := json.NewDecoder(strings.NewReader(payload))
	decoder.UseNumber()
	if !json.Valid([]byte(payload)) || decoder.Decode(&raw) != nil {
		return Settings{}, false
	}
	number, isNumber := raw["days"].(json.Number)
	audience, isText := raw["audience"].(string)
	if !isNumber || !isText || (audience != audienceAllFree && audience != audienceLapsedPro) {
		return Settings{}, false
	}
	days, err := number.Int64()
	if err != nil || days < 1 || days > maxDays {
		return Settings{}, false
	}
	stage, hasStage := raw["stage"].(string)
	day, hasDay := raw["starts_on"].(string)
	if !hasStage || !hasDay || (stage != stageNotice && stage != stageHide) {
		return Settings{}, false
	}
	starts, err := time.Parse(time.DateOnly, day)
	if err != nil {
		return Settings{}, false
	}
	floors, ok := minVersions(raw["min_version"])
	return Settings{
		Days: int(days), Audience: audience, Hide: stage == stageHide,
		Starts: starts.Add(12 * time.Hour), MinVersion: floors,
	}, ok
}

func minVersions(value any) (map[string]Version, bool) {
	named, ok := value.(map[string]any)
	if !ok || len(named) == 0 {
		return nil, false
	}
	floors := make(map[string]Version, len(named))
	for platform, text := range named {
		version, ok := ParseVersion(text)
		if !ok || !isApp(platform) {
			return nil, false
		}
		floors[platform] = version
	}
	return floors, true
}

// Old reports whether the stored conversation is one the rule can hide: past the age limit,
// not in progress, and not behind a stored lock, which keeps its own answer. It needs no
// account read.
func Old(s Settings, conversation map[string]any, now time.Time) bool {
	if truthy(conversation["is_locked"]) || conversation["status"] == any("in_progress") {
		return false
	}
	created, ok := instant(conversation["created_at"])
	return ok && created.Before(now.AddDate(0, 0, -s.Days))
}

// Applies reports whether the rule reaches the account, its stored user document: on the
// free plan it is for, told long enough ago, and past both the rule's date and the one it was shown.
func Applies(s Settings, user map[string]any, now time.Time) bool {
	told, wasTold := instant(user[noticeField])
	starts, hasDate := instant(user[startsField])
	return wasTold && hasDate && !told.Add(notice).After(now) && !starts.After(now) && !s.Starts.After(now) &&
		inAudience(s, user, now)
}

// inAudience reports whether the account is on the free plan the rule is for.
func inAudience(s Settings, user map[string]any, now time.Time) bool {
	if len(user) == 0 || granted(user["subscription_promo"], now) || ownKeys(user["byok"], now) {
		return false
	}
	free, lapsed := plan(user, now)
	return lapsed || free && s.Audience == audienceAllFree
}

// plan reads the commercial plan: free, free after a paid one, or neither (paid or unclear).
func plan(user map[string]any, now time.Time) (free, lapsed bool) {
	paidBefore := truthy(user["paid_since"])
	stored := user["subscription"]
	if stored == nil {
		_, set := user["subscription"]
		return !set && !paidBefore, !set && paidBefore
	}
	sub, ok := stored.(map[string]any)
	if !ok {
		return false, false
	}
	name := "basic"
	if value, set := sub["plan"]; set {
		if name, ok = value.(string); !ok {
			return false, false
		}
	}
	switch name {
	case "basic", "free":
		paidBefore = paidBefore || truthy(sub["stripe_subscription_id"]) || sub["provider"] == any("play")
		return !paidBefore, paidBefore
	case "unlimited", "architect", "operator", "plus", "unlimited_v2", "pro":
		end, ok := epoch(sub["current_period_end"])
		return false, ok && end.Add(renewalGrace).Before(now)
	}
	return false, false
}

// granted reports a promotional plan that is running, or one that cannot be read.
func granted(value any, now time.Time) bool {
	promo, ok := value.(map[string]any)
	if !ok {
		return truthy(value)
	}
	if status := promo["status"]; status != nil && status != any("active") {
		return false
	}
	switch promo["plan"] {
	case any("unlimited"), any("architect"), any("operator"), any("plus"), any("unlimited_v2"):
	default:
		return true
	}
	expires, ok := epoch(promo["expires_at"])
	if !ok {
		return true
	}
	if raw := promo["granted_at"]; raw != nil {
		from, ok := epoch(raw)
		if !ok {
			return true
		}
		if from.After(now) {
			return false
		}
	}
	return expires.After(now)
}

// ownKeys reports a live bring-your-own-key heartbeat, or a record that cannot be read.
func ownKeys(value any, now time.Time) bool {
	byok, ok := value.(map[string]any)
	if !ok {
		return truthy(value)
	}
	seen, ok := byok["last_seen_at"].(time.Time)
	return truthy(byok["active"]) && ok && now.Sub(seen) <= byokTTL
}

// epoch reads a stored time: a timestamp or positive Unix seconds.
func epoch(value any) (time.Time, bool) {
	var seconds int64
	switch v := value.(type) {
	case time.Time:
		seconds = v.Unix()
	case int64:
		seconds = v
	case float64:
		if math.IsNaN(v) || math.Abs(v) > 1<<53 {
			return time.Time{}, false
		}
		seconds = int64(v)
	}
	return time.Unix(seconds, 0), seconds > 0
}

// instant reads created_at: a timestamp, or ISO text with UTC as the default zone.
func instant(value any) (time.Time, bool) {
	switch v := value.(type) {
	case time.Time:
		return v, true
	case string:
		text := strings.Replace(v, " ", "T", 1)
		for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05"} {
			if at, err := time.Parse(layout, text); err == nil {
				return at, true
			}
		}
	}
	return time.Time{}, false
}

// truthy is Python's bool() over the values docstore decodes.
func truthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case int64:
		return v != 0
	case float64:
		return v != 0
	case []any:
		return len(v) > 0
	case map[string]any:
		return len(v) > 0
	}
	return true
}
