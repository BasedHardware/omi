package actionitemstore_test

import (
	"context"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestAShareThatCannotBeReadIsNotReportedAsExpired(t *testing.T) {
	t.Parallel()
	b := open(t)
	client, err := redisx.New(redistest.Config(t, os.Getenv))
	if err != nil {
		t.Fatal(err)
	}
	if err := client.Close(); err != nil {
		t.Fatal(err)
	}
	b.store = actionitemstore.New(b.docs.Store, client, b.queue.Store, clock.Fixed{T: b.now}, actionitemstore.Config{})
	a := b.serve(t, options{})
	shared := request{path: map[string]string{"token": "any"}}
	if out := a.refused(t, a.call, "GET /v1/action-items/shared/{token}", shared); out.Reason != actionitems.ReasonShareReadUnavailable || out.Status != 503 {
		t.Errorf("preview = %+v, want a retryable 503", out)
	}
	if out := a.refused(t, a.call, "POST /v1/action-items/accept", request{body: `{"token":"any"}`}); out.Reason != actionitems.ReasonShareReadUnavailable {
		t.Errorf("accept = %+v, want a retryable 503", out)
	}
}

// hangsUp is a queue whose caller leaves once the document write has committed: the first
// admission records the effects job, the second releases it.
type hangsUp struct {
	inner interface {
		Tenant(ctx context.Context, tenant string, fn func(*queue.Scope) error) error
	}
	calls  int
	hangUp context.CancelFunc
}

func (h *hangsUp) Tenant(ctx context.Context, tenant string, fn func(*queue.Scope) error) error {
	if h.calls++; h.calls == 2 {
		h.hangUp()
	}
	return h.inner.Tenant(ctx, tenant, fn)
}

func TestACompletionReachesItsConversationAfterTheCallerLeaves(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "a", map[string]any{"description": "Call Sam", "completed": false, "conversation_id": "c"})
	conversation := b.docs.Raw.Doc("users/" + b.uid + "/conversations/c")
	rows := []any{map[string]any{"target_task_id": "a", "description": "Call Sam", "completed": false}}
	if _, err := conversation.Set(t.Context(), map[string]any{"structured": map[string]any{"action_items": rows}}); err != nil {
		t.Fatal(err)
	}
	ctx, hangUp := context.WithCancel(t.Context())
	defer hangUp()
	store := actionitemstore.New(b.docs.Store, b.redis, &hangsUp{inner: b.queue.Store, hangUp: hangUp}, clock.Fixed{T: b.now}, actionitemstore.Config{})
	_, err := store.Mutate(ctx, b.call, rules.MutationToggle, []string{"a"}, actionitems.MutationOptions{},
		func(_ string, _ bool, current rules.Fields) (rules.Write, error) {
			return rules.Update(current, rules.CompletionPatch(true, b.now), b.now), nil
		})
	if err == nil {
		t.Fatal("the caller stayed: this test did not exercise a disconnect")
	}
	if b.stored(t, "a")["completed"] != true {
		t.Fatal("the task itself was not completed")
	}
	snapshot, err := conversation.Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	var data struct {
		Structured struct {
			Items []map[string]any `firestore:"action_items"`
		} `firestore:"structured"`
	}
	if err := snapshot.DataTo(&data); err != nil {
		t.Fatal(err)
	}
	if items := data.Structured.Items; len(items) != 1 || items[0]["completed"] != true {
		t.Errorf("conversation rows = %v, want the completion", items)
	}
}
