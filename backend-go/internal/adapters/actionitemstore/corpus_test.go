package actionitemstore_test

import (
	"encoding/json"
	"errors"
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const (
	corpusDir  = "../../../parity/corpus/action-items"
	casePrefix = "action-items-"
	corpusUID  = "uid-test-1"
	// fenced marks a case the deletion fence refuses: the handler passes the store's refusal
	// to the shell, which answers it.
	fenced = -1
	// The Captain reserved this recorded route for Conversations Write.
	unmounted = -2
)

// parityCase is the half of a parity-case/v1 file a lane writes: what is stored, and the request.
type parityCase struct {
	Schema string   `json:"schema"`
	Unit   string   `json:"unit"`
	ID     string   `json:"id"`
	Rules  []string `json:"rules"`
	Given  struct {
		Clock     string                     `json:"clock"`
		Firestore map[string]json.RawMessage `json:"firestore"`
		Redis     map[string]string          `json:"redis"`
	} `json:"given"`
	When struct {
		Method  string          `json:"method"`
		Path    string          `json:"path"`
		Query   [][2]string     `json:"query"`
		Headers [][2]string     `json:"headers"`
		JSON    json.RawMessage `json:"json"`
	} `json:"when"`
}

// goStatus is the status the Go unit answers each corpus case with. It is this port's own
// expectation, written from the Python source; the oracle's recorded Python response is the
// authority once the harness can record one (docs/ports/action-items/ORACLE.md).
func goStatus() map[int][]string {
	return map[int][]string{
		200: {
			"plain-owner-get", "enhanced-owner-get", "get-legacy-row", "get-string-timestamps", "get-full-row", "list-default",
			"list-completed-true", "list-completed-false", "list-limit-offset-has-more", "list-conversation-filter",
			"list-created-range", "list-due-range", "list-cached-nonmatching-etag", "list-etag-with-unicode", "list-locked-description-truncated", "list-skips-malformed-row",
			"list-stale-windows-client-served", "ids-all", "ids-completed-false", "pending-sync", "create-minimal",
			"d2-create-effects-after-quiesce", "create-with-due-instant", "d7-create-retry-embeds-once",
			"create-same-title-no-key-is-second-task", "create-source-conversation-visible", "batch-create-two",
			"batch-create-empty", "update-description-trimmed", "update-complete-via-status", "update-clear-due", "update-due-instant",
			"update-unchanged-is-noop", "toggle-complete", "toggle-reopen", "toggle-already-complete-keeps-first-time",
			"d2-toggle-shared-completion-notifies-once", "batch-delete-basic", "batch-delete-missing-ids-reported",
			"reorder-basic", "reorder-integer-string", "reorder-missing-and-noop", "sync-batch-mixed", "sync-batch-empty", "sync-batch-clears-due",
			"conversation-items", "conversation-count", "conversation-count-empty",
		},
		204:       {"d2-delete-effects-after-quiesce"},
		304:       {"list-cached-matching-etag"},
		unmounted: {"conversation-delete"},
		400:       {"list-backwards-range", "list-backwards-due-range"},
		402: {
			"get-locked", "update-locked", "delete-locked", "batch-delete-locked-refused",
			"conversation-items-locked-conversation", "share-locked-item",
		},
		404: {
			"get-missing", "get-soft-deleted", "get-soft-deleted-locked", "create-source-conversation-missing", "update-missing",
			"delete-missing", "conversation-items-missing-conversation", "conversation-items-deleted-conversation",
			"share-missing-item", "shared-unknown-token", "accept-unknown-token",
		},
		422: {
			"list-limit-too-large", "list-bad-completed", "search-missing-query", "search-limit-too-large",
			"create-due-disagrees-with-due-at", "create-missing-description", "create-status-disagrees-with-completed",
			"create-naive-due-at", "batch-create-one-invalid", "update-no-known-field", "update-null-description",
			"toggle-missing-query", "batch-delete-no-ids", "reorder-indent-out-of-range", "share-too-many", "accept-missing-token",
		},
		500: {"get-malformed-row"},
		fenced: {
			"d1-create-deleting-owner", "d1-update-deleting-owner", "d1-batch-delete-deleting-owner",
			"d1-batch-update-deleting-owner",
		},
	}
}

func loadCorpus(t *testing.T) []parityCase {
	t.Helper()
	files, err := filepath.Glob(filepath.Join(corpusDir, casePrefix+"*.json"))
	if err != nil {
		t.Fatal(err)
	}
	cases := make([]parityCase, 0, len(files))
	for _, file := range files {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		var c parityCase
		if err := json.Unmarshal(raw, &c); err != nil {
			t.Fatalf("%s: %v", file, err)
		}
		if c.ID+".json" != filepath.Base(file) {
			t.Errorf("%s: case id %q does not name its file", file, c.ID)
		}
		cases = append(cases, c)
	}
	return cases
}

// A lane writes given and when and never a then: the recorder is the only writer of what
// Python answered.
func TestTheCorpusIsWellFormedAndUsesOnlySyntheticAccounts(t *testing.T) {
	t.Parallel()
	cases := loadCorpus(t)
	if len(cases) < 40 {
		t.Fatalf("%d cases, want at least the unit's floor of 40", len(cases))
	}
	expected := map[string]bool{}
	for _, ids := range goStatus() {
		for _, id := range ids {
			if expected[casePrefix+id] {
				t.Errorf("case %s has two expected statuses", id)
			}
			expected[casePrefix+id] = true
		}
	}
	for _, c := range cases {
		if c.Schema != "parity-case/v1" || c.Unit != "action-items" || len(c.Rules) == 0 {
			t.Errorf("%s: schema %q unit %q rules %v", c.ID, c.Schema, c.Unit, c.Rules)
		}
		if _, err := time.Parse(time.RFC3339, c.Given.Clock); err != nil {
			t.Errorf("%s: clock %q", c.ID, c.Given.Clock)
		}
		for path := range c.Given.Firestore {
			if !strings.Contains(path, "uid-test-") {
				t.Errorf("%s: stored path %s is not under a synthetic account", c.ID, path)
			}
		}
		if !expected[c.ID] {
			t.Errorf("%s has no expected Go status", c.ID)
		}
		delete(expected, c.ID)
	}
	for id := range expected {
		t.Errorf("expected status for %s, which is not a case", id)
	}
}

// decodeValue turns one Firestore REST value into the Go value the emulator client stores.
func decodeValue(t *testing.T, raw json.RawMessage) any {
	t.Helper()
	var value map[string]json.RawMessage
	if err := json.Unmarshal(raw, &value); err != nil || len(value) != 1 {
		t.Fatalf("stored value %s: %v", raw, err)
	}
	for kind, inner := range value {
		var out any
		var err error
		switch kind {
		case "nullValue":
			return nil
		case "integerValue":
			var text string
			if err = json.Unmarshal(inner, &text); err == nil {
				out, err = json.Number(text).Int64()
			}
		case "timestampValue":
			var text string
			if err = json.Unmarshal(inner, &text); err == nil {
				out, err = time.Parse(time.RFC3339Nano, text)
			}
		case "mapValue":
			var fields struct {
				Fields map[string]json.RawMessage `json:"fields"`
			}
			err = json.Unmarshal(inner, &fields)
			out = decodeFields(t, fields.Fields)
		case "arrayValue":
			var list struct {
				Values []json.RawMessage `json:"values"`
			}
			err = json.Unmarshal(inner, &list)
			values := make([]any, 0, len(list.Values))
			for _, entry := range list.Values {
				values = append(values, decodeValue(t, entry))
			}
			out = values
		default: // stringValue, booleanValue, doubleValue
			err = json.Unmarshal(inner, &out)
		}
		if err != nil {
			t.Fatalf("stored value %s: %v", raw, err)
		}
		return out
	}
	return nil
}

func decodeFields(t *testing.T, fields map[string]json.RawMessage) map[string]any {
	t.Helper()
	out := make(map[string]any, len(fields))
	for name, raw := range fields {
		out[name] = decodeValue(t, raw)
	}
	return out
}

// route finds the mounted route a request path belongs to; a literal segment beats a
// path value, as it does in the shell's mux and in FastAPI's declaration order.
func (a api) route(method, path string) (apix.Route, map[string]string, bool) {
	segments := strings.Split(strings.Trim(path, "/"), "/")
	var best apix.Route
	var bestValues map[string]string
	for _, candidate := range a.routes {
		pattern := strings.Split(strings.Trim(candidate.Pattern, "/"), "/")
		if candidate.Method != method || len(pattern) != len(segments) {
			continue
		}
		values := map[string]string{}
		matched := true
		for i, part := range pattern {
			if strings.HasPrefix(part, "{") {
				values[strings.Trim(part, "{}")] = segments[i]
			} else if part != segments[i] {
				matched = false
			}
		}
		if matched && (bestValues == nil || len(values) < len(bestValues)) {
			best, bestValues = candidate, values
		}
	}
	return best, bestValues, bestValues != nil
}

// Exercise the action-items handlers directly, with the same fixtures as parityd.
// The migrated conversation DELETE fixture also checks that this unit does not mount it.
func TestTheGoHalfOfEveryCorpusCaseAnswersWithItsExpectedStatus(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	want := map[string]int{}
	for status, ids := range goStatus() {
		for _, id := range ids {
			want[casePrefix+id] = status
		}
	}
	for _, c := range loadCorpus(t) {
		uid := redistest.Unique(t, "uid-test-")
		for key, value := range c.Given.Redis {
			key = strings.ReplaceAll(key, corpusUID, uid)
			if err := a.redis.SetEX(t.Context(), key, value, time.Minute); err != nil {
				t.Fatalf("%s: seed Redis: %v", c.ID, err)
			}
		}
		for path, raw := range c.Given.Firestore {
			var document struct {
				Fields map[string]json.RawMessage `json:"fields"`
			}
			if err := json.Unmarshal(raw, &document); err != nil {
				t.Fatalf("%s: %s: %v", c.ID, path, err)
			}
			owned := strings.ReplaceAll(path, corpusUID, uid)
			if _, err := a.docs.Raw.Doc(owned).Set(t.Context(), decodeFields(t, document.Fields)); err != nil {
				t.Fatalf("%s: seed %s: %v", c.ID, path, err)
			}
		}
		mounted, values, found := a.route(c.When.Method, c.When.Path)
		if !found {
			if want[c.ID] != unmounted {
				t.Errorf("%s: %s %s is not a route of the unit", c.ID, c.When.Method, c.When.Path)
			}
			continue
		}
		if want[c.ID] == unmounted {
			t.Errorf("%s: %s %s belongs to Conversations Write", c.ID, c.When.Method, c.When.Path)
			continue
		}
		principal := apix.Principal{Class: apix.AuthNone}
		headers := map[string]string{}
		for _, header := range c.When.Headers {
			headers[http.CanonicalHeaderKey(header[0])] = header[1]
			if strings.EqualFold(header[0], "authorization") {
				principal = apix.Principal{Class: apix.AuthAdminKeyUID, Tenant: uid}
			}
		}
		call := apix.CallForTest(t, apix.TestCall{
			Principal: principal, Unit: "action-items", Method: mounted.Method, Pattern: mounted.Pattern,
			IdempotencyKey: headers["Idempotency-Key"],
		})
		in := apix.Input{
			Path: func(name string) string { return values[name] },
			Query: func(name string) []string {
				var out []string
				for _, pair := range c.When.Query {
					if pair[0] == name {
						out = append(out, pair[1])
					}
				}
				return out
			},
			Header: func(name string) string {
				if !slices.Contains(mounted.Policy.Headers, name) {
					return ""
				}
				return headers[http.CanonicalHeaderKey(name)]
			},
			Body: c.When.JSON,
		}
		out, err := mounted.Handle(t.Context(), call, in)
		got := out.Status
		switch response, known := errors.AsType[*apix.Error](err); {
		case known:
			got = response.Status
		case errors.Is(err, docstore.ErrOwnerDeleting):
			got = fenced
		case err != nil:
			t.Errorf("%s: an error the unit did not choose a response for: %v", c.ID, err)
			continue
		case got == 0:
			got = http.StatusOK
		}
		if got != want[c.ID] {
			t.Errorf("%s: status %d, want %d", c.ID, got, want[c.ID])
		}
	}
}
