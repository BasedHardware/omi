package convwrite

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Mutation is an immutable offline edit against a Firestore update time.
type Mutation struct {
	ID, ClientID string
	Base         time.Time
	Operation    map[string]any
}

var (
	mutationID = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._:-]*$`)
	// ErrReceipt identifies an unreadable committed acknowledgement.
	ErrReceipt = errors.New("mutation receipt unavailable")
)

func mutation(w Writer) apix.HandlerFunc {
	return apix.Typed(decodeMutation, func(ctx context.Context, c apix.Call, m Mutation) (map[string]any, error) {
		out, err := w.Mutate(ctx, c, m)
		if errors.Is(err, ErrReceipt) {
			return nil, &apix.Error{Reason: "conversation_edit", Status: 503, Detail: "Conversation mutation acknowledgement unavailable"}
		}
		if err != nil {
			return nil, editError(err)
		}
		return out, nil
	}, func(out map[string]any) apix.Output {
		status := 200
		if out["status"] == "conflict" {
			status = 409
		}
		return apix.Output{Status: status, Body: out}
	})
}

func decodeMutation(in apix.Input) (Mutation, *apix.Error) {
	m := Mutation{ID: in.Path("conversation_id")}
	var v any
	if len(in.Body) > 0 && json.Unmarshal(bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf}), &v) != nil {
		v = string(in.Body)
	}
	if v == nil {
		return m, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	var issues bodyIssues
	obj := issues.object(v)
	if obj == nil {
		return m, apix.Invalid(issues...)
	}
	const key = "client_mutation_id"
	issues.text(obj, key, 128)
	if id, ok := obj[key].(string); ok && len(issues) == 0 {
		m.ClientID = id
		if !mutationID.MatchString(id) {
			issues.add("string_pattern_mismatch", "String should match pattern '"+mutationID.String()+"'", id, map[string]any{"pattern": mutationID.String()}, key)
		}
	}
	m.Base = issues.timestamp(obj, "base_revision")
	m.Operation = issues.operation(obj)
	issues.extras(obj, []string{key, "operation", "base_revision"})
	if len(issues) > 0 {
		return m, apix.Invalid(issues...)
	}
	return m, nil
}

func (s *bodyIssues) timestamp(obj map[string]any, k string) time.Time {
	v, ok := obj[k]
	if !ok {
		s.add("missing", "Field required", obj, nil, k)
		return time.Time{}
	}
	var raw string
	switch x := v.(type) {
	case float64:
		raw = strconv.FormatFloat(x, 'f', -1, 64)
	case string:
		raw = x
	default:
		s.add("datetime_type", "Input should be a valid datetime", v, nil, k)
		return time.Time{}
	}
	if why := dateError(raw); why != "" {
		s.add("datetime_from_date_parsing", "Input should be a valid datetime or date, "+why, v, map[string]any{"error": why}, k)
		return time.Time{}
	}
	if n, err := strconv.ParseFloat(raw, 64); err == nil {
		if math.Abs(n) > 2e10 {
			n /= 1000
		}
		sec, frac := math.Modf(n)
		return time.Unix(int64(sec), int64(math.Round(frac*1e6))*1000).UTC()
	}
	return parseCalendar(raw)
}

func parseCalendar(raw string) time.Time {
	canonical := strings.ToUpper(strings.Replace(raw, " ", "T", 1))
	for _, layout := range []string{time.RFC3339, time.DateOnly, "2006-01-02T15:04:05", "2006-01-02T15:04:05Z0700", "2006-01-02T15:04Z07:00", "2006-01-02T15:04Z0700", "2006-01-02T15:04"} {
		if value, err := time.Parse(layout, canonical); err == nil {
			return value.UTC().Truncate(time.Microsecond)
		}
	}
	return time.Time{}
}

func (s *bodyIssues) extras(m map[string]any, keys []string, path ...any) {
	for _, k := range slices.Sorted(maps.Keys(m)) {
		if !slices.Contains(keys, k) {
			s.add("extra_forbidden", "Extra inputs are not permitted", m[k], nil, append(slices.Clone(path), k)...)
		}
	}
}

func (s *bodyIssues) operation(obj map[string]any) map[string]any {
	const k = "operation"
	v, ok := obj[k]
	if !ok {
		s.add("missing", "Field required", obj, nil, k)
		return nil
	}
	op := s.object(v, k)
	if op == nil {
		return nil
	}
	tag, ok := op["type"]
	if !ok {
		s.add("union_tag_not_found", "Unable to extract tag using discriminator 'type'", op, map[string]any{"discriminator": "'type'"}, k)
		return nil
	}
	switch tag {
	case "set_title":
		s.text(op, "title", 256, k, tag)
		s.extras(op, []string{"type", "title"}, k, tag)
	case "set_starred":
		if flag, ok := op["starred"]; !ok {
			s.add("missing", "Field required", op, nil, k, tag, "starred")
		} else if _, valid := flag.(bool); !valid {
			s.add("bool_type", "Input should be a valid boolean", flag, nil, k, tag, "starred")
		}
		s.extras(op, []string{"type", "starred"}, k, tag)
	default:
		const choices = "'set_title', 'set_starred'"
		label := fmt.Sprint(tag)
		s.add("union_tag_invalid", "Input tag '"+label+"' found using 'type' does not match any of the expected tags: "+choices, op, map[string]any{"discriminator": "'type'", "expected_tags": choices, "tag": label}, k)
	}
	return op
}
