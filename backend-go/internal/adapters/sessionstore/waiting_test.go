package sessionstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type testAudioPolicy struct {
	blocked session.IdempotencyKey
	fail    error
	during  func()
}

func (p *testAudioPolicy) Processable(_ context.Context, _ queue.Admitting, cs []session.Chunk) ([]bool, error) {
	out := make([]bool, len(cs))
	for i, c := range cs {
		out[i] = c.Key != p.blocked
	}
	if p.during != nil {
		p.during()
	}
	return out, p.fail
}

func TestWaitingReleaseChecksEachPath(t *testing.T) {
	for _, path := range []string{"signed", "paid", "choice", "settlement", "repeat"} {
		t.Run(path, func(t *testing.T) {
			f := newCoverFixture(t)
			policy := &testAudioPolicy{blocked: clipKey(1000)}
			f.Policy = policy
			admitRecording(t, f.Store, "owner", 1000, 6)
			admitRecording(t, f.Store, "owner", 2000, 6)
			now := f.Plans.Clock.Now()
			storeDecision(t, f.Store, "owner", 6, now)
			if path == "signed" {
				if got := f.release("same", session.AllowanceClaim{Seconds: 6}, false); got.Chunks != 1 || got.Seconds != 6 {
					t.Fatal(got)
				}
			} else if err := f.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
				a := sc.Admitting()
				switch path {
				case "choice":
					_, err := f.ProcessHeld(t.Context(), a, "choice", AudioPlan{Now: now})
					return err
				case "paid":
					_, _, err := f.processHeld(t.Context(), a, "paid", AudioPlan{Now: now, PaidUntil: now.Add(time.Hour).Unix()}, releaseMode{Rate: PaidReleaseRate})
					return err
				case "settlement":
					return f.releaseFitting(t.Context(), a, "2026-12")
				default:
					return f.releaseCompared(t.Context(), a, "2026-12", map[session.IdempotencyKey]float64{clipKey(1000): 0, clipKey(2000): 0})
				}
			}); err != nil {
				t.Fatal(err)
			}
			if n := f.one("SELECT count(*) FROM session_chunks WHERE allowance_deadline IS NOT NULL AND capture_start_s=1000 AND object_uri IS NOT NULL"); n != 1 {
				t.Fatal("closed copy released")
			}
			if n := f.one("SELECT count(*) FROM session_chunks WHERE allowance_deadline IS NULL AND capture_start_s=2000"); n != 1 {
				t.Fatal("open copy skipped")
			}
			if got := f.one(monthlyReserved); path == "paid" && got != 0 || path != "paid" && got != 6 {
				t.Fatalf("reserved %v", got)
			}
		})
	}
}

func TestWaitingProofChangedBeforeCommit(t *testing.T) {
	for _, change := range []string{
		"UPDATE session_chunks SET object_generation=2",
		"INSERT INTO session_privacy_purges(uid,conversation_id,capture_start_s,capture_end_s,fenced_at,finished_at) VALUES ('owner','other',1000,1006,now(),now())",
	} {
		f := newCoverFixture(t)
		admitRecording(t, f.Store, "owner", 1000, 6)
		f.Policy = &testAudioPolicy{during: func() { f.exec(change) }}
		got, err := f.ReleasePaid(t.Context(), "owner", "same", &session.AllowanceClaim{Seconds: 6, Period: "2026-12"}, false)
		if err == nil && got.Chunks != 0 || f.one(monthlyReserved) != 0 || f.one("SELECT count(*) FROM session_chunks WHERE allowance_deadline IS NULL") != 0 {
			t.Fatalf("stale decision %+v %v", got, err)
		}
	}
}

func TestWaitingCheckRetriesWithoutSpending(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 6)
	p := &testAudioPolicy{fail: errors.New("offline")}
	claim := session.AllowanceClaim{Seconds: 6, Period: "2026-12"}
	for _, policy := range []AudioPolicy{nil, p} {
		f.Policy = policy
		if _, err := f.ReleasePaid(t.Context(), "owner", "same", &claim, false); err == nil || f.one("SELECT count(*) FROM session_audio_reservations") != 0 {
			t.Fatal("failure consumed request or minutes")
		}
	}
	p.fail = nil
	if got := f.release("same", claim, false); got.Chunks != 1 || f.one(monthlyReserved) != 6 {
		t.Fatal(got)
	}
}

func TestWaitingDispatchRefreshesPolicy(t *testing.T) {
	for _, stage := range []string{"grant", "outage", "gpu", "soniox", "replaced", "purge"} {
		t.Run(stage, func(t *testing.T) {
			f := newCoverFixture(t)
			p := &testAudioPolicy{}
			f.Policy = p
			admitRecording(t, f.Store, "owner", 1000, 6)
			route := session.GPU
			if stage == "soniox" {
				f.ReadDeletion = func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error) { return false, nil }
				route = session.Soniox
				f.exec("UPDATE session_chunks SET route='soniox'")
			}
			if got := f.release("start", session.AllowanceClaim{Seconds: 6}, false); got.Chunks != 1 || f.one(monthlyReserved) != 6 {
				t.Fatal(got)
			}
			leases, err := f.Claim(t.Context(), route, 1, 60, time.Minute)
			if err != nil || len(leases) != 1 {
				t.Fatal(leases, err)
			}
			key, token := leases[0].Chunk.Key, leases[0].Reservation()
			err = f.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
				a := sc.Admitting()
				if stage == "gpu" || stage == "soniox" {
					if ok, e := f.Authorize(t.Context(), a, key, token); !ok || e != nil {
						t.Fatal(ok, e)
					}
				}
				switch stage {
				case "outage":
					p.fail = errors.New("offline")
				case "replaced":
					p.during = func() { f.exec("UPDATE session_chunks SET object_generation=2") }
				case "purge":
					p.during = func() {
						f.exec("INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions")
					}
				default:
					p.blocked = key
				}
				if stage == "soniox" {
					if e := f.CheckSonioxPost(t.Context(), a, string(key), token); !errors.Is(e, session.ErrPrivacyPending) {
						t.Fatal(e)
					}
					return nil
				}
				check := f.Authorize
				if stage == "gpu" {
					check = f.RecheckGPU
				}
				if ok, e := check(t.Context(), a, key, token); ok || e != nil {
					t.Fatal(ok, e)
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
			if n := f.one("SELECT count(*) FROM session_chunks WHERE result IS NULL AND object_uri IS NOT NULL AND authorized_at IS NULL AND NOT paid"); n != 1 {
				t.Fatal("unexpected dispatch or lost audio")
			}
			if f.one(monthlyReserved) != 0 {
				t.Fatal("minutes were not refunded")
			}
			if stage != "replaced" && stage != "purge" {
				p.blocked, p.fail = "", nil
				if got := f.release("retry", session.AllowanceClaim{Seconds: 6}, false); got.Chunks != 1 || f.one(monthlyReserved) != 6 {
					t.Fatal(got)
				}
			}
		})
	}
}

func TestWaitingRetriesHaveAnEnd(t *testing.T) {
	for _, funding := range []string{"metered", "byok"} {
		t.Run(funding, func(t *testing.T) {
			f := newCoverFixture(t)
			p := &testAudioPolicy{}
			f.Policy = p
			admitRecording(t, f.Store, "owner", 1000, 6)
			claim := session.AllowanceClaim{Seconds: 6}
			for _, request := range []string{"first", "second", "third"} {
				if funding == "byok" {
					f.exec(`UPDATE session_chunks SET metadata=COALESCE(metadata,'{}'::jsonb)||'{"funding":"byok"}',ready_at=now(),allowance_deadline=NULL`)
				} else if got := f.release(request, claim, false); got.Chunks != 1 {
					t.Fatal(got)
				}
				leases, err := f.Claim(t.Context(), session.GPU, 1, 60, time.Minute)
				if err != nil || len(leases) != 1 {
					t.Fatal(leases, err)
				}
				p.fail = errors.New("storage timeout")
				if err = f.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
					ok, e := f.Authorize(t.Context(), sc.Admitting(), leases[0].Chunk.Key, leases[0].Reservation())
					if ok {
						t.Fatal("unexpected grant")
					}
					return e
				}); err != nil {
					t.Fatal(err)
				}
				p.fail = nil
				if funding == "byok" && request != "third" && f.one("SELECT count(*) FROM session_chunks WHERE ready_at>now() AND ready_at<'infinity' AND allowance_deadline IS NULL") != 1 {
					t.Fatal("missing retry")
				}
			}
			if got := f.release("last", claim, false); got.Chunks != 0 || f.one(monthlyReserved) != 0 || f.one("SELECT count(*) FROM session_chunks WHERE ready_at='infinity' AND allowance_deadline IS NOT NULL AND object_uri IS NOT NULL AND NOT paid") != 1 {
				t.Fatal(got)
			}
		})
	}
}

func TestWaitingSettlementSkipsElapsedDeadlines(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	admitRecording(t, f.Store, "owner", 2000, 30)
	f.exec("UPDATE session_chunks SET allowance_deadline=now()-interval '1 minute' WHERE capture_start_s=1000")
	storeDecision(t, f.Store, "owner", 30, f.Plans.Clock.Now())
	err := f.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
		return f.releaseCompared(t.Context(), sc.Admitting(), "2026-12", map[session.IdempotencyKey]float64{clipKey(1000): 0, clipKey(2000): 0})
	})
	if err != nil || f.one(monthlyReserved) != 30 || f.one("SELECT count(*) FROM session_chunks WHERE capture_start_s=2000 AND allowance_deadline IS NULL") != 1 {
		t.Fatal("eligible recording still waiting", err)
	}
}
