package actionitemstore_test

import (
	"maps"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

// backend/database/action_items.py:204-210 and :354-379: Python answers a hidden task as one that
// does not exist, on the share routes and on every single-task route.
func TestAHiddenTaskIsAnsweredAsOneThatDoesNotExist(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	recipient := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: a.uid + "-recipient"}, Unit: "action-items", Method: "POST", Pattern: "/v1/action-items/accept"})
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}, Unit: "action-items", Method: "GET", Pattern: "/v1/action-items/shared/{token}"})
	for name, marker := range map[string]map[string]any{
		"quarantined": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"},
		"hidden": {"hidden": true}, "suppressed": {"suppressed": true},
	} {
		row := map[string]any{"description": "synthetic", "completed": false}
		maps.Copy(row, marker)
		a.seed(t, name, row)
		token, err := a.store.PutShare(t.Context(), a.call, "Sam", []string{name})
		if err != nil {
			t.Fatal(err)
		}
		out, err := a.do(t, public, "GET /v1/action-items/shared/{token}", request{path: map[string]string{"token": token}})
		if err != nil {
			t.Fatal(err)
		}
		if body := decoded(t, out); body["count"] != float64(0) || len(cast[[]any](body["tasks"])) != 0 {
			t.Errorf("%s: preview = %v", name, body)
		}
		if gone := a.refused(t, recipient, "POST /v1/action-items/accept", request{body: `{"token":"` + token + `"}`}); gone.Status != 404 || gone.Detail != "Shared tasks were deleted or not found" {
			t.Errorf("%s: accept = %v", name, gone)
		}
		for route, r := range map[string]request{
			"GET /v1/action-items/{action_item_id}":             {},
			"PATCH /v1/action-items/{action_item_id}":           {body: `{"description":"new"}`},
			"PATCH /v1/action-items/{action_item_id}/completed": {query: map[string]string{"completed": "true"}},
			"DELETE /v1/action-items/{action_item_id}":          {},
			"POST /v1/action-items/share":                       {body: `{"task_ids":["` + name + `"]}`},
		} {
			r.path = map[string]string{"action_item_id": name}
			if refused := a.refused(t, a.call, route, r); refused.Status != 404 || refused.Detail != "Action item not found" {
				t.Errorf("%s: %s = %v", name, route, refused)
			}
		}
		synced := a.ok(t, "PATCH /v1/action-items/sync-batch", request{body: `{"items":[{"id":"` + name + `","exported":true}]}`})
		if synced["updated_count"] != float64(0) || !slices.Equal(texts(synced["missing_ids"]), []string{name}) {
			t.Errorf("%s: sync = %v", name, synced)
		}
		// Python's reorder has no visibility check, so it still succeeds.
		moved := a.ok(t, "PATCH /v1/action-items/batch", request{body: `{"items":[{"id":"` + name + `","sort_order":3}]}`})
		if moved["updated_count"] != float64(1) {
			t.Errorf("%s: reorder = %v", name, moved)
		}
	}
}

func TestMarkerFailureTask(t *testing.T) {
	a := serve(t, options{})
	a.seed(t, "task", map[string]any{"description": "orchard", "conversation_id": "a/b"})
	e := a.refused(t, a.call, "GET /v1/action-items/{action_item_id}", item("task"))
	if e.Status != 503 || e.Detail != "Action items temporarily unavailable" {
		t.Fatal(e)
	}
}

func TestDeletedSourceShare(t *testing.T) {
	a := serve(t, options{})
	a.seed(t, "task", map[string]any{"description": "orchard", "conversation_id": "gone"})
	if _, err := a.docs.Raw.Doc("users/"+a.uid+"/deleted_conversations/gone").Set(t.Context(), map[string]any{"id": "gone"}); err != nil {
		t.Fatal(err)
	}
	if e := a.refused(t, a.call, "POST /v1/action-items/share", request{body: `{"task_ids":["task"]}`}); e.Status != 404 {
		t.Fatal(e)
	}
}
