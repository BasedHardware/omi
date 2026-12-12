package edge

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const retiredBody = `{"detail":{"error":"feature_retired"}}`

func TestHealthAnswersOKOnGetAndHead(t *testing.T) {
	t.Parallel()
	for _, method := range []string{"GET", "HEAD"} {
		if res := newRig(t).do(method, "/v1/health", request{}); res.status != 200 || res.body != `{"status":"ok"}` {
			t.Errorf("%s /v1/health = %d %s", method, res.status, res.body)
		}
	}
}

func TestEveryRetiredContractAnswers410FeatureRetiredNoStore(t *testing.T) {
	t.Parallel()
	cases := []struct {
		method, pattern string
		req             request
	}{
		{"GET", "/v1/jit/knowledge-ledger/prompt-snapshot", request{}},
		{"GET", "/v1/jit/knowledge-ledger/mirror-snapshot", request{query: map[string][]string{"cursor": {"old"}, "page_size": {"25"}}}},
		{"GET", "/v1/jit/rollout-decision", request{}},
		{"GET", "/v1/jit/trigger-snapshot", request{}},
		{"POST", "/v1/jit/trigger-feedback", request{body: `{"any":"thing"}`}},
		{"POST", "/v1/jit/proactivity/reservations", request{body: `{"any":"thing"}`}},
		{"POST", "/v3/memories/{memory_id}/use", request{path: map[string]string{"memory_id": "old-memory"}, body: `{}`}},
		{"GET", "/v1/frame-requests/temporary/{request_id}/image", request{
			path: map[string]string{"request_id": "old-request"}, query: map[string][]string{"account_generation": {"2"}},
		}},
	}
	for _, c := range cases {
		res := newRig(t).do(c.method, c.pattern, c.req)
		if res.status != 410 || res.body != retiredBody || res.header["Cache-Control"] != "no-store" || res.reason != ReasonFeatureRetired {
			t.Errorf("%s %s = %d %s %v (%s)", c.method, c.pattern, res.status, res.body, res.header, res.reason)
		}
	}
}

func TestRetiredPostRoutesAnswer410WhateverTheBody(t *testing.T) {
	t.Parallel()
	for _, body := range []string{"", "not json", "[1,2", `{"a":1}`} {
		res := newRig(t).do("POST", "/v1/jit/trigger-feedback", request{body: body})
		if res.status != 410 || res.body != retiredBody {
			t.Errorf("body %q = %d %s; the body is never read", body, res.status, res.body)
		}
	}
}

func TestRetiredContractsStillValidateTheirDeclaredQueryParameters(t *testing.T) {
	t.Parallel()
	res := newRig(t).do("GET", "/v1/jit/knowledge-ledger/mirror-snapshot", request{query: map[string][]string{"page_size": {"abc"}}})
	if res.status != 422 || !equal(issues(t, res.body), []string{`int_parsing@["query","page_size"]`}) {
		t.Errorf("page_size=abc = %d %s", res.status, res.body)
	}
	res = newRig(t).do("GET", "/v1/frame-requests/temporary/{request_id}/image", request{query: map[string][]string{"account_generation": {"two"}}})
	if res.status != 422 || !equal(issues(t, res.body), []string{`int_parsing@["query","account_generation"]`}) {
		t.Errorf("account_generation=two = %d %s", res.status, res.body)
	}
}

func TestFeedIsDisabledAndEmptyWithTheServerTime(t *testing.T) {
	t.Parallel()
	res := newRig(t).do("GET", "/v1/proactivity/feed", request{query: map[string][]string{"limit": {"50"}, "cursor": {"abc"}}})
	want := `{"schema_version":1,"enabled":false,"items":[],"next_cursor":"","has_more":false,"server_time":"2026-12-10T22:00:00.123456Z"}`
	if res.status != 200 || res.body != want {
		t.Fatalf("feed = %d %s", res.status, res.body)
	}
}

func TestFeedValidatesLimitAndCursor(t *testing.T) {
	t.Parallel()
	res := newRig(t).do("GET", "/v1/proactivity/feed", request{query: map[string][]string{
		"limit": {"0"}, "cursor": {strings.Repeat("c", 1025)},
	}})
	want := []string{`greater_than_equal@["query","limit"]`, `string_too_long@["query","cursor"]`}
	if res.status != 422 || res.reason != apix.ReasonInvalidRequest || !equal(issues(t, res.body), want) {
		t.Fatalf("feed = %d %s", res.status, res.body)
	}
}

const goodOutcome = `{"event_id":"6f1c2a54-3f0e-4a57-9a3e-2b1f0c9d8e7a","action":"shown","surface":"ios","channel":"feed"}`

func TestOutcomeIsAcknowledgedAndNothingIsRecorded(t *testing.T) {
	t.Parallel()
	res := newRig(t).do("POST", "/v1/proactivity/items/{item_id}/outcomes", request{
		path: map[string]string{"item_id": "item-1"}, header: map[string]string{"Content-Type": "application/json"}, body: goodOutcome,
	})
	if res.status != 200 || res.body != `{"item_id":"item-1","recorded":false,"acted_24h":false,"negative":false}` {
		t.Fatalf("outcome = %d %s", res.status, res.body)
	}
}

func TestOutcomeRefusesAnInvalidBodyAsFastAPIDoes(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name, contentType, body string
		reason                  apix.Reason
		want                    []string
	}{
		{"a missing field and an extra one", "application/json", `{"event_id":"6f1c2a54-3f0e-4a57-9a3e-2b1f0c9d8e7a","action":"shown","surface":"ios","x":1}`,
			apix.ReasonInvalidRequest, []string{`missing@["body","channel"]`, `extra_forbidden@["body","x"]`}},
		{"no body", "application/json", "", apix.ReasonInvalidRequest, []string{`missing@["body"]`}},
		{"a body that is not JSON", "application/json", "{", apix.ReasonBadJSON, []string{`json_invalid@["body",1]`}},
		{"a body sent as text", "text/plain", goodOutcome, apix.ReasonInvalidRequest, []string{`model_attributes_type@["body"]`}},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			res := newRig(t).do("POST", "/v1/proactivity/items/{item_id}/outcomes", request{
				path: map[string]string{"item_id": "item-1"}, header: map[string]string{"Content-Type": c.contentType}, body: c.body,
			})
			if res.status != 422 || res.reason != c.reason || !equal(issues(t, res.body), c.want) {
				t.Fatalf("outcome = %d %s %s", res.status, res.reason, res.body)
			}
		})
	}
}
