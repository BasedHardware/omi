package memorystore

import (
	"errors"
	"time"
	"unicode/utf8"
)

var errReviewValue = errors.New("invalid persisted review response value")

// reviewValue applies Python's JSON representation of Firestore values in response extras.
func reviewValue(value any) (any, error) {
	switch v := value.(type) {
	case nil, string, bool, int, int64, float64, []string:
		return v, nil
	case time.Time:
		at := v.UTC().Truncate(time.Microsecond)
		if at.Nanosecond() == 0 {
			return at.Format(time.RFC3339), nil
		}
		return at.Format("2006-01-02T15:04:05.000000Z"), nil
	case []byte:
		if !utf8.Valid(v) {
			return nil, errReviewValue
		}
		return string(v), nil
	case []any:
		for i, item := range v {
			encoded, err := reviewValue(item)
			if err != nil {
				return nil, err
			}
			v[i] = encoded
		}
		return v, nil
	case map[string]any:
		for key, item := range v {
			encoded, err := reviewValue(item)
			if err != nil {
				return nil, err
			}
			v[key] = encoded
		}
		return v, nil
	default:
		return nil, errReviewValue
	}
}
