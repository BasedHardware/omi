package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"sort"
	"strconv"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gatewayproviders/providertest"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/gatewaytest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// The oracle: every case in parity/corpus/gateway was driven through the real Python gateway
// (llm_gateway.main:app, on the Firestore emulator, its real OpenAI-compatible provider
// class pointed at a loopback stub) by
// backend-go/parity/go_port_vectors/gateway_http/record_python.py. This test drives the same
// cases through the Go unit and compares status, body bytes, protocol headers, provider
// calls, ledger attempts, rollups, claim states and stored results.
//
// The Go side uses the table resolver, not the policy plane, so what is compared is this
// unit and its adapters; the lanes below mirror the two Python lanes the cases use (one
// provider, one attempt).

const (
	recordedPath = "../../parity/go_port_vectors/gateway_http/recorded/python_recorded.json"
	corpusDir    = "../../parity/corpus/gateway"
)

type recordedCase struct {
	duplicateMismatch bool
	Status            int               `json:"status"`
	Headers           map[string]string `json:"headers"`
	Body              string            `json:"body"`
	ProviderCalls     []string          `json:"provider_calls"`
	Attempts          []map[string]any  `json:"attempts"`
	UserDays          int               `json:"user_days"`
	Claims            []map[string]any  `json:"claims"`
	Results           int               `json:"results"`
}

type corpusCase struct {
	ID    string `json:"id"`
	Given struct {
		Faults    []map[string]string        `json:"faults"`
		Clock     time.Time                  `json:"clock"`
		Firestore map[string]json.RawMessage `json:"firestore"`
		Providers []struct {
			Respond struct {
				Status  int               `json:"status"`
				JSON    json.RawMessage   `json:"json"`
				Headers map[string]string `json:"headers"`
			} `json:"respond"`
		} `json:"providers"`
	} `json:"given"`
	When struct {
		Method   string          `json:"method"`
		Path     string          `json:"path"`
		Headers  [][2]string     `json:"headers"`
		JSON     json.RawMessage `json:"json"`
		BodyText *string         `json:"body_text"`
	} `json:"when"`
	Then     json.RawMessage `json:"then"`
	ExpectGo json.RawMessage `json:"expect_go"`
}

// difference is a case where Go is known not to equal Python, with what Go does instead.
type difference struct {
	why    string
	status int
	body   string
	// calls and attempts are the Go provider-call and ledger-attempt counts.
	calls, attempts int
}

// differences lists every case where the comparison is not exact equality. Each entry is
// asserted, so an entry can not hide a change in either direction.
func differences() map[string]difference {
	return map[string]difference{
		"gateway-auth-uid-not-a-document-id": {
			why:    "departure G5 (DESIGN.md): refused at the boundary, before any provider call",
			status: 403, body: `{"detail":"invalid service caller"}`,
		},
		"gateway-ready-authenticated": {
			why:    "readiness is the policy plane's answer; the table resolver reports ready, Python's real configuration reports a provider key missing",
			status: 200,
		},
	}
}

func TestTheGoUnitAnswersTheCorpusAsThePythonGatewayDid(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile(recordedPath)
	if err != nil {
		t.Fatal(err)
	}
	var recorded struct {
		Cases map[string]recordedCase `json:"cases"`
	}
	if err := json.Unmarshal(raw, &recorded); err != nil {
		t.Fatal(err)
	}
	paths, err := filepath.Glob(filepath.Join(corpusDir, "*.json"))
	if err != nil || len(paths) != len(recorded.Cases) || len(paths) < 59 {
		t.Fatalf("only %d recorded cases", len(recorded.Cases))
	}
	known := differences()
	for id, want := range recorded.Cases {
		t.Run(id, func(t *testing.T) {
			t.Parallel()
			c := loadCase(t, id)
			if string(c.Then) != "null" || string(c.ExpectGo) != "null" {
				t.Fatal("a corpus case carries an outcome this lane may not write")
			}
			if c.ID != id {
				t.Fatalf("case id mismatch %q", c.ID)
			}
			got := replay(t, c)
			// The shared runner distinguishes an incomplete observation from a mismatch.
			t.Log("gateway observation complete")
			if got.duplicateMismatch {
				t.Error("duplicate key must replay the same success with one provider call")
			}
			if id == "gateway-injected-fault-is-unknown-500" {
				if want.Status != 500 || want.Body != `{"detail":"internal server error"}` || got.Body != `{"detail":"Internal Server Error"}` || len(want.ProviderCalls)+len(want.Attempts) != 0 {
					t.Fatal("unexpected panic response or side effect")
				}
				// FastAPI and the shared apix recovery handler differ only in detail capitalization.
				want.Body = got.Body
			}
			if diff, ok := known[id]; ok {
				assertDifference(t, diff, want, got)
				return
			}
			compare(t, want, got)
		})
	}
	for id := range known {
		if _, ok := recorded.Cases[id]; !ok {
			t.Errorf("known difference %s names no recorded case", id)
		}
	}
}

func loadCase(t *testing.T, id string) corpusCase {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(corpusDir, id+".json"))
	if err != nil {
		t.Fatal(err)
	}
	var c corpusCase
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	return c
}

// replay runs one case through the Go unit and observes it the way the recorder observed
// Python.
func replay(t *testing.T, c corpusCase) recordedCase {
	t.Helper()
	script := make([]providertest.Reply, 0, len(c.Given.Providers))
	for _, row := range c.Given.Providers {
		var body bytes.Buffer
		if err := json.Compact(&body, row.Respond.JSON); err != nil {
			t.Fatal(err)
		}
		script = append(script, providertest.Reply{Status: row.Respond.Status, Body: body.String(), Header: row.Respond.Headers})
	}
	table := map[string]gatewaytest.Lane{
		"omi:auto:conv-structure":    {Provider: "openai", Model: "provider-model", MaxAttempts: 1},
		"omi:auto:openai-embeddings": {Provider: "openai", Model: "provider-embedding", MaxAttempts: 1},
	}
	var injected *atomic.Bool
	if len(c.Given.Faults) > 0 {
		f := c.Given.Faults[0]
		if len(c.Given.Faults) != 1 || len(f) != 2 || f["kind"] != "panic" || f["target"] != "handler" {
			t.Fatal("unsupported fault")
		}
		injected = new(atomic.Bool)
	}
	g := startAt(t, injected, clock.Fixed{T: c.Given.Clock}, table, providertest.Reply{Status: 599, Body: `{}`}, script...)
	for path, doc := range c.Given.Firestore {
		var document struct {
			Fields map[string]map[string]json.RawMessage `json:"fields"`
		}
		if err := json.Unmarshal(doc, &document); err != nil {
			t.Fatal(err)
		}
		fields := map[string]any{}
		for name, value := range document.Fields {
			fields[name] = decodeValue(t, value)
		}
		if _, err := g.bench.Raw.Doc(path).Set(context.Background(), fields); err != nil {
			t.Fatal(err)
		}
	}
	var body io.Reader
	switch {
	case c.When.BodyText != nil:
		body = bytes.NewBufferString(*c.When.BodyText)
	case len(c.When.JSON) > 0:
		body = bytes.NewReader(c.When.JSON)
	}
	request, err := http.NewRequestWithContext(t.Context(), c.When.Method, g.url+c.When.Path, body)
	if err != nil {
		t.Fatal(err)
	}
	uid := ""
	for _, pair := range c.When.Headers {
		request.Header.Add(pair[0], pair[1])
		if pair[0] == "x-omi-user-uid" {
			uid = pair[1]
		}
	}
	response, err := http.DefaultClient.Do(request)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := response.Body.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	text, err := io.ReadAll(response.Body)
	if err != nil {
		t.Fatal(err)
	}
	if injected != nil && !injected.Load() {
		t.Fatal("handler fault did not fire")
	}
	var duplicateMismatch bool
	if c.ID == "gateway-keyed-first-post-commits-result-and-attempt" {
		request.Body, err = request.GetBody()
		if err != nil {
			t.Fatal(err)
		}
		duplicate, err := http.DefaultClient.Do(request)
		if err != nil {
			t.Fatal(err)
		}
		data, err := io.ReadAll(duplicate.Body)
		closeErr := duplicate.Body.Close()
		if err != nil || closeErr != nil {
			t.Fatalf("read duplicate: %v, close: %v", err, closeErr)
		}
		duplicateMismatch = response.StatusCode != 200 || duplicate.StatusCode != 200 || !bytes.Equal(text, data) || len(g.provider.Calls()) != 1
		t.Logf("duplicate-key provider_calls=%d", len(g.provider.Calls()))
	}
	got := recordedCase{duplicateMismatch: duplicateMismatch, Status: response.StatusCode, Body: string(text), Headers: map[string]string{}}
	for _, name := range []string{"x-omi-idempotency-key", "cache-control", "retry-after", "www-authenticate", "x-omi-request-id"} {
		if value := response.Header.Get(name); value != "" {
			got.Headers[name] = value
		}
	}
	for _, call := range g.provider.Calls() {
		got.ProviderCalls = append(got.ProviderCalls, call.Path)
	}
	got.Attempts = g.collection("llm_gateway_attempts")
	sort.Slice(got.Attempts, func(i, j int) bool {
		left, leftOK := got.Attempts[i]["retry_ordinal"].(int64)
		right, rightOK := got.Attempts[j]["retry_ordinal"].(int64)
		if !leftOK || !rightOK {
			t.Fatal("ledger attempt missing integer retry_ordinal")
		}
		return left < right
	})
	got.UserDays = len(g.collection("llm_gateway_user_days"))
	if uid != "" && !bytes.ContainsRune([]byte(uid), '/') {
		got.Claims = g.collection("users/" + uid + "/llm_gateway_idempotency_claims")
		got.Results = len(g.collection("users/" + uid + "/llm_gateway_idempotency_results"))
	}
	return got
}

func (g rig) collection(path string) []map[string]any {
	g.t.Helper()
	docs, err := g.bench.Raw.Collection(path).Documents(context.Background()).GetAll()
	if err != nil {
		g.t.Fatal(err)
	}
	out := make([]map[string]any, 0, len(docs))
	for _, doc := range docs {
		out = append(out, doc.Data())
	}
	return out
}

// decodeValue turns one Firestore REST Value into the Go client's type.
func decodeValue(t *testing.T, value map[string]json.RawMessage) any {
	t.Helper()
	for kind, raw := range value {
		var text string
		if kind != "mapValue" {
			if err := json.Unmarshal(raw, &text); err != nil {
				t.Fatal(err)
			}
		}
		switch kind {
		case "stringValue":
			return text
		case "timestampValue":
			at, err := time.Parse(time.RFC3339Nano, text)
			if err != nil {
				t.Fatal(err)
			}
			return at
		case "bytesValue":
			decoded, err := base64.StdEncoding.DecodeString(text)
			if err != nil {
				t.Fatal(err)
			}
			return decoded
		case "integerValue":
			n, err := strconv.ParseInt(text, 10, 64)
			if err != nil {
				t.Fatal(err)
			}
			return n
		}
	}
	t.Fatalf("unsupported Firestore value %v", value)
	return nil
}

// compare requires the Go observation to equal the Python one.
func compare(t *testing.T, want, got recordedCase) {
	t.Helper()
	if got.Status != want.Status {
		t.Errorf("status: go %d, python %d", got.Status, want.Status)
	}
	if got.Body != want.Body {
		t.Errorf("body:\n go     %s\n python %s", got.Body, want.Body)
	}
	for _, name := range []string{"x-omi-idempotency-key", "cache-control", "retry-after", "www-authenticate"} {
		if got.Headers[name] != want.Headers[name] {
			t.Errorf("header %s: go %q, python %q", name, got.Headers[name], want.Headers[name])
		}
	}
	// Python's middleware stamps a request id on every response; this unit stamps the ones
	// it makes (the shell owns the rest). Where both carry one for an id the caller sent,
	// they must agree.
	if goID, pyID := got.Headers["x-omi-request-id"], want.Headers["x-omi-request-id"]; goID != "" && len(want.Attempts) > 0 &&
		want.Attempts[0]["request_id"] == pyID && got.Attempts != nil && got.Attempts[0]["request_id"] != goID {
		t.Errorf("request id: header %q, ledger %v", goID, got.Attempts[0]["request_id"])
	}
	if !slices.Equal(got.ProviderCalls, want.ProviderCalls) {
		t.Errorf("provider calls: go %v, python %v", got.ProviderCalls, want.ProviderCalls)
	}
	if got.UserDays != want.UserDays || got.Results != want.Results {
		t.Errorf("rollups and stored results: go %d and %d, python %d and %d", got.UserDays, got.Results, want.UserDays, want.Results)
	}
	if len(got.Claims) != len(want.Claims) {
		t.Fatalf("claims: go %d, python %d", len(got.Claims), len(want.Claims))
	}
	for i := range want.Claims {
		if got.Claims[i]["state"] != want.Claims[i]["state"] {
			t.Errorf("claim state: go %v, python %v", got.Claims[i]["state"], want.Claims[i]["state"])
		}
	}
	if len(got.Attempts) != len(want.Attempts) {
		t.Fatalf("ledger attempts: go %d, python %d", len(got.Attempts), len(want.Attempts))
	}
	for i, py := range want.Attempts {
		for _, field := range []string{
			"retry_ordinal", "outcome", "error_class", "usage_status", "api_surface", "payer", "user_uid", "feature",
			"provider", "total_tokens",
		} {
			if !sameValue(got.Attempts[i][field], py[field]) {
				t.Errorf("attempt %d field %s: go %v, python %v", i+1, field, got.Attempts[i][field], py[field])
			}
		}
	}
}

// sameValue compares a Firestore value with its JSON form (numbers arrive as float64).
func sameValue(firestoreValue, jsonValue any) bool {
	switch value := firestoreValue.(type) {
	case int64:
		number, ok := jsonValue.(float64)
		return ok && float64(value) == number
	case string:
		text, ok := jsonValue.(string)
		return ok && value == text
	case nil:
		return jsonValue == nil
	default:
		return false
	}
}

// assertDifference checks a known difference is exactly the stated one: Go does what the
// entry says and Python did something else.
func assertDifference(t *testing.T, diff difference, python, got recordedCase) {
	t.Helper()
	if got.Status != diff.status || len(got.ProviderCalls) != diff.calls || len(got.Attempts) != diff.attempts {
		t.Errorf("%s: go answered %d with %d provider calls and %d attempts", diff.why, got.Status, len(got.ProviderCalls), len(got.Attempts))
	}
	if diff.body != "" && got.Body != diff.body {
		t.Errorf("%s: go body %s", diff.why, got.Body)
	}
	same := got.Status == python.Status && got.Body == python.Body && len(got.ProviderCalls) == len(python.ProviderCalls) &&
		len(got.Attempts) == len(python.Attempts)
	if same {
		t.Errorf("%s: Go now equals Python; remove the entry", diff.why)
	}
}
