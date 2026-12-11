package conversationwritestore

import (
	"context"
	"errors"
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversationwrites"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversationwrites/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const owner = "uid-test-writer"
const notePath = "users/" + owner + "/conversations/note"

type testDream struct{ fail bool }
type dirtyFixture struct{ fail bool }

func (d testDream) Plan(_ context.Context, tx *docstore.Tx, uid string) (DirtyPlan, error) {
	ref, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	_, err = tx.Get(ref, &struct{}{})
	return dirtyFixture(d), err
}

func (d dirtyFixture) Stage(tx *docstore.Tx, id string) error {
	if d.fail {
		return errors.New("fixture Dream write failure")
	}
	ref, err := docstore.Doc("dream_users", owner, "dirty", id)
	if err != nil {
		return err
	}
	return tx.Set(ref, map[string]any{"id": id})
}

func setup(t *testing.T, fields map[string]any) (docstoretest.Bench, Store, apix.Call) {
	t.Helper()
	b := docstoretest.Open(t)
	row := map[string]any{"id": "note", "structured": map[string]any{"title": "old", "sections": []any{"old"}}}
	maps.Copy(row, fields)
	if _, err := b.Raw.Doc(notePath).Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
	return b, Store{Docs: b.Store, Clock: clock.Fixed{T: time.Unix(100, 0)}, Dream: testDream{}, SearchIntents: true}, apitest.CallForTest(t, owner)
}

func readNote(t *testing.T, b docstoretest.Bench) map[string]any {
	t.Helper()
	row, err := b.Raw.Doc(notePath).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return row.Data()
}

func TestDeletionFenceAndTombstoneRefuseEdits(t *testing.T) {
	for _, tc := range []struct {
		name string
		want error
	}{
		{"D1", docstore.ErrOwnerDeleting}, {"CW-2", rules.ErrMissing},
	} {
		t.Run(tc.name, func(t *testing.T) {
			b, s, call := setup(t, nil)
			if tc.name == "D1" {
				b.Mark(t, owner, map[string]any{"wipe_status": "pending"})
			} else if _, err := b.Raw.Doc("users/"+owner+"/deleted_conversations/note").Set(t.Context(), map[string]any{"id": "note"}); err != nil {
				t.Fatal(err)
			}
			edit := conversationwrites.Edit{ID: "note", Kind: conversationwrites.Title, Text: "new"}
			if _, err := s.Apply(t.Context(), call, edit); !errors.Is(err, tc.want) {
				t.Fatalf("got %v, want %v", err, tc.want)
			}
			if row := readNote(t, b); row["user_title"] != nil || b.Exists(t, intentPath()) ||
				b.Exists(t, "dream_users/"+owner+"/dirty/note") || b.Exists(t, "users/"+owner+"/episode_links/note") ||
				b.Exists(t, "users/"+owner+"/episode_links/home_feed_control") {
				t.Fatalf("refused edit had effects: %v", row)
			}
		})
	}
}

func TestIntentAndDreamCommitWithEdit(t *testing.T) {
	app := "app"
	for _, tc := range []struct {
		name           string
		edit           conversationwrites.Edit
		indexed, dream bool
	}{
		{"title", conversationwrites.Edit{Kind: conversationwrites.Title, Text: "new"}, true, true},
		{"starred", conversationwrites.Edit{Kind: conversationwrites.Starred, Starred: true}, false, false},
		{"visibility", conversationwrites.Edit{Kind: conversationwrites.Visibility, Text: "private"}, false, false},
		{"overview", conversationwrites.Edit{Kind: conversationwrites.Summary, Text: " "}, true, true},
		{"app summary", conversationwrites.Edit{Kind: conversationwrites.Summary, AppID: &app, Text: "new"}, false, true},
		{"events", conversationwrites.Edit{Kind: conversationwrites.Events}, true, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			b, s, call := setup(t, map[string]any{"v3_native_manual_notes_visibility": "visible", "v3_notes_written": true,
				"summary_covers_through": 42, "owner_uid": owner, "home_list_transcript": "stale",
				"home_list_transcript_source_version": "prior", "apps_results": []any{map[string]any{"app_id": "app", "content": "old", "extra": true}}})
			tc.edit.ID = "note"
			committed, err := s.Apply(t.Context(), call, tc.edit)
			if err != nil {
				t.Fatal(err)
			}
			if tc.edit.Kind == conversationwrites.Title || tc.edit.Kind == conversationwrites.Starred {
				snapshot, err := b.Raw.Doc(notePath).Get(t.Context())
				if err != nil {
					t.Fatal(err)
				}
				if !committed.Version.Equal(snapshot.UpdateTime) {
					t.Fatalf("response version %v, want %v", committed.Version, snapshot.UpdateTime)
				}
			}
			if b.Exists(t, intentPath()) != tc.indexed || b.Exists(t, "dream_users/"+owner+"/dirty/note") != tc.dream {
				t.Fatal("wrong durable effects")
			}
			if tc.indexed {
				snapshot, err := b.Raw.Doc(intentPath()).Get(t.Context())
				if err != nil {
					t.Fatal(err)
				}
				job := snapshot.Data()
				requested, timestampOK := job["requested_at"].(time.Time)
				if !timestampOK || requested.Before(snapshot.UpdateTime.Add(-time.Second)) || requested.After(snapshot.ReadTime) {
					t.Fatalf("requested_at %v does not match the emulator commit at %v", job["requested_at"], snapshot.UpdateTime)
				}
				due, ok := job["due_at"].(time.Time)
				if job["uid"] != owner || job["conversation_id"] != "note" || job["requested_revision"] == nil ||
					!ok || !s.Clock.Now().Equal(due) {
					t.Fatalf("unexpected job %v", job)
				}
			}
			row := readNote(t, b)
			if row["home_source_version"] == nil || row["home_list_transcript"] != nil || row["home_list_transcript_source_version"] != nil {
				t.Fatalf("stale Home projection: %v", row)
			}
			for id, key := range map[string]string{"note": "home_dirty", "home_feed_control": "generation"} {
				snapshot, err := b.Raw.Doc("users/" + owner + "/episode_links/" + id).Get(t.Context())
				if err != nil {
					t.Fatal(err)
				}
				if snapshot.Data()[key] == nil || (id == "note" && snapshot.Data()[key] != true) ||
					(id == "home_feed_control" && snapshot.Data()["ready"] != false) {
					t.Fatalf("invalid Home receipt: %v", snapshot.Data())
				}
			}
			if tc.name == "overview" {
				assertCleared(t, row)
			}
			if tc.name == "app summary" {
				apps, ok := row["apps_results"].([]any)
				if !ok || len(apps) != 1 {
					t.Fatalf("array %v", apps)
				}
				if entry, ok := apps[0].(map[string]any); !ok || entry["content"] != "new" || entry["extra"] != true {
					t.Fatalf("array %v", apps)
				}
			}
		})
	}
}

func assertCleared(t *testing.T, row map[string]any) {
	t.Helper()
	for _, key := range []string{"v3_native_manual_notes_visibility", "summary_covers_through"} {
		if value, ok := row[key]; !ok || value != nil {
			t.Fatalf("expected null %s", key)
		}
	}
	structured, ok := row["structured"].(map[string]any)
	if !ok {
		t.Fatalf("invalid structured value: %v", row)
	}
	if _, ok := structured["sections"]; ok || structured["overview"] != " " || structured["title"] != "old" || row["v3_notes_written"] != false {
		t.Fatalf("wrong cleared projection: %v", row)
	}
}

func intentPath() string {
	// Independently calculated from search-index<NUL>uid-test-writer<NUL>note.
	return "conversation_search_index_jobs/6b7abc6fe0bc41df160296433e16bada7916c9af"
}

func TestDreamFailureRollsBackAllEffects(t *testing.T) {
	b, s, call := setup(t, nil)
	s.Dream = testDream{fail: true}
	if _, err := s.Apply(t.Context(), call, conversationwrites.Edit{ID: "note", Kind: conversationwrites.Title, Text: "new"}); err == nil {
		t.Fatal("expected edit to fail")
	}
	if readNote(t, b)["user_title"] != nil || b.Exists(t, intentPath()) ||
		b.Exists(t, "users/"+owner+"/episode_links/note") || b.Exists(t, "users/"+owner+"/episode_links/home_feed_control") {
		t.Fatal("partial edit committed")
	}
}

type healFixture func(context.Context, apix.Call, string) conversationwrites.HealResult

func (f healFixture) Heal(ctx context.Context, call apix.Call, id string) conversationwrites.HealResult {
	return f(ctx, call, id)
}

type fixtureView struct{}

func (fixtureView) Render(_ context.Context, _ apix.Call, row conversationwrites.Committed, _ conversationwrites.Kind) (map[string]any, error) {
	return row.Fields, nil
}

func TestHealGatesAndRereadOnFirestore(t *testing.T) {
	for _, tc := range []struct {
		name             string
		deferred, unlock bool
		result           conversationwrites.HealResult
		status, calls    int
	}{
		{"unavailable", false, false, conversationwrites.RecoveryUnavailable, 503, 1},
		{"deferred", true, false, conversationwrites.NotEligible, 402, 0},
		{"not eligible", false, false, conversationwrites.NotEligible, 402, 1},
		{"healed but still locked", false, false, conversationwrites.Healed, 402, 1},
		{"healed and reread", false, true, conversationwrites.Healed, 200, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			b, s, call := setup(t, map[string]any{"is_locked": true, "processing_deferred": tc.deferred})
			calls := 0
			heal := healFixture(func(ctx context.Context, call apix.Call, id string) conversationwrites.HealResult {
				calls++
				if tc.unlock {
					err := b.Store.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
						ref, err := docstore.Doc("users", owner, "conversations", id)
						if err != nil {
							return err
						}
						return tx.Update(ref, map[string]any{"is_locked": false})
					})
					if err != nil {
						t.Fatal(err)
					}
				}
				return tc.result
			})
			unit := conversationwrites.Unit(conversationwrites.Ports{Store: s, Heal: heal, View: (fixtureView{}).Render})
			out, err := unit.Routes[0].Handle(t.Context(), call, apix.Input{
				Path:  func(string) string { return "note" },
				Query: func(string) []string { return []string{"true"} },
			})
			status := out.Status
			if err != nil {
				var response *apix.Error
				if !errors.As(err, &response) {
					t.Fatal(err)
				}
				status = response.Status
				if tc.status == 503 && response.Detail != "Saved conversation access could not be restored. Please retry." {
					t.Fatalf("wrong recovery detail %v", response.Detail)
				}
			} else if status == 0 {
				status = 200
			}
			if status != tc.status || calls != tc.calls || (readNote(t, b)["starred"] == true) != tc.unlock {
				t.Fatalf("status %d, calls %d, error %v", status, calls, err)
			}
		})
	}
}

func TestStaleVersionRejectsWriteAfterConcurrentEdit(t *testing.T) {
	_, s, call := setup(t, nil)
	ref, err := docstore.Doc("users", owner, "conversations", "note")
	if err != nil {
		t.Fatal(err)
	}
	var stale time.Time
	err = s.Docs.FencedRead(t.Context(), call, owner, func(tx *docstore.Tx) error {
		var readErr error
		stale, readErr = tx.GetVersion(ref, &struct{}{})
		return readErr
	})
	if err != nil {
		t.Fatal(err)
	}
	edit := conversationwrites.Edit{ID: "note", Kind: conversationwrites.Starred, Starred: true}
	done := make(chan error, 1)
	go func() {
		_, writeErr := s.Apply(t.Context(), call, edit)
		done <- writeErr
	}()
	if writeErr := <-done; writeErr != nil {
		t.Fatal(writeErr)
	}

	edit.Starred = false
	err = s.Docs.Fenced(t.Context(), call, owner, func(tx *docstore.Tx) error {
		_, stageErr := s.stage(t.Context(), tx, owner, edit, ref, stale, nil)
		return stageErr
	})
	if err == nil {
		t.Fatal("stale precondition committed over the other writer")
	}
}
