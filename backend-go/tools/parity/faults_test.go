package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestSchedulesHoldOneCrashAndOneTransientPerPortCallInASeededOrder(t *testing.T) {
	t.Parallel()
	calls := map[string]int{"store.put": 2, "provider.charge": 1}
	first, again, other := schedules(calls, 3), schedules(calls, 3), schedules(calls, 4)
	if len(first) != 6 {
		t.Fatalf("%d schedules for 3 calls, want 6", len(first))
	}
	seen := map[string]bool{}
	sameOrder, otherOrder := true, false
	for i, f := range first {
		seen[f.String()] = true
		sameOrder = sameOrder && f == again[i]
		otherOrder = otherOrder || f != other[i]
	}
	for _, want := range []string{
		"store.put#1 crash", "store.put#1 transient", "store.put#2 crash", "store.put#2 transient",
		"provider.charge#1 crash", "provider.charge#1 transient",
	} {
		if !seen[want] {
			t.Errorf("no schedule %s", want)
		}
	}
	if !sameOrder || !otherOrder {
		t.Errorf("same seed same order = %v, other seed other order = %v", sameOrder, otherOrder)
	}
	if len(schedules(nil, 1)) != 0 {
		t.Error("a case with no port call has schedules")
	}
}

func TestJudgeFaultRequiresTheSameDocumentsAndNoRepeatedCall(t *testing.T) {
	t.Parallel()
	want := outcomeOf(t, recordedOutcome)
	cases := []struct{ name, from, to, kind string }{
		{"same", `"status": 200`, `"status": 200`, ""},
		{"another response is not judged", `"status": 200`, `"status": 503`, ""},
		{"calls in another order are not judged", `{"lane": "llm.chat", "method": "POST", "path": "/v1/chat", "body_sha256": "aa"},
    {"lane": "webhook", "method": "POST", "path": "/hook", "body_sha256": "bb"}`, `{"lane": "webhook", "method": "POST", "path": "/hook", "body_sha256": "bb"},
    {"lane": "llm.chat", "method": "POST", "path": "/v1/chat", "body_sha256": "aa"}`, ""},
		{"a write lost", `"users/uid-test-1/memories/m1": {"fields": {"content": {"stringValue": "tea"}}},`, ``, kindMissing},
		{"a write half done", `"stringValue": "tea"`, `"stringValue": ""`, kindValue},
		{"a paid call repeated", `{"lane": "webhook",`, `{"lane": "llm.chat", "method": "POST", "path": "/v1/chat", "body_sha256": "aa"}, {"lane": "webhook",`, kindEffectDuplicated},
		{"a call never made", `,
    {"lane": "webhook", "method": "POST", "path": "/hook", "body_sha256": "bb"}`, ``, kindEffectMissing},
	}
	for _, c := range cases {
		got := outcomeOf(t, replaceOnce(t, recordedOutcome, c.from, c.to))
		verdict := judgeFault(want, got)
		kind := ""
		if len(verdict.differences) > 0 {
			kind = verdict.differences[0].Kind
		}
		if kind != c.kind {
			t.Errorf("%s: %q, want %q (%+v)", c.name, kind, c.kind, verdict.differences)
		}
	}
}

func TestAFailingScheduleIsSavedUnderAStableNameAndReadBack(t *testing.T) {
	t.Parallel()
	dir := filepath.Join(t.TempDir(), "failing")
	if saved, err := loadSaved(dir); err != nil || len(saved) != 0 {
		t.Fatalf("a unit with no failing schedule: %v %v", saved, err)
	}
	one := savedFault{Schema: faultSchema, Unit: "pilot", Case: "pilot-list-empty", Fault: fault{Port: "store/put", Nth: 2, Fault: "crash"}, Pointer: "/firestore_after/x", Kind: kindMissing}
	for range 2 {
		if err := saveFault(dir, one); err != nil {
			t.Fatal(err)
		}
	}
	saved, err := loadSaved(dir)
	if err != nil || len(saved) != 1 || saved[0] != one {
		t.Fatalf("read back %+v (%v), want the one schedule once", saved, err)
	}
	if name := faultFile(one.Case, one.Fault); name != "pilot-list-empty--store_put-2-crash.json" {
		t.Errorf("file name %q", name)
	}
	if err = os.WriteFile(filepath.Join(dir, "broken.json"), []byte(`{"schema":"other"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err = loadSaved(dir); err == nil {
		t.Error("a file that is not a fault schedule was accepted")
	}
}
