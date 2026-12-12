package accountdeletionstore

import (
	"bytes"
	"context"
	"errors"
	"os"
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
	fail  string
	calls []string
}

func (*fake) Acquire(context.Context, string, string) error { return nil }
func (*fake) Renew(context.Context, string, string) error   { return nil }
func (*fake) Release(context.Context, string, string) error { return nil }
func (*fake) Clear(context.Context, string, string) error   { return nil }
func (*fake) Plugins(context.Context, string) (api.Record, error) {
	return api.Record{"notion_database_id": "old"}, nil
}
func (f *fake) Erase(_ context.Context, _ apix.Call, _ api.Claim, name string) error {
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
	paths := []string{"users/owner", "users/owner/new/a", "users/owner/conversations/missing/speaker_evidence/a", "rollout_cohorts/owner/children/a", "plugin_user_state/owner", "plugins_data/app", "plugins_data/app/reviews/a", "conversation_finalization_jobs/job", "sync_reprocess_outbox/a", "llm_gateway_attempts/a"}
	for _, p := range paths {
		put(t, b, p, api.Record{"uid": "owner", "keyed_notes_owner": "owner"})
	}
	put(t, b, "users/other", api.Record{"uid": "other"})
	put(t, b, "plugins_data/other", api.Record{"uid": "other"})
	if !errors.Is(s.Wipe(ctx, c, "unknown"), api.ErrInactive) {
		t.Fatal("missing request")
	}
	a, err := s.Request(ctx, c)
	check(t, err)
	now.T = now.T.Add(time.Hour)
	joined, err := s.Request(ctx, c)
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
	next, err := s.Request(ctx, c)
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
	n := len(f.calls)
	if n == 0 || !errors.Is(s.Wipe(ctx, c, next.Job), api.ErrCompleted) || len(f.calls) != n || !errors.Is(write(), docstore.ErrOwnerDeleting) {
		t.Fatal("replay or resurrection")
	}
}

func TestRetry(t *testing.T) {
	b, s, c, now, f := setup(t)
	ctx := t.Context()
	put(t, b, "users/owner", api.Record{"name": "n"})
	a, err := s.Request(ctx, c)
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
	b, _, c, now, f := setup(t)
	put(t, b, "users/owner/goals/g", api.Record{"title": "test"})
	put(t, b, "users/owner/goals/g/events/e", api.Record{"event": "created"})
	put(t, b, "plugin_user_state/owner", api.Record{"notion_database_id": "new", "notion_crm_api_key": "secret", "zapier_subscribes": []string{"secret"}})
	store := Store{DB: b.Store, Clock: now, Mirror: f}
	src := Exporter{Store: store}
	data, err := api.Export(t.Context(), c, src, false)
	check(t, err)
	if bytes.Contains(data, []byte("secret")) || !bytes.Contains(data, []byte(`"parent_id":"g"`)) || !bytes.Contains(data, []byte(`"notion_database_id":"new"`)) || bytes.Count(data, []byte("[redacted credential]")) != 2 {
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
	data, err := r.Plugins(ctx, uid)
	check(t, err)
	if data["notion_database_id"] != "db" {
		t.Fatal("legacy fallback")
	}
	check(t, r.Clear(ctx, uid, "a"))
	check(t, r.Release(ctx, uid, "a"))
	data, err = r.Plugins(ctx, uid)
	check(t, err)
	clean, err := redact(nil, data)
	check(t, err)
	if len(clean) != 0 {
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
	s := api.Service{Store: Store{DB: b.Store, Clock: now, Mirror: r}, Effects: &fake{}}
	put(t, b, "plugin_user_state/"+uid, api.Record{"multion_user_id": "sample"})
	check(t, r.Client.SetEX(ctx, "plugin_credential_rev:"+uid, "1", time.Minute))
	a, err := s.Request(ctx, c)
	check(t, err)
	now.T = a.Due
	check(t, s.Wipe(ctx, c, a.Job))
	_, ok, err := r.Client.Get(ctx, "plugin_credential_rev:"+uid)
	check(t, err)
	if ok || b.Exists(t, "plugin_user_state/"+uid) {
		t.Fatal("surviving plugin state")
	}
}

func TestConcurrentWrite(t *testing.T) {
	b, s, c, now, _ := setup(t)
	ctx := t.Context()
	a, err := s.Request(ctx, c)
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
	paths := []string{
		"users/owner/conversations/ghost/transcript_parts/p",
		"canonical_memory_maintenance_registry/owner",
		"dev_api_keys/d", "mcp_api_keys/m", "mcp_oauth_grants/g", "mcp_oauth_access_tokens/t",
		"mcp_oauth_refresh_tokens/t", "mcp_oauth_authorization_codes/c",
		"play_subscription_purchases/p", "play_billing_accounts/a",
	}
	for _, p := range paths {
		put(t, b, p, api.Record{"uid": "owner", "user_id": "owner", "grant_id": "g"})
	}
	a, err := s.Request(ctx, c)
	check(t, err)
	now.T = a.Due
	f.fail = "lake_keys"
	if err = s.Wipe(ctx, c, a.Job); err == nil {
		t.Fatal("lost post-root error")
	}
	for _, p := range paths {
		if b.Exists(t, p) {
			t.Errorf("survivor: %s", p)
		}
	}
	f.fail = ""
	check(t, s.Wipe(ctx, c, a.Job))
}

func TestMalformedMarker(t *testing.T) {
	b, s, c, _, f := setup(t)
	b.Mark(t, "owner", api.Record{"wipe_status": "pending_deletion", "wipe_job_id": "job", "wipe_due_at": time.Unix(1, 0)})
	if !errors.Is(s.Wipe(t.Context(), c, "job"), api.ErrInactive) || len(f.calls) > 0 {
		t.Fatal("untrusted marker authorized deletion")
	}
}
