package usagequotastore

import (
	"errors"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

// sum is database/user_usage.py get_monthly_chat_usage's questions and cost_usd.
// Python raises (a 500) wherever its int() or float() would; the per-plan report it
// also builds is not on this route's wire, so only its raising shapes are kept.
type sum struct {
	questions int64
	cost      float64
}

type row = map[string]any

func (s *sum) add(doc row) error {
	if err := checkPlanUsage(doc["plan_usage"]); err != nil {
		return err
	}
	_, flatRealtime := doc["desktop_chat_realtime.quota_questions"]
	_, nestedRealtime := asRow(doc["desktop_chat_realtime"])["quota_questions"]
	hasRealtime := flatRealtime || nestedRealtime
	_, flatBackend := doc["backend_chat.quota_questions"]
	_, nestedBackend := asRow(doc["backend_chat"])["quota_questions"]
	hasBackend := flatBackend || nestedBackend
	// Firestore returns a document's fields in key order, which is the order the
	// Python SDK's to_dict() iterates; float sums depend on it.
	keys := make([]string, 0, len(doc))
	for k := range doc {
		keys = append(keys, k)
	}
	slices.Sort(keys)
	for _, key := range keys {
		if err := s.field(key, doc[key], hasRealtime, hasBackend); err != nil {
			return err
		}
	}
	return nil
}

func (s *sum) field(key string, value any, hasRealtime, hasBackend bool) error {
	if m, ok := value.(row); ok {
		switch {
		case key == "desktop_chat":
			if err := s.addInt(orZero(m["quota_questions"])); err != nil {
				return err
			}
			return s.addFloat(orZero(m["cost_usd"]))
		case key == "desktop_chat_realtime" && !hasRealtime:
			return s.addInt(orZero(m["call_count"]))
		case key == "backend_chat":
			return s.addInt(orZero(m["quota_questions"]))
		}
		return nil
	}
	switch value.(type) {
	case bool, int64, float64:
	default:
		return nil
	}
	switch {
	case strings.HasPrefix(key, "desktop_chat"):
		switch {
		case key == "desktop_chat.quota_questions", key == "desktop_chat_realtime.call_count" && !hasRealtime:
			return s.addInt(value)
		case strings.HasSuffix(key, ".cost_usd"):
			return s.addFloat(value)
		}
	case key == "backend_chat.quota_questions",
		strings.HasPrefix(key, "chat.") && strings.HasSuffix(key, ".call_count") && !hasBackend:
		return s.addInt(value)
	}
	return nil
}

func (s *sum) addInt(v any) error {
	n, err := pyInt(v)
	s.questions += n
	return err
}

func (s *sum) addFloat(v any) error {
	f, err := pyFloat(v)
	s.cost += f
	return err
}

// checkPlanUsage raises exactly where _plan_data_questions, the _metadata counters and
// _accumulate_plan_data would.
func checkPlanUsage(value any) error {
	plans, ok := value.(row)
	if !ok {
		return nil
	}
	for _, raw := range plans {
		data, ok := raw.(row)
		if !ok {
			continue
		}
		if err := checkTree(data); err != nil {
			return err
		}
		meta := asRow(data["_metadata"])
		for _, key := range []string{"cost_status_counts", "cost_exclusions"} {
			for _, count := range asRow(meta[key]) {
				if _, err := pyInt(orZero(count)); err != nil {
					return err
				}
			}
		}
	}
	return nil
}

// intLeaf names the counters _plan_data_questions and _accumulate_plan_data pass to int().
func intLeaf(key string) bool {
	switch key {
	case "quota_questions", "input_tokens", "output_tokens", "total_tokens",
		"transcription_seconds", "words_transcribed", "insights_gained", "memories_created", "speech_seconds":
		return true
	}
	return false
}

func checkTree(tree row) error {
	for key, child := range tree {
		if key == "_metadata" {
			continue
		}
		if sub, ok := child.(row); ok {
			if err := checkTree(sub); err != nil {
				return err
			}
			continue
		}
		var err error
		switch {
		case intLeaf(key):
			_, err = pyInt(orZero(child))
		case key == "cost_usd":
			_, err = pyFloat(orZero(child))
		}
		if err != nil {
			return err
		}
	}
	return nil
}

// orZero is Python's `x or 0`: every falsy value becomes 0.
func orZero(v any) any {
	switch x := v.(type) {
	case nil:
		return int64(0)
	case bool:
		if !x {
			return int64(0)
		}
	case int64:
		if x == 0 {
			return int64(0)
		}
	case float64:
		if x == 0 {
			return int64(0)
		}
	case string:
		if x == "" {
			return int64(0)
		}
	case []byte:
		if len(x) == 0 {
			return int64(0)
		}
	case []any:
		if len(x) == 0 {
			return int64(0)
		}
	case row:
		if len(x) == 0 {
			return int64(0)
		}
	}
	return v
}

var (
	pyIntText   = regexp.MustCompile(`^[+-]?\d+(_\d+)*$`)
	pyFloatText = regexp.MustCompile(`(?i)^[+-]?((\d+(_\d+)*)?\.?\d+(_\d+)*(e[+-]?\d+(_\d+)*)?|\d+(_\d+)*\.(e[+-]?\d+(_\d+)*)?|inf|infinity|nan)$`)
)

// pyInt is Python's int(v) for a Firestore value.
func pyInt(v any) (int64, error) {
	switch x := v.(type) {
	case bool:
		if x {
			return 1, nil
		}
		return 0, nil
	case int64:
		return x, nil
	case float64:
		return truncate(x)
	case string:
		return parseInt(x)
	case []byte:
		return parseInt(string(x))
	}
	return 0, errMalformed
}

// pyFloat is Python's float(v) for a Firestore value.
func pyFloat(v any) (float64, error) {
	switch x := v.(type) {
	case bool:
		if x {
			return 1, nil
		}
		return 0, nil
	case int64:
		return float64(x), nil
	case float64:
		return x, nil
	case string:
		return parseFloat(x)
	case []byte:
		return parseFloat(string(x))
	}
	return 0, errMalformed
}

func truncate(f float64) (int64, error) {
	if math.IsNaN(f) || math.IsInf(f, 0) {
		return 0, errMalformed
	}
	return int64(f), nil
}

func parseInt(s string) (int64, error) {
	s = strings.TrimSpace(s)
	if !pyIntText.MatchString(s) {
		return 0, errMalformed
	}
	n, err := strconv.ParseInt(strings.ReplaceAll(s, "_", ""), 10, 64)
	if err != nil {
		return 0, errMalformed
	}
	return n, nil
}

func parseFloat(s string) (float64, error) {
	s = strings.TrimSpace(s)
	if !pyFloatText.MatchString(s) {
		return 0, errMalformed
	}
	f, err := strconv.ParseFloat(strings.ReplaceAll(s, "_", ""), 64)
	if err != nil && !errors.Is(err, strconv.ErrRange) {
		return 0, errMalformed
	}
	return f, nil
}

// pyRound4 is Python's round(x, 4).
func pyRound4(x float64) float64 {
	r, err := strconv.ParseFloat(strconv.FormatFloat(x, 'f', 4, 64), 64)
	if err != nil {
		return x
	}
	return r
}
