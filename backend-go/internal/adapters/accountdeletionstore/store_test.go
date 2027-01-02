package accountdeletionstore

import (
	"bytes"
	"context"
	"errors"
	"os"
	"strings"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/accountdeletion"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type fake struct {
	owner string
	fail  string
	calls []string
}

func (*fake) Acquire(context.Context, string, string) error { return nil }
func (*fake) Renew(context.Context, string, string) error   { return nil }
func (*fake) Release(context.Context, string, string) error { return nil }
func (*fake) Clear(context.Context, string, string) error   { return nil }
func (f *fake) Erase(_ context.Context, _ apix.Call, claim api.Claim, name string) error {
	if f.owner != "" && claim.Owner != f.owner {
		return errors.New("incorrect effect owner")
	}
	f.calls = append(f.calls, name)
	if name == f.fail {
		return errors.New("provider unavailable")
	}
	return nil
}

func setup(t *testing.T) (docstoretest.Bench, api.Service, apix.Call, *clock.Fixed, *fake) {
	t.Helper()
	b := docstoretest.Open(t)
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	now := &clock.Fixed{T: time.Unix(1750000000, 0)}
	f := &fake{}
	return b, api.Service{Store: Store{DB: b.Store, Clock: now, Mirror: f}, Effects: f}, c, now, f
}

func put(t *testing.T, b docstoretest.Bench, path string, data api.Record) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}

func check(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func TestLifecycle(t *testing.T) {
	b, s, c, now, f := setup(t)
	ctx := t.Context()
	// Transcript parts as the Go session writer leaves them: live, retired and the marker.
	paths := []string{"users/owner", "users/owner/new/a", "users/owner/conversations/missing/speaker_evidence/a",
		"users/owner/conversations/long", "users/owner/conversations/long/transcript_parts/" + strings.Repeat("a", 64),
		"users/owner/conversations/long/transcript_parts/" + strings.Repeat("b", 64), "users/owner/conversations/long/transcript_parts/_retirement", "rollout_cohorts/owner/children/a", "plugin_user_state/owner", "plugins_data/app", "plugins_data/app/reviews/a", "conversation_finalization_jobs/job", "sync_reprocess_outbox/a", "llm_gateway_attempts/a"}
	for _, p := range paths {
		put(t, b, p, api.Record{"uid": "owner", "keyed_notes_owner": "owner"})
	}
	put(t, b, "users/other", api.Record{"uid": "other"})
	put(t, b, "plugins_data/other", api.Record{"uid": "other"})
	put(t, b, "session_audio_purge_jobs/a", api.Record{"uid": "owner"})
	if !errors.Is(s.Wipe(ctx, c, "unknown"), api.ErrInactive) {
		t.Fatal("missing request")
	}
	a, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 30})
	check(t, err)
	now.T = now.T.Add(time.Hour)
	joined, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 30})
	check(t, err)
	if joined.Job != a.Job || !joined.Due.Equal(a.Due) {
		t.Fatal("deadline changed")
	}
	write := func() error {
		return b.Store.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
			ref, e := docstore.Doc("users", "owner", "new", "a")
			if e != nil {
				return e
			}
			return tx.Set(ref, api.Record{"live": true})
		})
	}
	if !errors.Is(write(), docstore.ErrOwnerDeleting) || !errors.Is(s.Wipe(ctx, c, a.Job), api.ErrEarly) {
		t.Fatal("grace fence")
	}
	check(t, s.Cancel(ctx, c, a.Job))
	check(t, write())
	if !errors.Is(s.Wipe(ctx, c, a.Job), api.ErrInactive) {
		t.Fatal("cancelled")
	}
	next, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 30})
	check(t, err)
	now.T = next.Due
	if !errors.Is(s.Wipe(ctx, c, a.Job), api.ErrInactive) || !errors.Is(s.Cancel(ctx, c, next.Job), api.ErrExpired) {
		t.Fatal("stale job or late restore")
	}
	if len(f.calls) != 0 || !b.Exists(t, "users/owner") {
		t.Fatal("premature effects")
	}
	check(t, s.Wipe(ctx, c, next.Job))
	for _, p := range paths {
		if b.Exists(t, p) {
			t.Errorf("survived: %s", p)
		}
	}
	if !b.Exists(t, "users/other") || !b.Exists(t, "plugins_data/other") {
		t.Fatal("cross-owner deletion")
	}
	if !b.Exists(t, "session_audio_purge_jobs/a") {
		t.Fatal("the wipe removed a row that must outlive it")
	}
	n := len(f.calls)
	if n == 0 || !errors.Is(s.Wipe(ctx, c, next.Job), api.ErrCompleted) || len(f.calls) != n || !errors.Is(write(), docstore.ErrOwnerDeleting) {
		t.Fatal("replay or resurrection")
	}
}

func TestRetry(t *testing.T) {
	b, s, c, now, f := setup(t)
	ctx := t.Context()
	put(t, b, "users/owner", api.Record{"name": "n"})
	a, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 30})
	check(t, err)
	now.T = a.Due
	put(t, b, "legal_holds/owner", api.Record{"active": true})
	if !errors.Is(s.Wipe(ctx, c, a.Job), api.ErrHeld) || len(f.calls) != 0 {
		t.Fatal("ignored hold")
	}
	put(t, b, "legal_holds/owner", api.Record{"active": false, "schema_version": "legal_hold.v1", "issuer": "admin"})
	claim, err := s.Claim(ctx, c, a.Job)
	check(t, err)
	if !errors.Is(s.Wipe(ctx, c, a.Job), api.ErrBusy) {
		t.Fatal("overlapping workers")
	}
	now.T = now.T.Add(lease)
	if !errors.Is(s.Finish(ctx, c, claim, true), api.ErrBusy) {
		t.Fatal("expired worker")
	}
	f.fail = "recordings"
	if s.Wipe(ctx, c, a.Job) == nil || !b.Exists(t, "users/owner") {
		t.Fatal("provider failure lost")
	}
	f.fail = ""
	check(t, s.Wipe(ctx, c, a.Job))
}

func TestPortableSnapshot(t *testing.T) {
	b, _, c, _, _ := setup(t)
	put(t, b, "users/owner/goals/g", api.Record{"title": "test"})
	put(t, b, "users/owner/goals/g/events/e", api.Record{"event": "created"})
	put(t, b, "plugin_user_state/owner", api.Record{"notion_database_id": "new", "notion_crm_api_key": "secret", "zapier_subscribes": []string{"secret"}})
	store := Store{DB: b.Store}
	src := Exporter{Store: store}
	data, err := api.Export(t.Context(), c, src, false)
	check(t, err)
	if bytes.Contains(data, []byte("secret")) || !bytes.Contains(data, []byte(`"parent_id":"g"`)) || bytes.Contains(data, []byte("plugin_integrations")) || bytes.Contains(data, []byte("notion_database_id")) {
		t.Fatalf("wrong export %s", data)
	}
}

// The file holds nothing of a recording that every route answers as missing.
func TestPortableSnapshotLeavesEarlyRecordingsOut(t *testing.T) {
	b, _, c, _, _ := setup(t)
	put(t, b, "users/owner/conversations/later", api.Record{"title": "kept"})
	put(t, b, "users/owner/conversations/later/photos/p", api.Record{"description": "kept"})
	put(t, b, "users/owner/frame_vision_receipts/later", api.Record{"conversation_id": "later", "kept": true})
	put(t, b, "users/owner/action_items/own", api.Record{"description": "harbor", "pre_pairing_quarantined": true})
	put(t, b, "users/owner/action_items/hidden", api.Record{"description": "harbor", "hidden": true})
	put(t, b, "users/owner/memory_items/fine", api.Record{"content": "kept", "promotion": api.Record{"category": "x"}})
	for id, mark := range map[string]api.Record{
		"flag": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"},
		"hidden": {"hidden": true}, "suppressed": {"suppressed": true},
	} {
		put(t, b, "users/owner/memory_items/"+id, api.Record{"content": "harbor", "promotion": mark})
	}
	for id, mark := range map[string]api.Record{
		"flag": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"}, "gone": {"deleted": true}, "withdrawn": {"v3_owner_deleted": true}, "withdrawn-at": {"v3_owner_deleted": time.Now()},
	} {
		mark["title"] = "harbor"
		put(t, b, "users/owner/conversations/"+id, mark)
		put(t, b, "users/owner/conversations/"+id+"/photos/p", api.Record{"description": "harbor"})
		for _, collection := range []string{"frame_requests", "frame_vision_receipts", "conversation_keyframe_jobs", "action_items", "memories"} {
			put(t, b, "users/owner/"+collection+"/"+id, api.Record{"conversation_id": id, "state": "expired", "cleanup_state": "deleted", "text": "harbor"})
		}
	}
	src := Exporter{DB: b.Store}
	data, err := api.Export(t.Context(), c, src, false)
	check(t, err)
	if bytes.Contains(data, []byte("harbor")) || bytes.Count(data, []byte("kept")) < 3 {
		t.Fatalf("wrong export %s", data)
	}
}

func TestRedis(t *testing.T) {
	r := Redis{redistest.Open(t, os.Getenv)}
	uid := redistest.Unique(t, "erase")
	ctx := t.Context()
	check(t, r.Acquire(ctx, uid, "a"))
	if !errors.Is(r.Acquire(ctx, uid, "b"), api.ErrBusy) {
		t.Fatal("duplicate lock")
	}
	check(t, r.Release(ctx, uid, "b"))
	check(t, r.Renew(ctx, uid, "a"))
	check(t, r.Client.SetEX(ctx, "notion_database_id:"+uid, "db", time.Minute))
	_, err := r.Client.Do(ctx, "SADD", "zapier_subscribes:"+uid, "hook")
	check(t, err)
	_, err = r.Client.Do(ctx, "SADD", "notion_crm_refused:"+uid, "conversation")
	check(t, err)
	_, err = r.Client.Do(ctx, "SADD", "notion_crm_skipped:"+uid, "conversation")
	check(t, err)
	_, err = r.Client.Do(ctx, "ZADD", "notion_crm_deliveries:"+uid, "1", "saved:delivery")
	check(t, err)
	_, err = r.Client.Do(ctx, "ZADD", "zapier_delivered:"+uid, "1", "delivery:digest")
	check(t, err)
	check(t, r.Clear(ctx, uid, "a"))
	check(t, r.Release(ctx, uid, "a"))
	remaining, err := r.Client.Do(ctx, "EXISTS", "notion_database_id:"+uid, "zapier_subscribes:"+uid,
		"notion_crm_refused:"+uid, "notion_crm_skipped:"+uid,
		"notion_crm_deliveries:"+uid, "zapier_delivered:"+uid)
	check(t, err)
	if remaining.Int != 0 {
		t.Fatal("mirror survived")
	}
}

func TestLiveWipe(t *testing.T) {
	r := Redis{redistest.Open(t, os.Getenv)}
	b := docstoretest.Open(t)
	uid := redistest.Unique(t, "live")
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: uid}})
	now := &clock.Fixed{T: time.Unix(1750000000, 0)}
	s := api.Service{Store: Store{DB: b.Store, Clock: now, Mirror: r}, Effects: &fake{owner: uid}}
	put(t, b, "plugin_user_state/"+uid, api.Record{"multion_user_id": "sample"})
	check(t, r.Client.SetEX(ctx, "plugin_credential_rev:"+uid, "1", time.Minute))
	a, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 30})
	check(t, err)
	now.T = a.Due
	task := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthInternalOIDC}})
	check(t, s.Wipe(ctx, task, a.Job))
	_, ok, err := r.Client.Get(ctx, "plugin_credential_rev:"+uid)
	check(t, err)
	if ok || b.Exists(t, "plugin_user_state/"+uid) {
		t.Fatal("surviving plugin state")
	}
}

func TestConcurrentWrite(t *testing.T) {
	b, s, c, now, _ := setup(t)
	ctx := t.Context()
	a, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 30})
	check(t, err)
	now.T = a.Due
	done := make(chan error, 1)
	go func() { done <- s.Wipe(ctx, c, a.Job) }()
	ref, err := docstore.Doc("users", "owner")
	check(t, err)
	err = b.Store.Fenced(ctx, c, "owner", func(tx *docstore.Tx) error { return tx.Set(ref, api.Record{"live": true}) })
	if !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Errorf("write during deletion: %v", err)
	}
	check(t, <-done)
	if b.Exists(t, "users/owner") {
		t.Fatal("resurrection")
	}
}

func TestParentlessRetry(t *testing.T) {
	b, s, c, now, f := setup(t)
	ctx := t.Context()
	rows := []struct{ path, other, field, value string }{
		{"users/owner/conversations/ghost/transcript_parts/p", "users/other/conversations/ghost/transcript_parts/p", "uid", "owner"},
		{"canonical_memory_maintenance_registry/owner", "canonical_memory_maintenance_registry/other", "uid", "owner"},
		{"dev_api_keys/d", "dev_api_keys/other", "user_id", "owner"},
		{"mcp_api_keys/m", "mcp_api_keys/other", "user_id", "owner"},
		{"mcp_oauth_grants/g", "mcp_oauth_grants/other", "uid", "owner"},
		{"mcp_oauth_access_tokens/t", "mcp_oauth_access_tokens/other", "grant_id", "g"},
		{"mcp_oauth_refresh_tokens/t", "mcp_oauth_refresh_tokens/other", "grant_id", "g"},
		{"mcp_oauth_authorization_codes/c", "mcp_oauth_authorization_codes/other", "uid", "owner"},
		{"play_subscription_purchases/p", "play_subscription_purchases/other", "uid", "owner"},
		{"play_billing_accounts/a", "play_billing_accounts/other", "uid", "owner"},
	}
	for _, row := range rows {
		put(t, b, row.path, api.Record{row.field: row.value})
		put(t, b, row.other, api.Record{row.field: "other"})
	}
	a, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 30})
	check(t, err)
	now.T = a.Due
	f.fail = "lake_keys"
	if err = s.Wipe(ctx, c, a.Job); err == nil {
		t.Fatal("lost post-root error")
	}
	assertRows := func() {
		t.Helper()
		for _, row := range rows {
			if b.Exists(t, row.path) {
				t.Errorf("survivor: %s", row.path)
			}
			if !b.Exists(t, row.other) {
				t.Errorf("deleted another owner: %s", row.other)
			}
		}
	}
	assertRows()
	f.fail = ""
	check(t, s.Wipe(ctx, c, a.Job))
	assertRows()
}

func TestMalformedMarker(t *testing.T) {
	b, s, c, _, f := setup(t)
	b.Mark(t, "owner", api.Record{"wipe_status": "pending_deletion", "wipe_job_id": "job", "wipe_due_at": time.Unix(1, 0)})
	if !errors.Is(s.Wipe(t.Context(), c, "job"), api.ErrInactive) || len(f.calls) > 0 {
		t.Fatal("untrusted marker authorized deletion")
	}
}

func TestAdmissionPolicy(t *testing.T) {
	_, s, c, now, _ := setup(t)
	ctx := t.Context()
	a, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 30})
	check(t, err)
	if !a.Due.Equal(now.T.Add(30 * day)) {
		t.Fatal(a)
	}
	now.T = now.T.Add(time.Hour)
	joined, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 7})
	check(t, err)
	if joined.Job != a.Job || !joined.Due.Equal(a.Due) {
		t.Fatal(joined)
	}
	immediate, err := s.Request(ctx, c, api.Admission{Grace: true, EraseNow: true, WindowDays: 30})
	check(t, err)
	if immediate.Job != a.Job || !immediate.Due.Equal(now.T) {
		t.Fatal(immediate)
	}
	_, err = s.Claim(ctx, c, a.Job)
	check(t, err)
}

func TestImmediateAdmission(t *testing.T) {
	for name, in := range map[string]api.Admission{"zero": {Grace: true}, "no grace": {WindowDays: 30}, "erase now": {Grace: true, WindowDays: 30, EraseNow: true}} {
		t.Run(name, func(t *testing.T) {
			_, s, c, now, _ := setup(t)
			a, err := s.Request(t.Context(), c, in)
			check(t, err)
			if !a.Due.Equal(now.T) || !errors.Is(s.Cancel(t.Context(), c, a.Job), api.ErrExpired) {
				t.Fatal(a)
			}
			_, err = s.Claim(t.Context(), c, a.Job)
			check(t, err)
		})
	}
}

func TestTaskOwner(t *testing.T) {
	b, s, c, now, _ := setup(t)
	ctx := t.Context()
	a, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 1})
	check(t, err)
	task := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthInternalOIDC}})
	if !errors.Is(s.Wipe(ctx, task, a.Job), api.ErrEarly) {
		t.Fatal("ignored deadline")
	}
	now.T = a.Due
	for _, principal := range []apix.Principal{{}, {Tenant: "other"}} {
		caller := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: principal})
		if !errors.Is(s.Wipe(ctx, caller, a.Job), api.ErrInactive) {
			t.Fatal("wrong principal")
		}
	}
	b.Mark(t, "other", api.Record{"uid": "other", "wipe_job_id": a.Job})
	if !errors.Is(s.Wipe(ctx, task, a.Job), api.ErrInactive) {
		t.Fatal("ambiguous job")
	}
	b.Mark(t, "other", api.Record{"uid": "other", "wipe_job_id": "different"})
	put(t, b, "users/owner", api.Record{"name": "owner"})
	put(t, b, "users/other", api.Record{"name": "other"})
	check(t, s.Wipe(ctx, task, a.Job))
	if b.Exists(t, "users/owner") || !b.Exists(t, "users/other") {
		t.Fatal("wrong task owner")
	}
}

func TestDeadLetter(t *testing.T) {
	b, s, c, now, f := setup(t)
	ctx := t.Context()
	put(t, b, "users/owner", api.Record{"name": "n"})
	a, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 30})
	check(t, err)
	now.T = a.Due
	// A worker that dies mid-run never calls Finish; its attempt still counts.
	_, err = s.Claim(ctx, c, a.Job)
	check(t, err)
	now.T = now.T.Add(lease)
	f.fail = "recordings"
	for range maxAttempts - 1 {
		if err = s.Wipe(ctx, c, a.Job); err == nil || errors.Is(err, api.ErrDeadLettered) {
			t.Fatalf("retry before the bound: %v", err)
		}
	}
	f.fail, f.calls = "", nil
	if err = s.Wipe(ctx, c, a.Job); !errors.Is(err, api.ErrDeadLettered) || len(f.calls) != 0 {
		t.Fatalf("exhausted job ran again: %v %v", err, f.calls)
	}
	snap, err := b.Raw.Collection(docstore.MarkerCollection).Doc("owner").Get(ctx)
	check(t, err)
	m := snap.Data()
	// The shared status keeps the owner fenced and leaves Python's retries in charge.
	if m["wipe_status"] != "failed" || m["go_wipe_attempts"] != int64(maxAttempts) ||
		m["wipe_attempts"] != int64(maxAttempts-1) || m["go_dead_lettered_at"] == nil || m["wipe_failed_at"] == nil {
		t.Fatalf("dead-letter marker: %v", m)
	}
	if !b.Exists(t, "users/owner") {
		t.Fatal("refused job erased data")
	}
	ref, err := docstore.Doc("users", "owner")
	check(t, err)
	err = b.Store.Fenced(ctx, c, "owner", func(tx *docstore.Tx) error { return tx.Set(ref, api.Record{"live": true}) })
	if !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("dead-lettered owner unfenced: %v", err)
	}
}

func TestDeadLetterAfterCrashedFinalAttempt(t *testing.T) {
	b, s, c, now, f := setup(t)
	ctx := t.Context()
	put(t, b, "users/owner", api.Record{"name": "n"})
	a, err := s.Request(ctx, c, api.Admission{Grace: true, WindowDays: 30})
	check(t, err)
	now.T = a.Due
	// Every attempt, including the last, dies before Finish.
	for range maxAttempts {
		_, err = s.Claim(ctx, c, a.Job)
		check(t, err)
		// A live final worker is never closed under it.
		if err = s.Wipe(ctx, c, a.Job); !errors.Is(err, api.ErrBusy) {
			t.Fatalf("live lease: %v", err)
		}
		now.T = now.T.Add(lease)
	}
	if err = s.Wipe(ctx, c, a.Job); !errors.Is(err, api.ErrDeadLettered) || len(f.calls) != 0 {
		t.Fatalf("exhausted job: %v %v", err, f.calls)
	}
	marker := func() map[string]any {
		snap, getErr := b.Raw.Collection(docstore.MarkerCollection).Doc("owner").Get(ctx)
		check(t, getErr)
		return snap.Data()
	}
	m := marker()
	// The stuck run is now a failed job Python's reconciler retries with backoff.
	if m["wipe_status"] != "failed" || m["wipe_attempts"] != int64(1) || m["go_lease"] != nil ||
		m["go_dead_lettered_at"] == nil || m["wipe_failed_at"] == nil {
		t.Fatalf("dead-letter marker: %v", m)
	}
	gate, err := b.Raw.Doc("legal_hold_deletion_gates/owner").Get(ctx)
	check(t, err)
	if gate.Data()["state"] != "failed" {
		t.Fatalf("gate still claims the run: %v", gate.Data())
	}
	stamped := m["go_dead_lettered_at"]
	now.T = now.T.Add(time.Hour)
	if err = s.Wipe(ctx, c, a.Job); !errors.Is(err, api.ErrDeadLettered) {
		t.Fatalf("second refusal: %v", err)
	}
	if got := marker()["go_dead_lettered_at"]; got != stamped {
		t.Fatalf("refusal rewrote the dead-letter: %v != %v", got, stamped)
	}
	if !b.Exists(t, "users/owner") {
		t.Fatal("refused job erased data")
	}
}

func TestAnEraseLockWhoseReplyWasLostIsHeldByItsWorker(t *testing.T) {
	uid := redistest.Unique(t, "erase")
	client, lost := redistest.Lossy(t, os.Getenv, uid)
	r := Redis{client}
	if err := r.Acquire(t.Context(), uid, "a"); err != nil || lost() != 1 {
		t.Fatalf("acquire: %v after %d lost replies", err, lost())
	}
	if err := r.Acquire(t.Context(), uid, "b"); !errors.Is(err, api.ErrBusy) {
		t.Fatal(err)
	}
}
