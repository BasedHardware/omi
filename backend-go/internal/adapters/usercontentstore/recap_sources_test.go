package usercontentstore_test

import (
	"errors"
	"fmt"
	"maps"
	"slices"
	"testing"

	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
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
	b.setDoc(t, owner+"conversations/early", map[string]any{"pre_pairing_quarantined": true})
	b.setDoc(t, owner+"conversations/early-reason", map[string]any{"home_hidden_reason": "pre_account_untrusted_capture"})
	b.setDoc(t, owner+"conversations/withdrawn", map[string]any{"v3_owner_deleted": true})
	b.setDoc(t, owner+"conversations/withdrawn-at", map[string]any{"v3_owner_deleted": b.now})
	b.setDoc(t, "users/other/conversations/erased", map[string]any{"id": "erased"})
	for source, into := range map[string]string{"twice": "redirected", "to-gone": "gone", "to-early": "early", "to-withdrawn": "withdrawn", "to-erased": "erased"} {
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
		"no stored sources":           {nil, 200},
		"empty source ids":            {list("decisions_made", "conversation_id", nil, ""), 200},
		"live sources":                {list("highlights", "conversation_ids", append(many, "kept", "kept")), 200},
		"no longer stored":            {list("highlights", "conversation_ids", []any{"kept", "erased"}), 404},
		"hidden without a marker":     {list("highlights", "conversation_ids", []any{"hidden"}), 404},
		"an early recording":          {list("highlights", "conversation_ids", []any{"kept", "early"}), 404},
		"an early one by its reason":  {list("highlights", "conversation_ids", []any{"early-reason"}), 404},
		"merged into an early one":    {list("highlights", "conversation_ids", []any{"to-early"}), 404},
		"a withdrawn recording":       {list("highlights", "conversation_ids", []any{"kept", "withdrawn"}), 404},
		"withdrawn at a time":         {list("highlights", "conversation_ids", []any{"withdrawn-at"}), 404},
		"merged into a withdrawn one": {list("highlights", "conversation_ids", []any{"to-withdrawn"}), 404},
		"only in the carry list":      {map[string]any{"carry_conversation_ids": []any{"gone"}}, 200},
		"malformed sections":          {map[string]any{"highlights": nil, "conversation_refs": "gone", "locations": map[string]any{"a": map[string]any{"conversation_id": "gone"}}}, 200},
		"malformed rows":              {map[string]any{"conversation_refs": []any{"gone", 7, nil, map[string]any{"id": 7}}}, 200},
		"merged, redirect only":       {list("highlights", "conversation_ids", []any{"redirected"}), 200},
		"merged twice":                {list("highlights", "conversation_ids", []any{"twice"}), 200},
		"merged, then deleted":        {list("highlights", "conversation_ids", []any{"to-gone"}), 404},
		"merged, then erased":         {list("highlights", "conversation_ids", []any{"to-erased"}), 404},
		"merged, with a marker":       {list("highlights", "conversation_ids", []any{"merged"}), 404},
		"one of several highlights":   {list("highlights", "conversation_ids", []any{"kept"}, []any{"kept", "gone"}), 404},
		"one of several tasks":        {list("action_items", "source_conversation_id", "kept", "gone"), 404},
		"a decision":                  {list("decisions_made", "conversation_id", "gone"), 404},
		"a nugget":                    {list("knowledge_nuggets", "conversation_id", "gone"), 404},
		"a private question":          {list("unresolved_questions", "conversation_id", "gone"), 404},
		"a private location":          {list("locations", "conversation_id", "gone"), 404},
		"a private reference":         {list("conversation_refs", "id", "gone"), 404},
		"a list in place of one id":   {list("locations", "conversation_id", []any{"gone"}), 404},
		"private, unreadable marker":  {map[string]any{"visibility": "private", "conversation_refs": []any{map[string]any{"id": "a/b"}}}, 404},
		"hidden, unreadable marker":   {map[string]any{"hidden": true, "conversation_refs": []any{map[string]any{"id": "a/b"}}}, 404},
		"after 100 other sources":     {list("highlights", "conversation_ids", append(many, "gone")), 404},
		"a marker read that fails":    {list("highlights", "conversation_ids", []any{"kept", "__reserved__"}), 503},
		"an id that names no marker":  {list("highlights", "conversation_ids", []any{"kept", "a/b"}), 503},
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

func TestRecapMarkerFailureReturnsNoRows(t *testing.T) {
	b := openSliceBBench(t)
	ctx := t.Context()
	owner := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: b.owner}})
	public := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	b.setRedis(t, "daily-summary:"+b.owner, b.owner)
	for _, n := range []int{1, 10} {
		ids := make([]any, n)
		for i := range ids {
			ids[i] = fmt.Sprintf("source-%d", i)
		}
		row := list("highlights", "conversation_ids", ids)
		row["date"], row["headline"], row["visibility"] = "2026-01-02", "Rain", "shared"
		b.setDoc(t, "users/"+b.owner+"/daily_summaries/"+b.owner, row)
		t.Run(fmt.Sprintf("sources-%d", n), func(t *testing.T) {
			docs := b.docs.Refusing(t, codes.PermissionDenied, "deleted_conversations")
			store := usercontentstore.New(docs, b.cache, clock.Fixed{T: b.now}, nil)
			for _, query := range []string{"", "rain"} {
				rows, err := store.Recaps(ctx, owner, usercontent.Page{Limit: 1, Query: query})
				if err == nil || len(rows) != 0 {
					t.Errorf("unchecked recap page on marker failure: %v", err)
				}
			}
			if got, err := store.Recap(ctx, owner, b.owner); err == nil || got != nil {
				t.Errorf("unchecked detail on marker failure: %v", err)
			}
			if got, err := store.Shared(ctx, public, b.owner); !errors.Is(err, usercontent.ErrUnavailable) || got != nil {
				t.Errorf("unchecked shared recap on marker failure: %v", err)
			}
		})
	}
}
