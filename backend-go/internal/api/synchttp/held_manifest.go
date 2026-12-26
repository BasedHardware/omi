package synchttp

import (
	"context"
	"math"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// HeldPath is the root of the held recording routes.
const HeldPath = local + "/held-audio"

// HeldJob is a metadata projection, with an empty entry for a filtered
// index hit. A page cursor depends on the raw count and the last visible job.
type HeldJob struct {
	ID   string
	Data map[string]any
}

// HeldPage returns a single bounded page for the authenticated owner.
type HeldPage func(context.Context, apix.Call, int, float64, string) ([]HeldJob, error)

// HeldManifest supplies neither the WAV reader nor the transcript commit port.
func HeldManifest(stage string, page HeldPage, failures func(int, int)) apix.Unit {
	policy := heldPolicy()
	policy.Headers = []string{"X-Omi-Held-Failures"}
	route := apix.Route{Method: "GET", Pattern: HeldPath, Policy: policy}
	if page != nil {
		route.Handle = apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil }, func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
			limit, invalidLimit := heldLimit(in)
			if invalidLimit != nil {
				return output{}, invalidLimit
			}
			if stage != "dev" && stage != "prod" {
				return detail(503, "held_replay_stage_unavailable"), nil
			}
			if len(in.Query("cursor")) == 0 && failures != nil {
				recordHeldFailures(in.Header("X-Omi-Held-Failures"), failures)
			}
			capture, segment, ok := heldCursor(query(in, "cursor"))
			if !ok {
				return detail(400, "invalid_cursor"), nil
			}
			rows, err := page(ctx, c, limit, capture, segment)
			if err != nil {
				return output{}, err
			}
			return heldResponse(rows, limit), nil
		}, func(o output) output { return o })
	}
	return apix.Unit{Name: "synchttp-held-manifest", Reasons: []apix.Reason{"sync_response"}, Routes: []apix.Route{route}}
}

var heldFailures = regexp.MustCompile(`^[0-9]{1,4}(,[0-9]{1,4}){3}$`)

func recordHeldFailures(raw string, add func(int, int)) {
	if !heldFailures.MatchString(raw) {
		return
	}
	for i, s := range strings.Split(raw, ",") {
		if n, err := strconv.Atoi(s); err == nil && n > 0 {
			add(i, n)
		}
	}
}

func heldLimit(in apix.Input) (int, *apix.Error) {
	if len(in.Query("limit")) == 0 {
		return 50, nil
	}
	n, issues := apix.QueryInt(in, "limit")
	if len(issues) > 0 {
		return 0, apix.Invalid(issues...)
	}
	if n >= 1 && n <= 100 {
		return n, nil
	}
	raw, _ := apix.QueryString(in, "limit")
	issue := apix.Issue{Loc: []any{"query", "limit"}, Input: raw, Type: "less_than_equal", Msg: "Input should be less than or equal to 100", Context: fields{"le": 100}}
	if n < 1 {
		issue.Type = "greater_than_equal"
		issue.Msg = "Input should be greater than or equal to 1"
		issue.Context = fields{"ge": 1}
	}
	return 0, apix.Invalid(issue)
}

func heldCursor(raw string) (float64, string, bool) {
	if strings.TrimSpace(raw) == "" {
		return 0, "", true
	}
	stamp, id, ok := strings.Cut(raw, ":")
	stamp = strings.TrimSpace(stamp)
	if !ok || id == "" || strings.ContainsAny(stamp, "xX") {
		return 0, "", false
	}
	capture, err := strconv.ParseFloat(stamp, 64)
	return capture, id, err == nil && !math.IsInf(capture, 0) && !math.IsNaN(capture)
}

func heldTimestamp(value float64) string {
	// Python's str(float) uses fixed notation for exponents from -4 to 15.
	if v := math.Abs(value); v >= 1e16 || v != 0 && v < 1e-4 {
		return strconv.FormatFloat(value, 'e', -1, 64)
	}
	s := strconv.FormatFloat(value, 'f', -1, 64)
	if !strings.Contains(s, ".") {
		s += ".0"
	}
	return s
}

func heldNumber(raw any) float64 {
	switch v := raw.(type) {
	case float64:
		return v
	case int64:
		return float64(v)
	case string:
		if n, err := strconv.ParseFloat(strings.TrimSpace(v), 64); err == nil {
			return n
		}
	}
	return 0
}

func heldText(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}

func heldMap(v any) fields {
	if m, ok := v.(fields); ok {
		return m
	}
	return nil
}

func heldOrigin(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case int64:
		return x != 0
	case float64:
		return x != 0
	case string:
		return x != ""
	case fields:
		return len(x) > 0
	case []any:
		return len(x) > 0
	}
	return true
}

func heldOptional(v any) any {
	if s := heldText(v); s != "" {
		return s
	}
	return nil
}

func heldResponse(rows []HeldJob, limit int) output {
	units := make([]fields, 0, len(rows))
	var next any
	for _, row := range rows {
		if row.ID == "" {
			continue
		}
		job := row.Data
		binding := heldMap(job["projection_binding"])
		policy := heldMap(job["policy"])
		record := heldOrigin(binding["record_origin"])
		role := heldText(policy["source_role"])
		if role == "" {
			role = "backend-sync"
			if record {
				role = "admission"
			}
		}
		language := heldText(binding["language"])
		if language == "" {
			language = heldText(job["overflow_language"])
		}
		if language == "" {
			language = "en"
		}
		var target any
		if record {
			target = heldOptional(job["conversation_id"])
		}
		capture := heldNumber(job["capture_at"])
		units = append(units, fields{"segment_id": row.ID, "capture_at": apix.Float(capture), "duration_seconds": apix.Float(heldNumber(job["duration_seconds"])), "source_role": role, "record_origin": record, "target_conversation_id": target, "job_id": heldOptional(binding["job_id"]), "language": language})
		if len(rows) == limit {
			next = heldTimestamp(capture) + ":" + row.ID
		}
	}
	return reply(200, fields{"units": units, "next_cursor": next})
}

func heldPolicy() apix.Policy {
	rate := apix.RateLimit{Name: "sync:held_local_replay", Subject: apix.SubjectUID, Max: 120, Window: time.Minute, Outage: apix.OutageRefuse}
	policy := apix.FirstPartyReadPolicy(apix.DomainConversations, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, rate)
	policy.BYOK = apix.BYOKRecovery
	return policy
}
