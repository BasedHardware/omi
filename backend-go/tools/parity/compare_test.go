package main

import (
	"encoding/json"
	"strings"
	"testing"
)

func outcomeOf(t *testing.T, text string) *outcome {
	t.Helper()
	var o outcome
	if err := decodeJSON([]byte(text), &o); err != nil {
		t.Fatal(err)
	}
	return &o
}

const recordedOutcome = `{
  "status": 200, "headers": {"content-type": "application/json"},
  "body": {"id": "m1", "tags": ["a", "b"], "count": 2, "deleted_at": null},
  "firestore_after": {
    "users/uid-test-1/memories/m1": {"fields": {"content": {"stringValue": "tea"}}},
    "users/uid-test-1/memories/m0": null
  },
  "redis_after": {"cache:key": "updated", "cache:expired": null},
  "effects": [
    {"lane": "llm.chat", "method": "POST", "path": "/v1/chat", "body_sha256": "aa"},
    {"lane": "webhook", "method": "POST", "path": "/hook", "body_sha256": "bb"}
  ],
  "cost": {"firestore_reads": 20, "firestore_writes": 1, "firestore_deletes": 1, "llm_calls": {"llm.chat": 1}, "llm_prompt_bytes": 100}
}`

func TestCompareReportsEachKindOfDifferenceAtItsPointer(t *testing.T) {
	t.Parallel()
	cases := []struct{ name, from, to, pointer, kind string }{
		{"status", `"status": 200`, `"status": 201`, "/status", kindStatus},
		{"header", `application/json"}`, `text/plain"}`, "/headers/content-type", kindValue},
		{"body value", `"id": "m1"`, `"id": "m2"`, "/body/id", kindValue},
		{"body type", `"count": 2`, `"count": "2"`, "/body/count", kindType},
		{"null is not absent", `, "deleted_at": null`, ``, "/body/deleted_at", kindMissing},
		{"absent is not null", `"count": 2`, `"count": 2, "extra": null`, "/body/extra", kindExtra},
		{"null is not a value", `"deleted_at": null`, `"deleted_at": ""`, "/body/deleted_at", kindType},
		{"array shorter", `["a", "b"]`, `["a"]`, "/body/tags/1", kindMissing},
		{"array longer", `["a", "b"]`, `["a", "b", "c"]`, "/body/tags/2", kindExtra},
		{"array order", `["a", "b"]`, `["b", "a"]`, "/body/tags/0", kindValue},
		{"document field", `"stringValue": "tea"`, `"stringValue": "coffee"`, "/firestore_after/users~1uid-test-1~1memories~1m1/fields/content/stringValue", kindValue},
		{"document field type", `"stringValue": "tea"`, `"integerValue": "1"`, "/firestore_after/users~1uid-test-1~1memories~1m1/fields/content/integerValue", kindExtra},
		{"delete became a write", `"users/uid-test-1/memories/m0": null`, `"users/uid-test-1/memories/m0": {"fields": {}}`, "/firestore_after/users~1uid-test-1~1memories~1m0", kindValue},
		{"delete not done", `,
    "users/uid-test-1/memories/m0": null`, ``, "/firestore_after/users~1uid-test-1~1memories~1m0", kindMissing},
		{"redis write", `"cache:key": "updated"`, `"cache:key": "old"`, "/redis_after/cache:key", kindValue},
		{"redis absence unobserved", `, "cache:expired": null`, ``, "/redis_after/cache:expired", kindMissing},
		{"effect body", `"body_sha256": "bb"`, `"body_sha256": "cc"`, "/effects", kindEffectMissing},
		{"reads over", `"firestore_reads": 20`, `"firestore_reads": 22`, "/cost/firestore_reads", kindCostReads},
		{"writes over", `"firestore_writes": 1`, `"firestore_writes": 2`, "/cost/firestore_writes", kindCostWrites},
		{"deletes over", `"firestore_deletes": 1`, `"firestore_deletes": 2`, "/cost/firestore_deletes", kindCostWrites},
		{"llm call over", `{"llm.chat": 1}`, `{"llm.chat": 2}`, "/cost/llm_calls/llm.chat", kindCostLLM},
		{"llm call in a new lane", `{"llm.chat": 1}`, `{"llm.chat": 1, "llm.embed": 1}`, "/cost/llm_calls/llm.embed", kindCostLLM},
		{"prompt bytes over", `"llm_prompt_bytes": 100`, `"llm_prompt_bytes": 101`, "/cost/llm_prompt_bytes", kindCostLLM},
	}
	for _, c := range cases {
		if !strings.Contains(recordedOutcome, c.from) {
			t.Fatalf("%s: the recorded outcome has no %q", c.name, c.from)
		}
		got := compareOutcome(outcomeOf(t, recordedOutcome), outcomeOf(t, strings.Replace(recordedOutcome, c.from, c.to, 1)))
		found := false
		for _, d := range got.differences {
			found = found || d.Pointer == c.pointer && d.Kind == c.kind
		}
		if !found {
			t.Errorf("%s: want %s at %s, got %+v", c.name, c.kind, c.pointer, got.differences)
		}
	}
}

func TestCompareAcceptsWhatIsNotADifference(t *testing.T) {
	t.Parallel()
	same := []struct{ name, from, to string }{
		{"identical", `"status": 200`, `"status": 200`},
		{"number spelling", `"count": 2`, `"count": 2.0`},
		{"reads inside the allowance", `"firestore_reads": 20`, `"firestore_reads": 21`},
		{"cheaper than Python", `"firestore_reads": 20`, `"firestore_reads": 3`},
		{"fewer prompt bytes", `"llm_prompt_bytes": 100`, `"llm_prompt_bytes": 10`},
	}
	for _, c := range same {
		got := compareOutcome(outcomeOf(t, recordedOutcome), outcomeOf(t, strings.Replace(recordedOutcome, c.from, c.to, 1)))
		if len(got.differences) != 0 {
			t.Errorf("%s: %+v", c.name, got.differences)
		}
		if got.leaves < 15 {
			t.Errorf("%s: only %d comparisons counted", c.name, got.leaves)
		}
	}
}

func TestCompareEffectsAsAMultisetThenByOrder(t *testing.T) {
	t.Parallel()
	chat := effect{Lane: "llm.chat", Method: "POST", Path: "/v1/chat", BodySHA256: "aa"}
	hook := effect{Lane: "webhook", Method: "POST", Path: "/hook", BodySHA256: "bb"}
	cases := []struct {
		name      string
		want, got []effect
		kind      string
	}{
		{"same", []effect{chat, hook}, []effect{chat, hook}, ""},
		{"none", nil, nil, ""},
		{"missing", []effect{chat, hook}, []effect{chat}, kindEffectMissing},
		{"duplicated", []effect{chat, hook}, []effect{chat, hook, chat}, kindEffectDuplicated},
		{"unexpected", []effect{chat}, []effect{chat, hook}, kindExtra},
		{"reordered", []effect{chat, hook}, []effect{hook, chat}, kindEffectOrder},
	}
	for _, c := range cases {
		cmp := &comparison{}
		cmp.effects(c.want, c.got)
		kind := ""
		if len(cmp.differences) > 0 {
			kind = cmp.differences[0].Kind
		}
		if kind != c.kind {
			t.Errorf("%s: kind %q, want %q (%+v)", c.name, kind, c.kind, cmp.differences)
		}
	}
}

func TestNumbersCompareByValueAndNeverAcrossTypes(t *testing.T) {
	t.Parallel()
	cases := []struct {
		want, got any
		kind      string
	}{
		{json.Number("1"), json.Number("1.0"), ""},
		{json.Number("1"), json.Number("2"), kindValue},
		{json.Number("1"), "1", kindType},
		{"1", json.Number("1"), kindType},
		{true, "true", kindType},
		{nil, false, kindType},
		{nil, nil, ""},
		{"a", "b", kindValue},
	}
	for _, c := range cases {
		if got := scalarDifference(c.want, c.got); got != c.kind {
			t.Errorf("scalarDifference(%v, %v) = %q, want %q", c.want, c.got, got, c.kind)
		}
	}
}

// replaceOnce swaps one fragment of a JSON fixture and fails when the fragment is not there.
func replaceOnce(t *testing.T, text, from, to string) string {
	t.Helper()
	if !strings.Contains(text, from) {
		t.Fatalf("the fixture has no %q", from)
	}
	return strings.Replace(text, from, to, 1)
}

func TestMutationDetectsExtraOperationsWithinThePythonBudget(t *testing.T) {
	t.Parallel()
	python := &outcome{Cost: cost{Reads: 8}}
	draft := &outcome{Cost: cost{Reads: 5}}
	mutant := &outcome{Cost: cost{Reads: 6}}
	if got := compareOutcome(python, mutant); len(got.differences) != 0 {
		t.Fatalf("mutant is within the Python budget: %+v", got.differences)
	}
	baseline := caseResult{observedCost: draft.Cost}
	if kind := mutationDifference(baseline, caseResult{observedCost: mutant.Cost}); kind != kindCostReads {
		t.Errorf("an extra read compared with the Go draft: got %q, want %q", kind, kindCostReads)
	}
	if kind := mutationDifference(baseline, baseline); kind != "" {
		t.Errorf("identical baseline reported %q", kind)
	}
}
