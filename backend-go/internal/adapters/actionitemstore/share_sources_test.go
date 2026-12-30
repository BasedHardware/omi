package actionitemstore_test

import (
	"maps"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

// visible_action_items (backend/utils/action_item_visibility.py), as both share routes apply it.
// Python previews a link with no task left as an empty list: departure AI-5 in DESIGN.md.
func TestASharedTaskWithADeletedSourceIsAnsweredAsOneThatDoesNotExist(t *testing.T) {
	t.Parallel()
	const preview, accept = "GET /v1/action-items/shared/{token}", "POST /v1/action-items/accept"
	a := serve(t, options{})
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}, Unit: "action-items", Method: "GET", Pattern: "/v1/action-items/shared/{token}"})
	recipient := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: a.uid + "-recipient"}, Unit: "action-items", Method: "POST", Pattern: "/v1/action-items/accept"})
	set := func(path string, fields map[string]any) {
		t.Helper()
		if _, err := a.docs.Raw.Doc("users/"+path).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	set(a.uid+"/deleted_conversations/gone", map[string]any{"conversation_id": "gone"})
	set("other/deleted_conversations/kept", map[string]any{"conversation_id": "kept"})
	// A merge leaves either a redirect alone or a marker that names the survivor.
	set(a.uid+"/conversations/redirected", map[string]any{"deleted": true, "sync_merged_into": "kept"})
	set(a.uid+"/deleted_conversations/merged", map[string]any{"conversation_id": "merged", "sync_merged_into": "kept"})
	for id, source := range map[string]any{
		"null": nil, "empty": "", "kept": "kept", "redirected": "redirected",
		"gone": "gone", "merged": "merged", "refused": "__reserved__", "unnameable": "a/b", "malformed": 7,
	} {
		a.seed(t, id, map[string]any{"description": id, "completed": false, "conversation_id": source})
	}
	a.seed(t, "none", map[string]any{"description": "none", "completed": false})
	a.seed(t, "locked", map[string]any{"description": "locked", "is_locked": true})
	a.seed(t, "removed", map[string]any{"description": "removed", "deleted": true, "conversation_id": "gone"})
	a.seed(t, "removed malformed", map[string]any{"description": "removed", "deleted": true, "conversation_id": 7})
	a.seed(t, "removed unnameable", map[string]any{"description": "removed", "deleted": true, "conversation_id": "a/b"})
	a.seed(t, "hidden unnameable", map[string]any{"description": "hidden", "hidden": true, "conversation_id": "a/b"})

	expired := a.refused(t, public, preview, request{path: map[string]string{"token": "no-such-token"}})
	for name, tc := range map[string]struct {
		tasks, shown    []string
		preview, accept int
	}{
		"no deleted source": {tasks: []string{"none", "null", "empty", "kept", "redirected"}, shown: []string{"none", "null", "empty", "kept", "redirected"}, preview: 200, accept: 200},
		"some deleted":      {tasks: []string{"none", "gone", "kept", "merged", "gone"}, shown: []string{"none", "kept"}, preview: 200, accept: 200},
		"all deleted":       {tasks: []string{"gone", "merged"}, preview: 404, accept: 404},
		"deleted or locked": {tasks: []string{"gone", "locked"}, preview: 404, accept: 402},
		"only locked":       {tasks: []string{"locked"}, preview: 200, accept: 402},
		"no such task":      {tasks: []string{"never"}, preview: 404, accept: 404},
		"some do not exist": {tasks: []string{"never", "none"}, shown: []string{"none"}, preview: 200, accept: 200},
		"missing or locked": {tasks: []string{"never", "locked"}, preview: 404, accept: 402},
		// The owner removed these tasks, so their sources are not checked.
		"only removed":      {tasks: []string{"removed"}, preview: 200, accept: 404},
		"removed or locked": {tasks: []string{"removed", "locked"}, preview: 200, accept: 402},
		"removed, bad source": {
			tasks: []string{"removed malformed", "removed unnameable", "hidden unnameable", "none"}, shown: []string{"none"}, preview: 200, accept: 200,
		},
		"marker read fails": {tasks: []string{"none", "refused"}, preview: 503, accept: 503},
		"unnameable source": {tasks: []string{"none", "unnameable"}, preview: 503, accept: 503},
		"malformed source":  {tasks: []string{"none", "malformed"}, preview: 503, accept: 503},
	} {
		token, err := a.store.PutShare(t.Context(), a.call, "Sam", tc.tasks)
		if err != nil {
			t.Fatal(err)
		}
		link := request{path: map[string]string{"token": token}, body: `{"token":"` + token + `"}`}
		if tc.preview != 200 {
			refusal := a.refused(t, public, preview, link)
			if refusal.Status != tc.preview || tc.preview == 404 && (refusal.Reason != expired.Reason || refusal.Detail != expired.Detail) {
				t.Errorf("%s: preview = %+v, want %d", name, refusal, tc.preview)
			}
		} else if out, err := a.do(t, public, preview, link); err != nil {
			t.Errorf("%s: preview: %v", name, err)
		} else {
			body := decoded(t, out)
			var shown []string
			for _, task := range cast[[]any](body["tasks"]) {
				shown = append(shown, cast[string](cast[map[string]any](task)["description"]))
			}
			if !slices.Equal(shown, tc.shown) || body["count"] != float64(len(tc.shown)) || body["sender_name"] != "Sam" {
				t.Errorf("%s: preview = %v, want %v", name, body, tc.shown)
			}
		}
		if tc.accept != 200 {
			if refusal := a.refused(t, recipient, accept, link); refusal.Status != tc.accept {
				t.Errorf("%s: accept = %v, want %d", name, refusal, tc.accept)
			}
		} else if out, err := a.do(t, recipient, accept, link); err != nil || decoded(t, out)["count"] != float64(len(tc.shown)) {
			t.Errorf("%s: accept = %v, %v, want %d copies", name, out, err, len(tc.shown))
		}
	}
}

// Deleting a conversation writes its marker first and removes its tasks after.
func TestASharedLinkStaysGoneWhileADeleteRemovesItsTasks(t *testing.T) {
	t.Parallel()
	const preview = "GET /v1/action-items/shared/{token}"
	a := serve(t, options{})
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}, Unit: "action-items", Method: "GET", Pattern: "/v1/action-items/shared/{token}"})
	a.seed(t, "task", map[string]any{"description": "synthetic", "conversation_id": "source"})
	token, err := a.store.PutShare(t.Context(), a.call, "Sam", []string{"task"})
	if err != nil {
		t.Fatal(err)
	}
	link := request{path: map[string]string{"token": token}}
	if out, err := a.do(t, public, preview, link); err != nil || decoded(t, out)["count"] != float64(1) {
		t.Fatalf("before the delete: %v, %v", out, err)
	}
	if _, err := a.docs.Raw.Doc("users/"+a.uid+"/deleted_conversations/source").Set(t.Context(), map[string]any{"conversation_id": "source"}); err != nil {
		t.Fatal(err)
	}
	if gone := a.refused(t, public, preview, link); gone.Status != 404 {
		t.Errorf("with the marker written: %v", gone)
	}
	if _, err := a.docs.Raw.Doc("users/" + a.uid + "/action_items/task").Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	if gone := a.refused(t, public, preview, link); gone.Status != 404 {
		t.Errorf("with the task removed: %v", gone)
	}
}

// task_sources (backend/utils/action_item_visibility.py) reads every source, not only conversation_id.
func TestASharedTaskFollowsAllItsSources(t *testing.T) {
	t.Parallel()
	const preview, accept = "GET /v1/action-items/shared/{token}", "POST /v1/action-items/accept"
	a := serve(t, options{})
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}, Unit: "action-items", Method: "GET", Pattern: "/v1/action-items/shared/{token}"})
	recipient := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: a.uid + "-recipient"}, Unit: "action-items", Method: "POST", Pattern: "/v1/action-items/accept"})
	for id, marker := range map[string]map[string]any{
		"gone": {}, "gone too": {}, "merged": {"sync_merged_into": "kept"}, "kept by merge": {"kept_by_merge": true}, "not merged": {"kept_by_merge": false, "sync_merged_into": ""},
	} {
		if _, err := a.docs.Raw.Doc("users/"+a.uid+"/deleted_conversations/"+id).Set(t.Context(), marker); err != nil {
			t.Fatal(err)
		}
	}
	refs := func(ids ...any) []any {
		out := []any{}
		for _, id := range ids {
			out = append(out, map[string]any{"kind": "conversation", "id": id})
		}
		return out
	}
	for name, tc := range map[string]struct {
		task  map[string]any
		shown bool
	}{
		"own kept, other gone":           {map[string]any{"conversation_id": "kept", "provenance": refs("gone")}, true},
		"own gone, other kept":           {map[string]any{"conversation_id": "gone", "provenance": refs("kept")}, false},
		"one of two kept":                {map[string]any{"provenance": refs("gone", "kept")}, true},
		"both gone":                      {map[string]any{"provenance": refs("gone"), "evidence_refs": refs("gone too")}, false},
		"provenance gone":                {map[string]any{"provenance": refs("gone")}, false},
		"evidence gone":                  {map[string]any{"evidence_refs": refs("gone")}, false},
		"source conversation gone":       {map[string]any{"source_conversation_id": "gone"}, false},
		"source conversation kept":       {map[string]any{"source_conversation_id": "kept"}, true},
		"other merged":                   {map[string]any{"provenance": refs("merged")}, true},
		"other kept by merge":            {map[string]any{"provenance": refs("kept by merge")}, true},
		"empty merge fields":             {map[string]any{"provenance": refs("not merged")}, false},
		"own merged":                     {map[string]any{"conversation_id": "merged", "provenance": refs("kept")}, false},
		"other cannot name one":          {map[string]any{"conversation_id": "kept", "provenance": refs("a/b")}, false},
		"source conversation not a name": {map[string]any{"source_conversation_id": 7}, false},
		"other kinds are not sources":    {map[string]any{"provenance": []any{map[string]any{"kind": "message", "id": "gone"}, map[string]any{"kind": "conversation", "id": 7}, "gone"}}, true},
	} {
		row := map[string]any{"description": name, "completed": false}
		maps.Copy(row, tc.task)
		a.seed(t, name, row)
		token, err := a.store.PutShare(t.Context(), a.call, "Sam", []string{name})
		if err != nil {
			t.Fatal(err)
		}
		link := request{path: map[string]string{"token": token}, body: `{"token":"` + token + `"}`}
		if !tc.shown {
			if refusal := a.refused(t, public, preview, link); refusal.Status != 404 {
				t.Errorf("%s: preview = %+v, want 404", name, refusal)
			}
			if refusal := a.refused(t, recipient, accept, link); refusal.Status != 404 {
				t.Errorf("%s: accept = %+v, want 404", name, refusal)
			}
			continue
		}
		if out, err := a.do(t, public, preview, link); err != nil || decoded(t, out)["count"] != float64(1) {
			t.Errorf("%s: preview = %v, %v, want the task", name, out, err)
		}
		if out, err := a.do(t, recipient, accept, link); err != nil || decoded(t, out)["count"] != float64(1) {
			t.Errorf("%s: accept = %v, %v, want one copy", name, out, err)
		}
	}
}
