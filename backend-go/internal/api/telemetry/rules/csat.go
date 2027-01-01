package rules

import (
	"math"
	"strings"
)

// CSAT limits and defaults (backend/database/csat.py).
const (
	CSATAppVersionMax = 32
	CSATCommentMax    = 500

	csatDefaultTitle    = "How would you rate Omi Desktop?"
	csatDefaultThankYou = "Thank you!"
	csatDefaultReferCTA = "Enjoying Omi? Give a friend a free month."
)

// CSATConfig is the product CSAT configuration served to clients.
type CSATConfig struct {
	Enabled           bool
	Title             string
	Body              string
	ThankYouText      string
	ReferCTAText      string
	QuestionThreshold int64
	CommentMaxScore   int64
	Revision          int64
}

// DefaultCSATConfig is what a missing or unreadable configuration document means.
func DefaultCSATConfig() CSATConfig {
	return CSATConfig{
		Enabled: true, Title: csatDefaultTitle, ThankYouText: csatDefaultThankYou, ReferCTAText: csatDefaultReferCTA,
		QuestionThreshold: 3, CommentMaxScore: 3,
	}
}

// NormalizeCSATConfig is normalize_config: a stored, possibly hand-edited document coerced
// to the client shape. Unknown or out-of-range fields fall back or clamp; it never fails.
// doc holds Firestore values (string, bool, int64, float64, nil).
func NormalizeCSATConfig(doc map[string]any) CSATConfig {
	text := func(field, fallback string) string {
		if value, ok := doc[field].(string); ok && strings.TrimSpace(value) != "" {
			return strings.TrimSpace(value)
		}
		return fallback
	}
	enabled := true
	if flag, ok := doc["enabled"].(bool); ok && !flag {
		enabled = false
	}
	return CSATConfig{
		Enabled:           enabled,
		Title:             text("title", csatDefaultTitle),
		Body:              text("body", ""),
		ThankYouText:      text("thank_you_text", csatDefaultThankYou),
		ReferCTAText:      text("refer_cta_text", csatDefaultReferCTA),
		QuestionThreshold: clampedInt(doc["question_threshold"], 3, 1, 50),
		CommentMaxScore:   clampedInt(doc["comment_max_score"], 3, 1, 5),
		Revision:          clampedInt(doc["revision"], 0, 0, 1_000_000_000),
	}
}

// clampedInt is _clamped_int: int(raw) clamped to [low, high], or the default when Python's
// int() would raise.
func clampedInt(raw any, fallback, low, high int64) int64 {
	var value int64
	switch v := raw.(type) {
	case int64:
		value = v
	case int:
		value = int64(v)
	case float64:
		if math.IsNaN(v) || math.IsInf(v, 0) {
			return fallback
		}
		// Python converts finite floats to arbitrary precision integers before clamping.
		value = int64(max(float64(low), min(float64(high), v)))
	case bool:
		if v {
			value = 1
		}
	case string:
		parsed, ok := PythonInt(v)
		if !ok {
			return fallback
		}
		value = parsed
	default:
		return fallback
	}
	return max(low, min(high, value))
}

// InCSATPlatforms reports membership of PLATFORMS.
func InCSATPlatforms(v string) bool {
	switch v {
	case "android", "ios", "macos", "windows":
		return true
	}
	return false
}

// CSATRatingRequest is a field-valid rating body.
type CSATRatingRequest struct {
	Platform   string
	AppVersion string
	Score      int64
	Comment    string
	Revision   int64
}

// CSATRating is the rating document to create, without its creation time.
type CSATRating struct {
	UID        string
	Platform   string
	AppVersion string
	Score      int64
	Comment    string
	Revision   int64
}

// DocID is the rating's document id: one per user per platform.
func (r CSATRating) DocID() string { return r.Platform + "_" + r.UID }

// CSATRatingCheck is the route's validation: the 400 detail of the first failure, or "".
func CSATRatingCheck(r CSATRatingRequest) string {
	switch {
	case !InCSATPlatforms(r.Platform):
		return "platform must be one of ['android', 'ios', 'macos', 'windows']"
	case r.Score < 1 || r.Score > 5:
		return "score must be between 1 and 5"
	case r.Revision < 0:
		return "revision must be >= 0"
	}
	return ""
}

// BuildCSATRating trims and clamps the request and drops the comment when the score is
// above the configured comment threshold (the server decides, whatever the client sent).
func BuildCSATRating(uid string, r CSATRatingRequest, config CSATConfig) CSATRating {
	comment := PythonTruncate(strings.TrimSpace(r.Comment), CSATCommentMax)
	if r.Score > config.CommentMaxScore {
		comment = ""
	}
	return CSATRating{
		UID: uid, Platform: r.Platform,
		AppVersion: PythonTruncate(strings.TrimSpace(r.AppVersion), CSATAppVersionMax),
		Score:      r.Score, Comment: comment, Revision: max(0, r.Revision),
	}
}
