package main

import (
	"errors"
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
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
					// Replay the old read-only permission. It leaves 015 evidence intact.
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
				f.setRetention(true, nil)
				if ok, e := f.store.RecheckGPU(ctx, a, key, token, mode != "old_permission"); e != nil || ok {
					t.Fatalf("refusal %v", e)
				}
				if mode == "old_permission" {
					if ok, e := f.store.RecheckGPU(ctx, a, key, token, true); e != nil || ok {
						t.Fatalf("replayed first evidence %v", e)
					}
				}
				f.setRetention(false, nil)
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
					f.setRetention(true, nil)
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
