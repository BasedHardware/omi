package rules

import (
	"errors"
	"math"
	"slices"
	"strconv"
)

// FlagRule is one stored flag as the evaluator sees it (utils/omi_flags.py FlagRule).
// Variant and Payload are empty when the flag has none.
type FlagRule struct {
	Key       string
	Active    bool
	Rollout   float64
	Variant   string
	Payload   string
	AllowUIDs []string
	DenyUIDs  []string
	Surfaces  []string
	Platforms []string
	// UIDPayloads is served to one account in place of Payload. It never admits the account.
	UIDPayloads map[string]string
}

// Resolved is a flag's answer for one account.
type Resolved struct {
	Enabled bool
	Variant string
	Payload string
}

// ErrInvalidPlatforms means the stored platform list cannot be evaluated. The caller serves
// that rule disabled on its surfaces (DisabledRule).
var ErrInvalidPlatforms = errors.New("flag platforms must be a list containing only ios or android")

// ErrUnreadableRule means a stored field has a shape no rule can be built from. The caller
// fails the refresh and keeps the snapshot it holds.
var ErrUnreadableRule = errors.New("flag rule field cannot be read")

// RuleFromDoc builds a rule from a stored document with Python's coercions
// (utils/omi_flags.py:54-70): active only for the boolean true, percentage clamped to
// 0..100, empty variant and payload dropped, list elements converted as str() does.
func RuleFromDoc(key string, doc map[string]any) (FlagRule, error) {
	platforms, err := parsePlatforms(doc)
	if err != nil {
		return FlagRule{}, err
	}
	rollout, err := rolloutPercentage(doc["rollout_percentage"])
	if err != nil {
		return FlagRule{}, err
	}
	rule := FlagRule{Key: key, Active: doc["active"] == true, Rollout: rollout, Platforms: platforms}
	rule.Variant = text(doc["variant"])
	rule.Payload = text(doc["payload"])
	if byUID, isMap := doc["uid_payloads"].(map[string]any); isMap {
		for uid, value := range byUID {
			if payload := text(value); payload != "" {
				if rule.UIDPayloads == nil {
					rule.UIDPayloads = map[string]string{}
				}
				rule.UIDPayloads[uid] = payload
			}
		}
	}
	if rule.AllowUIDs, err = pyStrList(doc["allow_uids"]); err != nil {
		return FlagRule{}, err
	}
	if rule.DenyUIDs, err = pyStrList(doc["deny_uids"]); err != nil {
		return FlagRule{}, err
	}
	if rule.Surfaces, err = pyStrList(doc["surfaces"]); err != nil {
		return FlagRule{}, err
	}
	return rule, nil
}

// DisabledRule is what a document with unusable platforms is served as: inactive, listed
// on its surfaces so clients see enabled=false instead of keeping an older source
// (utils/omi_flags.py:175-188).
func DisabledRule(key string, doc map[string]any) (FlagRule, error) {
	return RuleFromDoc(key, map[string]any{"surfaces": doc["surfaces"]})
}

func parsePlatforms(doc map[string]any) ([]string, error) {
	raw, present := doc["platforms"]
	if !present {
		return nil, nil
	}
	list, ok := raw.([]any)
	if !ok {
		return nil, ErrInvalidPlatforms
	}
	platforms := make([]string, 0, len(list))
	for _, item := range list {
		name, isString := item.(string)
		if !isString || (name != "ios" && name != "android") {
			return nil, ErrInvalidPlatforms
		}
		platforms = append(platforms, name)
	}
	return platforms, nil
}

// rolloutPercentage is min(100.0, max(0.0, float(value or 0))) with Python's comparison
// order, so NaN becomes 0.
func rolloutPercentage(value any) (float64, error) {
	var pct float64
	switch v := value.(type) {
	case nil:
	case bool:
		if v {
			pct = 1
		}
	case int64:
		pct = float64(v)
	case float64:
		pct = v
	case string:
		if v != "" {
			parsed, ok := parseDecimal(v)
			if !ok {
				return 0, ErrUnreadableRule
			}
			pct = parsed
		}
	default:
		return 0, ErrUnreadableRule
	}
	if !(pct > 0) {
		pct = 0
	}
	if !(pct < 100) {
		pct = 100
	}
	return pct, nil
}

// pyStrList is tuple(str(x) for x in value or ()). A falsy value is empty; a string yields
// its characters and a map its keys, as iteration does in Python; a truthy number or
// boolean cannot be iterated and fails the refresh.
func pyStrList(value any) ([]string, error) {
	switch v := value.(type) {
	case nil:
		return nil, nil
	case []any:
		out := make([]string, 0, len(v))
		for _, item := range v {
			s, err := pyStr(item)
			if err != nil {
				return nil, err
			}
			out = append(out, s)
		}
		return out, nil
	case string:
		out := make([]string, 0, len(v))
		for _, r := range v {
			out = append(out, string(r))
		}
		return out, nil
	case map[string]any:
		out := make([]string, 0, len(v))
		for key := range v {
			out = append(out, key)
		}
		return out, nil
	case bool:
		if !v {
			return nil, nil
		}
	case int64:
		if v == 0 {
			return nil, nil
		}
	case float64:
		if v == 0 {
			return nil, nil
		}
	}
	return nil, ErrUnreadableRule
}

// pyStr is Python's str() for the scalar types a stored list can hold. A container inside
// the list is refused (departure E6).
func pyStr(value any) (string, error) {
	switch v := value.(type) {
	case string:
		return v, nil
	case int64:
		return strconv.FormatInt(v, 10), nil
	case float64:
		return PyFloatRepr(v), nil
	case bool:
		if v {
			return "True", nil
		}
		return "False", nil
	case nil:
		return "None", nil
	}
	return "", ErrUnreadableRule
}

// Evaluate answers one rule for one account (utils/omi_flags.py:99-109). platform is empty
// when the request carried none. bucket is the account's rollout position in [0, 1] for
// this key; the caller computes it, because hashing is not a decision.
func Evaluate(rule FlagRule, uid, platform string, bucket float64) Resolved {
	if len(rule.Platforms) > 0 && !slices.Contains(rule.Platforms, platform) {
		return Resolved{}
	}
	if !rule.Active || slices.Contains(rule.DenyUIDs, uid) {
		return Resolved{}
	}
	if !slices.Contains(rule.AllowUIDs, uid) {
		if rule.Rollout <= 0 {
			return Resolved{}
		}
		if rule.Rollout < 100 && bucket >= rule.Rollout/100 {
			return Resolved{}
		}
	}
	payload := rule.Payload
	if own, found := rule.UIDPayloads[uid]; found {
		payload = own
	}
	return Resolved{Enabled: true, Variant: rule.Variant, Payload: payload}
}

// RolloutBucket turns the first 15 hex digits of sha1("{key}.{uid}") into the account's
// rollout position, PostHog's formula (utils/omi_flags.py:93-96), so an imported cohort
// does not move. It returns NaN, which enables nobody below 100 %, for text that is not
// 15 hex digits.
func RolloutBucket(hex15 string) float64 {
	n, err := strconv.ParseUint(hex15, 16, 64)
	if err != nil || len(hex15) != 15 {
		return math.NaN()
	}
	return float64(n) / float64(0xFFFFFFFFFFFFFFF)
}

// text is a stored string field, or "" when the field is absent or another type.
func text(value any) string {
	if s, isString := value.(string); isString {
		return s
	}
	return ""
}
