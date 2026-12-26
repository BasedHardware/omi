package conversationwritestore

import (
	"context"
	"errors"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversationwrites"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversationwrites/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestVisibilityHintsRespectOwner(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	id := redistest.Unique(t, "note-")
	key := "memories-visibility:" + id
	h := Hints{Redis: client}
	call := apitest.CallForTest(t, owner)
	ctx := t.Context()
	for _, visibility := range []string{"shared", "public"} {
		h.Visibility(ctx, call, id, visibility)
		h.Visibility(ctx, apitest.CallForTest(t, "other"), id, "private")
		if uid, ok, err := client.Get(ctx, key); err != nil || !ok || uid != owner {
			t.Fatalf("mapping %q, %v", uid, err)
		}
		if ttl, _, expires, err := client.TTL(ctx, key); err != nil || !expires || ttl < 23*time.Hour || ttl > 24*time.Hour {
			t.Fatalf("ttl %v, %v", ttl, err)
		}
		if member, err := client.Do(ctx, "SISMEMBER", "public-memories", id); err != nil || member.Int != 1 {
			t.Fatalf("membership %v, %v", member, err)
		}
	}
	h.Visibility(ctx, call, id, "private")
	if _, ok, err := client.Get(ctx, key); ok || err != nil {
		t.Fatalf("mapping survived: %v", err)
	}
	if member, err := client.Do(ctx, "SISMEMBER", "public-memories", id); err != nil || member.Int != 0 {
		t.Fatalf("membership %v, %v", member, err)
	}
}

func TestCustodyBeforeEdit(t *testing.T) {
	for _, fields := range []map[string]any{{"owner_uid": "other", "visibility": "shared", "is_locked": true}, {"deleted": int64(1)}, {"recording": "active"}, {"pre_pairing_quarantined": true}, {"home_hidden_reason": "pre_account_untrusted_capture"}} {
		b, s, call := setup(t, fields)
		for _, kind := range []conversationwrites.Kind{conversationwrites.Title, conversationwrites.Summary, conversationwrites.Starred, conversationwrites.Events, conversationwrites.Visibility} {
			if _, err := s.Apply(t.Context(), call, conversationwrites.Edit{ID: "note", Kind: kind}, nil); !errors.Is(err, rules.ErrMissing) {
				t.Errorf("%s: %v", kind, err)
			}
		}
		if readNote(t, b)["home_source_version"] != nil || b.Exists(t, intentPath()) {
			t.Fatal("refusal wrote effects")
		}
	}
}

func TestConcurrentEditsAndEventReplay(t *testing.T) {
	_, s, call := setup(t, map[string]any{"structured": map[string]any{"events": []any{map[string]any{"title": "event", "start": time.Unix(10, 0)}}}})
	event := conversationwrites.Edit{ID: "note", Kind: conversationwrites.Events, Indices: []int{0, 0}, Values: []bool{false, true}}
	done := make(chan error, 2)
	for _, edit := range []conversationwrites.Edit{event, {ID: "note", Kind: conversationwrites.Title, Text: "updated"}} {
		go func() { _, err := s.Apply(t.Context(), call, edit, nil); done <- err }()
	}
	if err := errors.Join(<-done, <-done); err != nil {
		t.Fatal(err)
	}
	for i := range 2 {
		var row map[string]any
		err := s.Docs.ReadTenant(t.Context(), call, func(tx docstore.TenantReadTx) error {
			found, err := tx.Get([]string{"conversations", "note"}, &row)
			if err == nil && !found {
				return errors.New("edited conversation missing from tenant snapshot")
			}
			return err
		})
		if err != nil {
			t.Fatal(err)
		}
		structured, ok := row["structured"].(map[string]any)
		if !ok {
			t.Fatal(row)
		}
		events, ok := structured["events"].([]any)
		if !ok || structured["title"] != "updated" || len(events) != 1 {
			t.Fatal(row)
		}
		item, ok := events[0].(map[string]any)
		if !ok || item["created"] != true || item["duration"] != int64(30) || item["description"] != "" || item["title"] != "event" {
			t.Fatal(item)
		}
		if i == 0 {
			if _, err := s.Apply(t.Context(), call, event, nil); err != nil {
				t.Fatal(err)
			}
		}
	}
}

func TestMalformedEventsDoNotGetOverwritten(t *testing.T) {
	for _, value := range []any{nil, "legacy", []any{nil}} {
		b, s, call := setup(t, map[string]any{"structured": map[string]any{"events": value}})
		if _, err := s.Apply(t.Context(), call, conversationwrites.Edit{ID: "note", Kind: conversationwrites.Events}, nil); err == nil {
			t.Fatal("accepted malformed array")
		}
		if readNote(t, b)["user_events_revision"] != nil || b.Exists(t, intentPath()) {
			t.Fatal("invalid events were overwritten")
		}
	}
}

func TestTombstoneDuringHealPreventsRetry(t *testing.T) {
	b, s, call := setup(t, map[string]any{"is_locked": true})
	heal := healFixture(func(ctx context.Context, _ apix.Call, id string) conversationwrites.HealResult {
		if _, err := b.Raw.Doc("users/"+owner+"/deleted_conversations/"+id).Set(ctx, map[string]any{"id": id}); err != nil {
			t.Fatal(err)
		}
		return conversationwrites.Healed
	})
	u := conversationwrites.Unit(conversationwrites.Ports{Store: s, Heal: heal, View: (fixtureView{}).Render})
	_, err := u.Routes[0].Handle(t.Context(), call, apix.Input{Path: func(string) string { return "note" }, Query: func(string) []string { return []string{"true"} }})
	response, ok := errors.AsType[*apix.Error](err)
	if !ok || response.Status != 404 || readNote(t, b)["starred"] != nil || b.Exists(t, "users/"+owner+"/episode_links/note") {
		t.Fatalf("unexpected retry result %v", err)
	}
}

func TestPeopleStatsGeneration(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "uid-")
	key := "people_stats:v1:" + uid + ":generation"
	call := apitest.CallForTest(t, uid)
	h := Hints{Redis: client}
	var prior string
	for range 2 {
		h.PeopleStats(t.Context(), call)
		value, ok, err := client.Get(t.Context(), key)
		if !ok || err != nil || len(value) != 32 || value == prior {
			t.Fatalf("generation %q %v", value, err)
		}
		prior = value
	}
	if _, err := client.Del(t.Context(), key); err != nil {
		t.Fatal(err)
	}
}

func TestProjectionFailureRollsBackEdit(t *testing.T) {
	b, s, call := setup(t, nil)
	failure := errors.New("unsupported conversation view")
	_, err := s.Apply(t.Context(), call, conversationwrites.Edit{ID: "note", Kind: conversationwrites.Title, Text: "staged"}, func(row map[string]any, _ conversationwrites.Kind) (map[string]any, error) {
		if row["user_title"] != "staged" {
			t.Error("renderer saw the old title")
		}
		return nil, failure
	})
	if !errors.Is(err, failure) || readNote(t, b)["user_title"] != nil || b.Exists(t, intentPath()) || b.Exists(t, "users/"+owner+"/episode_links/note") || b.Exists(t, "dream_users/"+owner+"/dirty/note") {
		t.Fatalf("projection failure left effects: %v", err)
	}
}
