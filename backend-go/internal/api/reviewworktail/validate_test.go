package reviewworktail

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestInvalidRequests(t *testing.T) {
	for _, tc := range []struct {
		name string
		op   Operation
		body string
	}{
		{"empty", Stage, `{}`}, {"score", Stage, `{"description":"x","relevance_score":1001}`},
		{"date", Stage, `{"description":"x","due_at":"never"}`},
		{"batch", Scores, `{"scores":[{"id":"a","relevance_score":-1}]}`},
		{"multiple", Answer, `{"not_sure":true,"same_person":{"decision":"yes"}}`},
		{"speaker", Answer, `{"speaker":{"person_id":"p","is_me":true}}`},
		{"agent", Answer, `{"agent_proposal":{"decision":"dismiss"}}`},
		{"decision", AnswerV2, `{"agent_proposal":{"decision":"no"}}`},
		{"blank", Correct, `{"text":"  "}`}, {"card", Loop, `{"action":"later"}`},
		{"key", RetryAll, `{"idempotency_key":""}`}, {"envelope", Create, `{"subject_kind":"task"}`},
		{"reference", Prepare, `{"conversation_id":"c","action_item_index":-1,"expected_description":"x"}`},
		{"extra", Accept, `{"uid":"foreign"}`}, {"origin", Intent, `{"origin":"goal","goal_id":"g"}`},
		{"link", Import, `{"links":[{"task_id":"a","goal_id":"../b"}]}`},
	} {
		t.Run(tc.name, func(t *testing.T) {
			_, err := (route{op: tc.op}).decode(apix.Input{Body: []byte(tc.body), Header: func(string) string { return "0" }})
			var problem *apix.Error
			if !errors.As(err, &problem) || problem.Status != 422 {
				t.Fatal(err)
			}
		})
	}
}

func TestHeadersAndPaths(t *testing.T) {
	if _, err := Unit(nil, Config{}); err == nil {
		t.Fatal("nil port")
	}
	for _, op := range []Operation{Intent, Import, Create, Drain, Accept, Prepare} {
		if _, err := (route{op: op}).decode(apix.Input{}); err == nil {
			t.Fatal(op)
		}
	}
	for _, day := range []string{"2026-02-29", "0000-01-01", "today"} {
		if err := (&Request{Day: day, ID: "task-id"}).loopPath(); err == nil {
			t.Fatal(day)
		}
	}
	if err := (&Request{Day: "2026-01-01", ID: "ol-abc"}).loopPath(); err == nil {
		t.Fatal("short loop id")
	}
}
