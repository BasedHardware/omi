package rules

import (
	"strconv"
	"strings"
)

// Review is one stored review that the wire model accepts.
type Review struct {
	UID         string
	RatedAt     Stamp
	Score       float64
	Text        string
	Username    *string
	Response    *string
	RespondedAt *Stamp
}

// ReviewEntry is one member of an app's stored reviews object, in stored order.
type ReviewEntry struct {
	// Reviewer is the object key: the reviewer's uid.
	Reviewer string
	Fields   map[string]any
}

// ClampScore reads a stored review score for the rating average. Reviews are a 0 to 5
// scale; a drifted value is clamped and one that is not a number counts as 0.
func ClampScore(v any) float64 {
	score, ok := number(v)
	if !ok {
		return 0
	}
	return min(5, max(0, score))
}

func number(v any) (float64, bool) {
	switch value := v.(type) {
	case float64:
		return value, true
	case int64:
		return float64(value), true
	case bool:
		if value {
			return 1, true
		}
		return 0, true
	case string:
		parsed, err := strconv.ParseFloat(strings.TrimSpace(value), 64)
		return parsed, err == nil
	default:
		return 0, false
	}
}

// Rating is the mean of the clamped scores, summed in stored order, and their count. An
// app with no review has no average.
func Rating(entries []ReviewEntry) (average *float64, count int) {
	if len(entries) == 0 {
		return nil, 0
	}
	sum := 0.0
	for _, entry := range entries {
		sum += ClampScore(entry.Fields["score"])
	}
	mean := sum / float64(len(entries))
	return &mean, len(entries)
}

// HasText reports whether a stored review has review text: only those are listed.
func HasText(entry ReviewEntry) bool {
	text, ok := entry.Fields["review"].(string)
	return ok && text != ""
}

// BuildReview validates one stored review against the wire model: a uid, a parsable
// rated_at, a numeric score and review text are required; username, response and
// responded_at are optional. ok is false for a review the model refuses.
func BuildReview(fields map[string]any) (review Review, ok bool) {
	uid, hasUID := fields["uid"].(string)
	text, hasText := fields["review"].(string)
	ratedAt, hasRated := ParseStamp(fields["rated_at"])
	score, hasScore := number(fields["score"])
	if _, isBool := fields["score"].(bool); !hasUID || !hasText || !hasRated || !hasScore || isBool {
		return Review{}, false
	}
	review = Review{UID: uid, RatedAt: ratedAt, Score: score, Text: text}
	if review.Username, ok = optionalText(fields["username"]); !ok {
		return Review{}, false
	}
	if review.Response, ok = optionalText(fields["response"]); !ok {
		return Review{}, false
	}
	if raw := fields["responded_at"]; raw != nil {
		responded, parsed := ParseStamp(raw)
		if !parsed {
			return Review{}, false
		}
		review.RespondedAt = &responded
	}
	return review, true
}

func optionalText(v any) (*string, bool) {
	switch value := v.(type) {
	case nil:
		return nil, true
	case string:
		return &value, true
	default:
		return nil, false
	}
}
