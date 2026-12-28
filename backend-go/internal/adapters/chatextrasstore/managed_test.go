package chatextrasstore

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestManagedQuestionRace(t *testing.T) {
	a := setup(t, false)
	call := apitest.CallForTest(t, a.uid)
	ctx := t.Context()
	results := make(chan error, 4)
	for _, id := range []string{"first", "first", "first", "second"} {
		go func() { results <- a.store.Question(ctx, call, id, nil, "basic") }()
	}
	for range 4 {
		if err := <-results; err != nil {
			t.Error(err)
		}
	}
	day := a.read(t, "/llm_usage/2026-12-12")
	plan := child(child(day, "plan_usage"), "basic")
	for _, bucket := range []row{day, plan} {
		if child(bucket, "backend_chat")["quota_questions"] != int64(2) {
			t.Errorf("wrong question count: %v", bucket)
		}
	}
	a.Mark(t, a.uid, row{"wipe_status": "pending_deletion"})
	if err := a.store.Question(ctx, call, "third", nil, "basic"); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deletion fence: %v", err)
	}
}
