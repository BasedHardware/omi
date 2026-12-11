package main

import (
	"strings"
	"testing"
	"time"
)

func TestNormalizeRefusesARuleThatIsNotInTheList(t *testing.T) {
	t.Parallel()
	o := &outcome{Status: 200}
	if _, _, err := (&caseFile{Normalize: []string{"ignore-everything"}}).normalize(o, o, window{}); err == nil {
		t.Error("an unknown rule was accepted")
	}
}

func TestServerTimeIsMaskedOnlyInsideTheRunWindow(t *testing.T) {
	t.Parallel()
	start := time.Date(2026, 12, 10, 18, 0, 0, 0, time.UTC)
	w := window{from: start, to: start.Add(3 * time.Second)}
	inside := start.Add(time.Second).Format(time.RFC3339Nano)
	fixed := "2026-01-02T03:04:05Z"
	got := outcomeOf(t, `{"status": 200, "body": {"updated_at": "`+inside+`", "created_at": "`+fixed+`", "note": "at `+inside+`"},
	  "firestore_after": {"users/uid-test-1": {"fields": {
	    "last_seen": {"timestampValue": "`+inside+`"}, "created": {"timestampValue": "`+fixed+`"}}}}}`)
	_, masked, err := (&caseFile{Normalize: []string{ruleServerTime}}).normalize(got, got, w)
	if err != nil {
		t.Fatal(err)
	}
	body, ok := masked.Body.(map[string]any)
	if !ok {
		t.Fatal("body is not an object")
	}
	if body["updated_at"] != serverTime || body["created_at"] != fixed || body["note"] == serverTime {
		t.Errorf("body = %v", body)
	}
	stamps := map[string]any{}
	walkPairs(masked.FirestoreAfter["users/uid-test-1"], masked.FirestoreAfter["users/uid-test-1"], func(value, _ string) {
		stamps[value] = true
	})
	if stamps[serverTime] != true || stamps[fixed] != true || len(stamps) != 2 {
		t.Errorf("document stamps = %v", stamps)
	}
	// Without the rule nothing is masked, and the caller's outcome is never changed.
	_, plain, err := (&caseFile{}).normalize(got, got, w)
	if err != nil {
		t.Fatal(err)
	}
	if show(plain.Body) != show(got.Body) || strings.Contains(show(got.Body), serverTime) {
		t.Errorf("unmasked body = %s", show(plain.Body))
	}
}

func TestValidationWordingIsDroppedOnlyWhenBothSidesRefuseWith422(t *testing.T) {
	t.Parallel()
	python := outcomeOf(t, `{"status": 422, "body": {"detail": [{"loc": ["body", "content"], "type": "missing", "msg": "Field required", "input": {}}]}}`)
	draft := outcomeOf(t, `{"status": 422, "body": {"detail": [{"loc": ["body", "content"], "type": "missing", "msg": "content is required"}]}}`)
	want, got, err := (&caseFile{Normalize: []string{ruleValidationMessage}}).normalize(python, draft, window{})
	if err != nil {
		t.Fatal(err)
	}
	if diff := compareOutcome(want, got).differences; len(diff) != 0 {
		t.Errorf("wording alone still differs: %+v", diff)
	}
	wrongField := outcomeOf(t, `{"status": 422, "body": {"detail": [{"loc": ["body", "title"], "type": "missing", "msg": "x"}]}}`)
	want, got, err = (&caseFile{Normalize: []string{ruleValidationMessage}}).normalize(python, wrongField, window{})
	if err != nil {
		t.Fatal(err)
	}
	if len(compareOutcome(want, got).differences) == 0 {
		t.Error("a refusal for another field passed")
	}
	accepted := outcomeOf(t, `{"status": 200, "body": {"detail": [{"loc": ["body", "content"], "type": "missing", "msg": "y"}]}}`)
	want, got, err = (&caseFile{Normalize: []string{ruleValidationMessage}}).normalize(python, accepted, window{})
	if err != nil {
		t.Fatal(err)
	}
	if kinds := compareOutcome(want, got).differences; len(kinds) < 2 {
		t.Errorf("a 200 with the same body must differ in status and wording: %+v", kinds)
	}
}

func TestGeneratedIDsAlignOneToOneAndOnlyWherePlacesAgree(t *testing.T) {
	t.Parallel()
	const (
		py1 = "11111111-1111-4111-8111-111111111111"
		py2 = "22222222-2222-4222-8222-222222222222"
		go1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
		go2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
	)
	shape := `{"status": 200, "body": {"id": "ID1"},
	  "firestore_after": {
	    "users/uid-test-1/memories/ID1": {"fields": {"id": {"stringValue": "ID1"}, "run": {"stringValue": "ID2"}}},
	    "users/uid-test-1/runs/ID2": {"fields": {"memory": {"stringValue": "ID1"}}}}}`
	fill := func(text, one, two string) *outcome {
		return outcomeOf(t, strings.NewReplacer("ID1", one, "ID2", two).Replace(text))
	}
	want, got, err := (&caseFile{Normalize: []string{ruleGeneratedID}}).normalize(fill(shape, py1, py2), fill(shape, go1, go2), window{})
	if err != nil {
		t.Fatal(err)
	}
	if diff := compareOutcome(want, got).differences; len(diff) != 0 {
		t.Errorf("ids in the same places still differ: %+v", diff)
	}
	// One Go id where Python has two different ids: the binding is one to one, so the
	// second place stays different.
	want, got, err = (&caseFile{Normalize: []string{ruleGeneratedID}}).normalize(fill(shape, py1, py2), fill(shape, go1, go1), window{})
	if err != nil {
		t.Fatal(err)
	}
	if len(compareOutcome(want, got).differences) == 0 {
		t.Error("one Go id was accepted in place of two Python ids")
	}
	// Without the rule, different ids are different values.
	want, got, err = (&caseFile{}).normalize(fill(shape, py1, py2), fill(shape, go1, go2), window{})
	if err != nil {
		t.Fatal(err)
	}
	if len(compareOutcome(want, got).differences) == 0 {
		t.Error("different ids passed with no rule named")
	}
	// A fixed (non-generated) value is never rewritten.
	other := strings.Replace(shape, `"memory": {"stringValue": "ID1"}`, `"memory": {"stringValue": "seeded"}`, 1)
	want, got, err = (&caseFile{Normalize: []string{ruleGeneratedID}}).normalize(fill(shape, py1, py2), fill(other, go1, go2), window{})
	if err != nil {
		t.Fatal(err)
	}
	if len(compareOutcome(want, got).differences) == 0 {
		t.Error("a seeded value passed where Python wrote an id")
	}
}
