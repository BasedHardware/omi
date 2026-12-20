package main

import (
	"context"
	"errors"
	"net/http"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestRetainedGPUDispatchEvidence(t *testing.T) {
	for _, mode := range []string{"first_refused", "possible_dispatch", "legacy", "old_permission", "lost_grant_response"} {
		t.Run(mode, func(t *testing.T) {
			f := openRecordFixture(t, nil)
			ctx := t.Context()
			if f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}) != http.StatusOK {
				t.Fatal("admit")
			}
			leases, err := f.store.Claim(ctx, session.GPU, 1, 400, time.Minute)
			if err != nil || len(leases) != 1 {
				t.Fatalf("claim %v", err)
			}
			h := leases[0]
			f.scope(func(a queue.Admitting) error {
				key, token := h.Chunk.Key, h.Reservation()
				if ok, e := f.store.Authorize(ctx, a, key, token); e != nil || !ok {
					t.Fatalf("grant %v", e)
				}
				switch mode {
				case "legacy":
					if _, e := f.pool.Exec(ctx, "UPDATE session_chunks SET gpu_first_check_token=NULL"); e != nil {
						return e
					}
				case "old_permission":
					// Replay the old read-only permission. It leaves 018 evidence intact.
					var ok bool
					if e := f.pool.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_chunks c JOIN sessions s USING(uid,session_id)
						WHERE c.uid=$1 AND c.chunk_key=$2 AND c.reservation=$3 AND c.route='gpu' AND c.authorized_at IS NOT NULL
						AND c.state='reserved' AND c.lease_until>statement_timestamp() AND s.deleted_at IS NULL
						AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid AND p.refused)
						AND EXISTS (SELECT FROM queue_tenants t WHERE t.uid=c.uid AND t.entitlement_check_at IS NULL))`, f.uid, key, token).Scan(&ok); e != nil || !ok {
						t.Fatalf("old permission %v %v", ok, e)
					}
				case "possible_dispatch":
					if ok, e := f.store.RecheckGPU(ctx, a, key, token, true); e != nil || !ok {
						t.Fatalf("dispatch %v", e)
					}
				case "lost_grant_response":
					return nil
				}
				f.setGPURetention(true, nil)
				if ok, e := f.store.RecheckGPU(ctx, a, key, token, mode != "old_permission"); e != nil || ok {
					t.Fatalf("refusal %v", e)
				}
				if mode == "old_permission" {
					if ok, e := f.store.RecheckGPU(ctx, a, key, token, true); e != nil || ok {
						t.Fatalf("replayed first evidence %v", e)
					}
				}
				f.setGPURetention(false, nil)
				if ok, e := f.store.Authorize(ctx, a, key, token); e != nil || ok {
					t.Fatalf("repeat grant %v", e)
				}
				return nil
			})
			if _, err = f.pool.Exec(ctx, "UPDATE session_chunks SET lease_until=clock_timestamp()-interval '1 second' WHERE state='reserved'"); err != nil {
				t.Fatal(err)
			}
			for range 2 {
				if err = f.store.ExpireAuthorized(ctx); err != nil {
					t.Fatal(err)
				}
				want := 1
				if mode == "first_refused" {
					want = 0
				}
				if got := f.count("SELECT COALESCE(sum(paid_calls),0) FROM owner_usage"); got != want {
					t.Fatalf("paid calls %d want %d", got, want)
				}
			}
		})
	}
}

func TestNativeGPUDeferAccounting(t *testing.T) {
	for _, mode := range []string{"recovery", "ambiguous", "first_refusal", "first_funding_hold", "later_funding_hold", "ambiguous_funding", "byok"} {
		t.Run(mode, func(t *testing.T) {
			f := openRecordFixture(t, nil)
			ctx := t.Context()
			if f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}) != http.StatusOK {
				t.Fatal("admit")
			}
			leases, err := f.store.Claim(ctx, session.GPU, 1, 400, time.Minute)
			if err != nil || len(leases) != 1 {
				t.Fatalf("claim %v", err)
			}
			h := leases[0]
			first := mode == "first_refusal" || mode == "first_funding_hold"
			f.scope(func(a queue.Admitting) error {
				key, token := h.Chunk.Key, h.Reservation()
				if mode == "byok" {
					if _, err := f.pool.Exec(ctx, `UPDATE session_chunks SET metadata=metadata || '{"funding":"byok"}'::jsonb`); err != nil {
						return err
					}
				}
				if ok, e := f.store.Authorize(ctx, a, key, token); e != nil || !ok {
					t.Fatalf("grant %v", e)
				}
				if !first && mode != "ambiguous" && mode != "ambiguous_funding" {
					if ok, e := f.store.RecheckGPU(ctx, a, key, token, true); e != nil || !ok {
						t.Fatalf("permission %v", e)
					}
				}
				if mode == "first_funding_hold" || mode == "later_funding_hold" || mode == "ambiguous_funding" {
					if _, e := f.pool.Exec(ctx, "UPDATE queue_tenants SET entitlement_check_at=now() WHERE uid=$1", f.uid); e != nil {
						return e
					}
				} else {
					f.setGPURetention(true, nil)
				}
				if ok, e := f.store.RecheckGPU(ctx, a, key, token, first); e != nil || ok {
					t.Fatalf("refusal %v", e)
				}
				if mode == "ambiguous_funding" {
					if ok, e := f.store.RecheckGPU(ctx, a, key, token, true); e != nil || ok {
						t.Fatalf("replayed evidence %v", e)
					}
				}
				return nil
			})
			lease := batch.ExternalLease{Key: batch.UnitKey{OwnerID: f.uid, SegmentID: string(h.Chunk.Key)}, Token: h.Token}
			report := batch.Settlement{Lease: lease, Action: rules.ComputeDefer, RetryAfter: time.Minute}
			if receipt, e := f.runtime.gpu.Settle(ctx, report); e != nil || !receipt.Changed || receipt.Disposition != rules.ComputeWait {
				t.Fatalf("defer %+v %v", receipt, e)
			}
			if _, e := f.runtime.gpu.Settle(ctx, report); !errors.Is(e, session.ErrLease) {
				t.Fatalf("duplicate defer %v", e)
			}
			want := 1
			if first || mode == "byok" {
				want = 0
			}
			attempts := 1
			if mode == "first_funding_hold" {
				attempts = 0
			}
			if f.count("SELECT count(*) FROM session_chunks WHERE state='pending' AND reservation IS NULL AND authorized_at IS NULL AND ready_at>now()") != 1 || f.count("SELECT attempts FROM session_chunks") != attempts {
				t.Fatal("wrong retry state")
			}
			for pass := 0; pass <= 2; pass++ {
				if pass > 0 {
					if err := f.store.ExpireAuthorized(ctx); err != nil {
						t.Fatal(err)
					}
				}
				calls := f.count("SELECT COALESCE(sum(paid_calls),0) FROM owner_usage")
				if calls != want || f.count("SELECT count(*) FROM owner_usage WHERE speech_seconds<>0") != 0 {
					t.Fatalf("pass %d paid %d want %d or unexpected speech", pass, calls, want)
				}
				t.Logf("mode=%s expiry=%d paid=%d attempts=%d speech=0", mode, pass, calls, attempts)
			}
		})
	}
}

func TestNativeGPUFundingDuringRead(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	if f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}) != http.StatusOK {
		t.Fatal("admit")
	}
	leases, err := f.store.Claim(ctx, session.GPU, 1, 400, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim %v", err)
	}
	h := leases[0]
	var armed atomic.Bool
	db := docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Write:   func(string, string, string) {},
		Read: func(collection, _, _ string, _ int) {
			if collection == "users/conversations" && armed.CompareAndSwap(true, false) {
				if e := f.queue.HoldCondition(ctx, f.uid, queue.Entitlement, 999999); e != nil {
					t.Error(e)
				}
			}
		},
	})
	if _, err = db.Raw.Doc("users/"+f.uid+"/conversations/recording").Set(ctx, f.recording()); err != nil {
		t.Fatal(err)
	}
	f.store.NativeDocs = db.Store
	f.scope(func(a queue.Admitting) error {
		if ok, e := f.store.Authorize(ctx, a, h.Chunk.Key, h.Reservation()); e != nil || !ok {
			t.Fatalf("grant %v", e)
		}
		armed.Store(true)
		if ok, e := f.store.RecheckGPU(ctx, a, h.Chunk.Key, h.Reservation(), true); e != nil || ok || armed.Load() {
			t.Fatalf("held recheck %t %v", ok, e)
		}
		return nil
	})
	lease := batch.ExternalLease{Key: batch.UnitKey{OwnerID: f.uid, SegmentID: string(h.Chunk.Key)}, Token: h.Token}
	if receipt, e := f.runtime.gpu.Settle(ctx, batch.Settlement{Lease: lease, Action: rules.ComputeDefer, RetryAfter: time.Minute}); e != nil || !receipt.Changed {
		t.Fatalf("defer %v", e)
	}
	if f.count("SELECT attempts FROM session_chunks") != 0 || f.count("SELECT coalesce(sum(paid_calls),0) FROM owner_usage") != 0 {
		t.Fatal("unstarted dispatch charged")
	}
}

func TestLegacyNativeGPUDefer(t *testing.T) {
	for _, funding := range []string{"platform", "byok"} {
		t.Run(funding, func(t *testing.T) {
			f := openRecordFixture(t, nil)
			ctx := t.Context()
			if f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}) != http.StatusOK {
				t.Fatal("admit")
			}
			leases, err := f.store.Claim(ctx, session.GPU, 1, 400, time.Minute)
			if err != nil || len(leases) != 1 {
				t.Fatalf("claim %v", err)
			}
			h := leases[0]
			if _, err = f.pool.Exec(ctx, "UPDATE session_chunks SET metadata=metadata || jsonb_build_object('funding',$1::text)", funding); err != nil {
				t.Fatal(err)
			}
			f.scope(func(a queue.Admitting) error {
				if ok, e := f.store.Authorize(ctx, a, h.Chunk.Key, h.Reservation()); e != nil || !ok {
					t.Fatalf("grant %v", e)
				}
				if ok, e := f.store.RecheckGPU(ctx, a, h.Chunk.Key, h.Reservation(), true); e != nil || !ok {
					t.Fatalf("permission %v", e)
				}
				return nil
			})
			// The legacy worker cannot supply a new receipt or a schema hint.
			const legacy = `UPDATE session_chunks SET state='pending',reservation=NULL,reserved_at=NULL,
				lease_until=NULL,authorized_at=NULL,attempts=attempts-1
				WHERE reservation=$1 AND state='reserved' AND authorized_at IS NOT NULL`
			want := 1
			if funding == "byok" {
				want = 0
			}
			for pass := range 2 {
				result, e := f.pool.Exec(ctx, legacy, h.Reservation())
				if e != nil || result.RowsAffected() != int64(1-pass) {
					t.Fatalf("legacy defer %v", e)
				}
				if e = f.store.ExpireAuthorized(ctx); e != nil {
					t.Fatal(e)
				}
				if f.count("SELECT attempts FROM session_chunks") != 1 || f.count("SELECT coalesce(sum(paid_calls),0) FROM owner_usage") != want {
					t.Fatal("wrong legacy accounting")
				}
			}
		})
	}
}

func TestLegacyNativeGPUGrant(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	if f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}) != http.StatusOK {
		t.Fatal("admit")
	}
	leases, err := f.store.Claim(ctx, session.GPU, 1, 400, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim %v", err)
	}
	h := leases[0]
	const legacy = "UPDATE session_chunks SET authorized_at=statement_timestamp() WHERE reservation=$1 AND authorized_at IS NULL"
	result, err := f.pool.Exec(ctx, legacy, h.Reservation())
	if err != nil || result.RowsAffected() != 1 || f.count("SELECT count(*) FROM session_chunks WHERE gpu_first_check_token=reservation") != 1 {
		t.Fatalf("legacy grant %v %v", result, err)
	}
	f.setGPURetention(true, nil)
	f.scope(func(a queue.Admitting) error {
		if ok, e := f.store.RecheckGPU(ctx, a, h.Chunk.Key, h.Reservation(), true); e != nil || ok {
			t.Fatalf("retained recheck %v %v", ok, e)
		}
		return nil
	})
	f.setGPURetention(false, nil)
	if result, err = f.pool.Exec(ctx, legacy, h.Reservation()); err != nil || result.RowsAffected() != 0 {
		t.Fatalf("legacy regrant %v %v", result, err)
	}
}
func (f *recordFixture) setGPURetention(present bool, marker any) {
	f.t.Helper()
	row := f.recording()
	const field = "retained_without_transcription_at"
	if present {
		row[field] = marker
	} else {
		delete(row, field)
	}
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Set(f.t.Context(), row); err != nil {
		f.t.Fatal(err)
	}
}
