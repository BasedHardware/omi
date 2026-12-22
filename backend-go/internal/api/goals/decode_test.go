package goals

import (
	"encoding/json"
	"net/url"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func input(body string, query url.Values, headers map[string]string) apix.Input {
	return apix.Input{
		Body:   []byte(body),
		Path:   func(string) string { return "g1" },
		Query:  func(key string) []string { return query[key] },
		Header: func(key string) string { return headers[key] },
	}
}

func TestCreateDecodesReleasedAliases(t *testing.T) {
	t.Parallel()
	in := input(`{"title":" Walk ","description":"Outside","goal_type":"numeric","target_value":"4","source":"onboarding_typed","success_criteria":[" daily "," "]}`, nil, nil)
	w, err := decodeWrite(in, Create, true, false)
	if err != nil {
		t.Fatal(err)
	}
	if w.Fields["title"] != "Walk" || w.Fields["desired_outcome"] != "Outside" || w.Fields["source"] != "user" {
		t.Fatalf("create = %v", w.Fields)
	}
	metric, ok := w.Fields["metric"].(Document)
	if !ok || metric["target"] != 4.0 || metric["current"] != 0.0 {
		t.Fatalf("metric = %v", w.Fields["metric"])
	}
}

func TestDecodeRefusesInvalidCommands(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name   string
		op     Command
		body   string
		status int
	}{
		{"empty patch", Patch, `{}`, 400},
		{"null title", Patch, `{"title":null}`, 422},
		{"blank title", Create, `{"title":"  "}`, 422},
		{"contradictory metric", Create, `{"title":"x","metric":{"type":"numeric","current":1,"target":2,"min":5,"max":4}}`, 422},
		{"nonfinite metric", Create, `{"title":"x","target_value":"NaN"}`, 422},
		{"focus bounds", Focus, `{"focus_rank":5}`, 422},
		{"lifecycle requires disposition", Lifecycle, `{"status":"paused"}`, 422},
		{"invalid evidence scope", Append, `{"kind":"evidence","summary":"x","evidence_refs":[{"kind":"local_screen","scope":"canonical","id":"e1"}]}`, 422},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			_, err := decodeWrite(input(tc.body, nil, nil), tc.op, true, false)
			if err == nil || err.Status != tc.status {
				t.Fatalf("error = %v, want %d", err, tc.status)
			}
		})
	}
}

func TestDateAndHeaderValidation(t *testing.T) {
	t.Parallel()
	if _, err := decodeRead(input("", url.Values{"date": {"2026-02-29"}}, nil), Scores); err == nil {
		t.Fatal("accepted a nonexistent date")
	}
	if _, err := decodeRead(input("", url.Values{"days": {"366"}}, nil), History); err == nil {
		t.Fatal("accepted out-of-range history")
	}
	if _, err := decodeWrite(input("", nil, map[string]string{"Idempotency-Key": "x", "X-Account-Generation": "-1"}), Unfocus, false, true); err == nil {
		t.Fatal("accepted a negative generation")
	}
}

func TestCreateNormalizesOutcome(t *testing.T) {
	t.Parallel()
	headers := map[string]string{"Idempotency-Key": "key", "X-Account-Generation": "0"}
	for _, canonical := range []bool{false, true} {
		for _, tc := range []struct{ body, want string }{
			{`{"title":" Walk ","desired_outcome":"  ","description":"Ignored"}`, "Walk"},
			{`{"title":" Walk ","description":""}`, "Walk"},
			{`{"title":" Walk ","desired_outcome":" Outside "}`, "Outside"},
			{`{"title":" Walk ","desired_outcome":null,"description":" Park "}`, "Park"},
		} {
			w, err := decodeWrite(input(tc.body, nil, headers), Create, true, canonical)
			if err != nil || w.Fields["desired_outcome"] != tc.want {
				t.Errorf("canonical=%t body=%s: outcome=%q err=%v, want %q", canonical, tc.body, w.Fields["desired_outcome"], err, tc.want)
			}
		}
	}
}

func TestReadLimitWire(t *testing.T) {
	t.Parallel()
	q := url.Values{"days": {"0", " 365.0 "}}
	if r, err := decodeRead(input("", q, nil), History); err != nil || r.Limit != 365 {
		t.Fatalf("history: %+v %v", r, err)
	}
	q.Set("limit", "501")
	_, issue := decodeRead(input("", q, nil), Events)
	if issue == nil || issue.Status != 422 {
		t.Fatalf("events: %v", issue)
	}
	body, err := json.Marshal(issue.Detail)
	if err != nil || !strings.Contains(string(body), "\"input\":\"501\"") || !strings.Contains(string(body), "\"ctx\":{\"le\":500}") {
		t.Fatalf("detail: %s %v", body, err)
	}
}

func TestReadMeasurementTypes(t *testing.T) {
	t.Parallel()
	got, err := json.Marshal(readWire([]Document{{
		"current_value": 2.0, "metric": Document{"target": 5.0}, "score": 0.0,
		"total_tasks": 2, "value": 1.25,
	}}))
	if err != nil || string(got) != `[{"current_value":2.0,"metric":{"target":5.0},"score":0.0,"total_tasks":2,"value":1.25}]` {
		t.Fatalf("goal read = %s, %v", got, err)
	}
}
