package usercontentstore_test

import (
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"
	"testing"
	"time"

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

// The fields are those of summary_sources (backend/database/conversation_sources.py).
func TestSharedHidesARecapWithADeletedSource(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	owner := "users/" + b.owner + "/"
	// Of another day, so a recap that lists no conversations stays open.
	b.setDoc(t, owner+"deleted_conversations/gone", map[string]any{"conversation_id": "gone", "started_at": "2025-06-01T10:00:00Z"})
	b.setDoc(t, "users/other/deleted_conversations/kept", map[string]any{"conversation_id": "kept"})
	// A merge leaves either a redirect alone or a marker that names the survivor.
	b.setDoc(t, owner+"conversations/redirected", map[string]any{"deleted": true, "sync_merged_into": "kept"})
	b.setDoc(t, owner+"deleted_conversations/merged", map[string]any{"conversation_id": "merged", "sync_merged_into": "kept"})
	b.setDoc(t, owner+"conversations/kept", map[string]any{"sync_merged_from": []any{"redirected", "merged"}})
	b.setDoc(t, owner+"conversations/gone", map[string]any{"id": "gone"})
	b.setDoc(t, owner+"conversations/hidden", map[string]any{"deleted": true})
	b.setDoc(t, owner+"conversations/early", map[string]any{"pre_pairing_quarantined": true})
	b.setDoc(t, owner+"conversations/early-reason", map[string]any{"home_hidden_reason": "pre_account_untrusted_capture"})
	b.setDoc(t, owner+"conversations/early-merged", map[string]any{"pre_pairing_quarantined": true, "sync_merged_into": "kept"})
	b.setDoc(t, owner+"conversations/off-home", map[string]any{"home_hidden": true, "home_hidden_reason": "another"})
	b.setDoc(t, "users/other/conversations/erased", map[string]any{"id": "erased"})
	for source, into := range map[string]string{"twice": "redirected", "to-gone": "gone", "to-early": "early", "to-erased": "erased"} {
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
		"an early recording":         {list("highlights", "conversation_ids", []any{"kept", "early"}), 404},
		"an early one by its reason": {list("highlights", "conversation_ids", []any{"early-reason"}), 404},
		"merged into an early one":   {list("highlights", "conversation_ids", []any{"to-early"}), 404},
		"only in the carry list":     {map[string]any{"carry_conversation_ids": []any{"gone"}}, 200},
		"malformed sections":         {map[string]any{"highlights": nil, "conversation_refs": "gone", "locations": map[string]any{"a": map[string]any{"conversation_id": "gone"}}}, 404},
		"malformed rows":             {map[string]any{"conversation_refs": []any{"gone", 7, nil, map[string]any{"id": 7}}}, 404},
		"merged, redirect only":      {list("highlights", "conversation_ids", []any{"redirected"}), 200},
		"merged twice":               {list("highlights", "conversation_ids", []any{"twice"}), 200},
		"merged, then deleted":       {list("highlights", "conversation_ids", []any{"to-gone"}), 404},
		"merged, then erased":        {list("highlights", "conversation_ids", []any{"to-erased"}), 404},
		"an early one, merged on":    {list("earlier_recap_refs", "id", "early-merged"), 404},
		"early behind a recap":       {list("earlier_recap_refs", "id", "to-early"), 404},
		"hidden from Home only":      {list("earlier_recap_refs", "id", "off-home"), 200},
		"merged, with a marker":      {list("highlights", "conversation_ids", []any{"merged"}), 404},
		"one of several highlights":  {list("highlights", "conversation_ids", []any{"kept"}, []any{"kept", "gone"}), 404},
		"one of several tasks":       {list("action_items", "source_conversation_id", "kept", "gone"), 404},
		"a decision":                 {list("decisions_made", "conversation_id", "gone"), 404},
		"a nugget":                   {list("knowledge_nuggets", "conversation_id", "gone"), 404},
		"a private question":         {list("unresolved_questions", "conversation_id", "gone"), 404},
		"a private location":         {list("locations", "conversation_id", "gone"), 404},
		"a private reference":        {list("conversation_refs", "id", "gone"), 404},
		"behind an earlier recap":    {list("earlier_recap_refs", "id", "gone"), 404},
		// Earlier sources that can't be read, as in test_shared_recap_deleted_source.py.
		"earlier: nothing":           {map[string]any{"earlier_recap_refs": nil}, 200},
		"earlier: empty":             {map[string]any{"earlier_recap_refs": []any{}}, 200},
		"earlier: no text":           {map[string]any{"earlier_recap_refs": ""}, 503},
		"earlier: a name":            {map[string]any{"earlier_recap_refs": "kept"}, 503},
		"earlier: a number":          {map[string]any{"earlier_recap_refs": 7}, 503},
		"earlier: false":             {map[string]any{"earlier_recap_refs": false}, 503},
		"earlier: an empty map":      {map[string]any{"earlier_recap_refs": map[string]any{}}, 503},
		"earlier: a map":             {map[string]any{"earlier_recap_refs": map[string]any{"id": "kept"}}, 503},
		"earlier: names":             {map[string]any{"earlier_recap_refs": []any{"kept"}}, 503},
		"earlier: a null entry":      {map[string]any{"earlier_recap_refs": []any{nil}}, 503},
		"earlier: an empty entry":    {map[string]any{"earlier_recap_refs": []any{map[string]any{}}}, 503},
		"earlier: a null id":         {list("earlier_recap_refs", "id", nil), 503},
		"earlier: an empty id":       {list("earlier_recap_refs", "id", ""), 503},
		"earlier: a number as id":    {list("earlier_recap_refs", "id", 7), 503},
		"earlier: a list as id":      {list("earlier_recap_refs", "id", []any{"kept"}), 503},
		"earlier: a path as id":      {list("earlier_recap_refs", "id", "a/b"), 503},
		"earlier: dots as id":        {list("earlier_recap_refs", "id", ".."), 503},
		"earlier: a reserved id":     {list("earlier_recap_refs", "id", "__kept__"), 503},
		"earlier: a long id":         {list("earlier_recap_refs", "id", "kept", strings.Repeat("x", 1501)), 503},
		"earlier: private":           {map[string]any{"visibility": "private", "earlier_recap_refs": 7}, 404},
		"a list in place of one id":  {list("locations", "conversation_id", []any{"gone"}), 404},
		"private, unreadable marker": {map[string]any{"visibility": "private", "conversation_refs": []any{map[string]any{"id": "a/b"}}}, 404},
		"hidden, unreadable marker":  {map[string]any{"hidden": true, "conversation_refs": []any{map[string]any{"id": "a/b"}}}, 404},
		"after 100 other sources":    {list("highlights", "conversation_ids", append(many, "gone")), 404},
		"a reserved id":              {list("highlights", "conversation_ids", []any{"kept", "__reserved__"}), 404},
		"an id that names no marker": {list("highlights", "conversation_ids", []any{"kept", "a/b"}), 404},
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

// A deletion that was over before the recap was written took nothing from it. The other cases are in
// contracts/public_answer_sources.json, which can't hold a stored time.
func TestSharedLooksOnlyAtDeletionsAfterARecapWasWritten(t *testing.T) {
	t.Parallel()
	written := time.Date(2026, 1, 2, 20, 0, 0, 0, time.UTC)
	for name, tc := range map[string]struct {
		created any
		deleted time.Time
		status  int
	}{
		"long before":               {written.Format(time.RFC3339), written.Add(-time.Hour - time.Second), 200},
		"while it was written":      {written.Format(time.RFC3339), written.Add(-time.Hour), 404},
		"after it, a stored time":   {written, written.Add(time.Minute), 404},
		"before it, a stored time":  {written, written.Add(-2 * time.Hour), 200},
		"nobody knows when written": {nil, written.Add(-24 * time.Hour), 404},
	} {
		b := openSliceBBench(t)
		b.setDoc(t, "users/"+b.owner+"/deleted_conversations/gone", map[string]any{
			"deleted_at": tc.deleted, "started_at": written.Add(-3 * time.Hour),
		})
		if got := openRecap(t, b, b.base, map[string]any{"created_at": tc.created}); got != tc.status {
			t.Errorf("%s: %d, want %d", name, got, tc.status)
		}
	}
}

func TestSharedClosesAnUnlistedRecapBehindTooManyDeletions(t *testing.T) {
	t.Parallel()
	for records, status := range map[int]int{499: 200, 500: 404} {
		b := openSliceBBench(t)
		for i := range records {
			b.setDoc(t, fmt.Sprintf("users/%s/deleted_conversations/%d", b.owner, i), map[string]any{"started_at": "2025-06-01T10:00:00Z"})
		}
		if got := openRecap(t, b, b.base, nil); got != status {
			t.Errorf("%d deletions: %d, want %d", records, got, status)
		}
	}
}
