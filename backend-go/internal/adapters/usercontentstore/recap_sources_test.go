package usercontentstore_test

import (
	"errors"
	"fmt"
	"maps"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// list is one recap section whose rows name their conversations in field.
func list(section, field string, sources ...any) map[string]any {
	rows := make([]any, 0, len(sources))
	for _, source := range sources {
		rows = append(rows, map[string]any{field: source})
	}
	return map[string]any{section: rows}
}

// The fields are those of _summary_sources (backend/database/conversation_sources.py).
func TestSharedHidesARecapWithADeletedSource(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	owner := "users/" + b.owner + "/"
	b.setDoc(t, owner+"deleted_conversations/gone", map[string]any{"conversation_id": "gone"})
	b.setDoc(t, "users/other/deleted_conversations/kept", map[string]any{"conversation_id": "kept"})
	// A merge leaves either a redirect alone or a marker that names the survivor.
	b.setDoc(t, owner+"conversations/redirected", map[string]any{"deleted": true, "sync_merged_into": "kept"})
	b.setDoc(t, owner+"deleted_conversations/merged", map[string]any{"conversation_id": "merged", "sync_merged_into": "kept"})
	b.setDoc(t, owner+"conversations/kept", map[string]any{"sync_merged_from": []any{"redirected", "merged"}})
	b.setDoc(t, owner+"conversations/gone", map[string]any{"id": "gone"})
	b.setDoc(t, owner+"conversations/hidden", map[string]any{"deleted": true})
	b.setDoc(t, "users/other/conversations/erased", map[string]any{"id": "erased"})
	for source, into := range map[string]string{"twice": "redirected", "to-gone": "gone", "to-erased": "erased"} {
		b.setDoc(t, owner+"conversations/"+source, map[string]any{"deleted": true, "sync_merged_into": into})
	}

	routes := usercontent.Unit(b.base.Ports(), clock.Fixed{T: b.now}).Routes
	shared := routes[slices.IndexFunc(routes, func(r apix.Route) bool {
		return r.Pattern == "/v1/daily-summaries/{summary_id}/shared"
	})]
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	read := func(id string) (any, *apix.Error) {
		out, err := shared.Handle(t.Context(), public, apix.Input{Path: func(string) string { return id }})
		if refusal, ok := errors.AsType[*apix.Error](err); ok {
			return out.Body, refusal
		}
		if err != nil {
			t.Fatal(err)
		}
		return out.Body, nil
	}
	_, missing := read(b.owner + "-absent")
	if missing == nil || missing.Status != 404 || missing.Detail != "Daily summary not found" {
		t.Fatalf("a missing recap answered %+v", missing)
	}

	many := make([]any, 0, 101)
	for i := range 100 {
		id := fmt.Sprintf("a-%03d", i)
		b.setDoc(t, owner+"conversations/"+id, map[string]any{"id": id})
		many = append(many, id)
	}
	for name, tc := range map[string]struct {
		sections map[string]any
		status   int
	}{
		"no stored sources":          {nil, 200},
		"empty source ids":           {list("decisions_made", "conversation_id", nil, ""), 200},
		"live sources":               {list("highlights", "conversation_ids", append(many, "kept", "kept")), 200},
		"no longer stored":           {list("highlights", "conversation_ids", []any{"kept", "erased"}), 404},
		"hidden without a marker":    {list("highlights", "conversation_ids", []any{"hidden"}), 404},
		"only in the carry list":     {map[string]any{"carry_conversation_ids": []any{"gone"}}, 200},
		"malformed sections":         {map[string]any{"highlights": nil, "conversation_refs": "gone", "locations": map[string]any{"a": map[string]any{"conversation_id": "gone"}}}, 200},
		"malformed rows":             {map[string]any{"conversation_refs": []any{"gone", 7, nil, map[string]any{"id": 7}}}, 200},
		"merged, redirect only":      {list("highlights", "conversation_ids", []any{"redirected"}), 200},
		"merged twice":               {list("highlights", "conversation_ids", []any{"twice"}), 200},
		"merged, then deleted":       {list("highlights", "conversation_ids", []any{"to-gone"}), 404},
		"merged, then erased":        {list("highlights", "conversation_ids", []any{"to-erased"}), 404},
		"merged, with a marker":      {list("highlights", "conversation_ids", []any{"merged"}), 404},
		"one of several highlights":  {list("highlights", "conversation_ids", []any{"kept"}, []any{"kept", "gone"}), 404},
		"one of several tasks":       {list("action_items", "source_conversation_id", "kept", "gone"), 404},
		"a decision":                 {list("decisions_made", "conversation_id", "gone"), 404},
		"a nugget":                   {list("knowledge_nuggets", "conversation_id", "gone"), 404},
		"a private question":         {list("unresolved_questions", "conversation_id", "gone"), 404},
		"a private location":         {list("locations", "conversation_id", "gone"), 404},
		"a private reference":        {list("conversation_refs", "id", "gone"), 404},
		"a list in place of one id":  {list("locations", "conversation_id", []any{"gone"}), 404},
		"private, unreadable marker": {map[string]any{"visibility": "private", "conversation_refs": []any{map[string]any{"id": "a/b"}}}, 404},
		"hidden, unreadable marker":  {map[string]any{"hidden": true, "conversation_refs": []any{map[string]any{"id": "a/b"}}}, 404},
		"after 100 other sources":    {list("highlights", "conversation_ids", append(many, "gone")), 404},
		"a marker read that fails":   {list("highlights", "conversation_ids", []any{"kept", "__reserved__"}), 503},
		"an id that names no marker": {list("highlights", "conversation_ids", []any{"kept", "a/b"}), 503},
	} {
		row := map[string]any{"headline": "synthetic", "date": "2026-01-02", "visibility": "shared"}
		maps.Copy(row, tc.sections)
		id := b.owner + "-" + name
		b.setDoc(t, owner+"daily_summaries/"+id, row)
		b.setRedis(t, "daily-summary:"+id, b.owner)
		body, refusal := read(id)
		recap, shown := body.(usercontent.Record)
		switch {
		case tc.status == 200:
			if refusal != nil || !shown || recap["headline"] != "synthetic" {
				t.Errorf("%s: %v, %v", name, body, refusal)
			}
		case shown || refusal == nil || refusal.Status != tc.status:
			t.Errorf("%s: %v, %v, want %d", name, body, refusal, tc.status)
		case tc.status == 404 && (refusal.Reason != missing.Reason || refusal.Detail != missing.Detail):
			t.Errorf("%s: %+v differs from a missing recap", name, refusal)
		}
	}
}

func TestOwnerRecapVisibility(t *testing.T) {
	b := openSliceBBench(t)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: b.owner}})
	root := "users/" + b.owner + "/"
	b.setDoc(t, root+"deleted_conversations/gone", map[string]any{"id": "gone"})
	for i, extra := range []map[string]any{{"hidden": true}, {"home_hidden_reason": "pre_account_untrusted_capture"}, list("highlights", "conversation_ids", []any{"gone"}), list("conversation_refs", "id", "missing-but-unmarked")} {
		id := fmt.Sprint(i)
		row := map[string]any{"id": id, "date": fmt.Sprintf("2026-03-0%d", 4-i), "headline": "orchard"}
		maps.Copy(row, extra)
		b.setDoc(t, root+"daily_summaries/"+id, row)
		if i < 3 {
			if e := b.base.Visibility(t.Context(), call, id, "shared"); !errors.Is(e, usercontent.ErrMissing) {
				t.Errorf("visibility %s: %v", id, e)
			}
		}
		_, err := b.base.Recap(t.Context(), call, id)
		if i < 3 && !errors.Is(err, usercontent.ErrMissing) || i == 3 && err != nil {
			t.Fatalf("detail %s: %v", id, err)
		}
	}
	for _, query := range []string{"", "orchard"} {
		rows, err := b.base.Recaps(t.Context(), call, usercontent.Page{Limit: 1, Query: query})
		if err != nil || len(rows) != 1 || rows[0]["id"] != "3" {
			t.Fatalf("query %q: %v %v", query, rows, err)
		}
	}
}

func TestRecapSearchVisibleWindow(t *testing.T) {
	b := openSliceBBench(t)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: b.owner}})
	batch := b.docs.Raw.Batch()
	for i := range 367 {
		id := fmt.Sprintf("%03d", 367-i)
		row := map[string]any{"date": id, "id": id, "hidden": i == 0}
		if i >= 365 {
			row["headline"] = "orchard"
		}
		batch.Set(b.docs.Raw.Doc("users/"+b.owner+"/daily_summaries/"+id), row)
	}
	if _, err := batch.Commit(t.Context()); err != nil {
		t.Fatal(err)
	}
	rows, err := b.base.Recaps(t.Context(), call, usercontent.Page{Limit: 10, Query: "orchard"})
	if err != nil || len(rows) != 1 || rows[0]["id"] != "002" {
		t.Fatalf("%v %v", rows, err)
	}
}

// Hidden recaps can use up the whole scan: search then answers with the matches it found.
func TestRecapSearchPastScan(t *testing.T) {
	b := openSliceBBench(t)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: b.owner}})
	for from := 0; from < 1001; from += 400 {
		batch := b.docs.Raw.Batch()
		for i := from; i < min(from+400, 1001); i++ {
			id := fmt.Sprintf("%04d", 1001-i)
			row := map[string]any{"date": id, "id": id, "hidden": i >= 1 && i < 900}
			if i == 0 || i == 950 {
				row["headline"] = "orchard"
			}
			batch.Set(b.docs.Raw.Doc("users/"+b.owner+"/daily_summaries/"+id), row)
		}
		if _, err := batch.Commit(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	rows, err := b.base.Recaps(t.Context(), call, usercontent.Page{Limit: 10, Query: "orchard"})
	if err != nil || len(rows) != 2 {
		t.Fatalf("%v %v", rows, err)
	}
}
