package sessionstore

import (
	"encoding/json"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func withGrant(t *testing.T, s *Store, l Lease, auth bool, fn func(queue.Admitting) error) {
	t.Helper()
	if e := s.queue.Tenant(t.Context(), l.Chunk.UID, func(sc *queue.Scope) error {
		a := sc.Admitting()
		if auth {
			ok, e := s.Authorize(t.Context(), a, l.Chunk.Key, l.Reservation())
			if !ok || e != nil {
				t.Fatal(ok, e)
			}
		}
		return fn(a)
	}); e != nil {
		t.Fatal(e)
	}
}

func TestBillingOnRepeat(t *testing.T) {
	for _, mode := range []string{"fatal", "pregrant-handback", "lost-vendor", "rollback", "replay", "ordinary", "previously-held", "intro-loss", "unspent", "intro-ordinary"} {
		t.Run(mode, func(t *testing.T) {
			ctx := t.Context()
			s, h := audioStore(t, time.Now().UTC())
			f := coverFixture{Store: s, t: t}
			s.WaiveServiceRecovery = true
			s.SecondTranscriber = true
			speech := session.Result{SpeechSeconds: 30, Paid: true, Payload: []byte(`{"speech_seconds":30}`)}
			s.Plans.Clock = clock.System{}
			uid := "existing"
			c := &session.AllowanceClaim{Period: thisMonth(), Seconds: 600}
			route := session.GPU
			switch mode {
			case "previously-held", "intro-loss", "unspent", "intro-ordinary":
				uid = "new"
				c = nil
			case "lost-vendor", "replay":
				route = session.Modulate
			}
			if mode == "previously-held" || mode == "intro-loss" {
				route = session.Modulate
			}
			k := session.Key(uid, 1000, [32]byte{2})
			admit := func(g int64, claim *session.AllowanceClaim) {
				if err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
					_, _, err := s.AdmitUpload(ctx, sc.Admitting(), k.UploadID(), []session.Chunk{{UID: uid, Key: k, CaptureStart: 1000, CaptureEnd: 1040, Metadata: []byte("{}"), State: session.Pending, Route: route, Object: session.ObjectRef{URI: "gs://test/clip", Generation: g}}}, session.UploadDetails{Files: 1, Lane: "fresh", Allowance: claim})
					return err
				}); err != nil {
					t.Fatal(err)
				}
			}
			if mode == "previously-held" {
				admit(1, &session.AllowanceClaim{Period: thisMonth(), Seconds: 0})
				f.exec("UPDATE session_chunks SET allowance_deadline=now()-interval '1 second' WHERE allowance_deadline IS NOT NULL")
				ls, e := s.Claim(ctx, route, 1, 7200, time.Minute)
				if e != nil || len(ls) != 0 {
					t.Fatal(e, len(ls))
				}
			}
			admit(2, c)
			if mode == "unspent" {
				for range DefaultMaxAttempts {
					recoveryClaim(t, s, route)
					f.exec("UPDATE session_chunks SET lease_until=now()-interval '1 minute' WHERE state='reserved'")
				}
				for range 2 {
					ls, e := s.Claim(ctx, route, 1, 7200, time.Minute)
					if e != nil || len(ls) != 0 {
						t.Fatal(e, len(ls))
					}
				}
				if f.one("SELECT count(*) FROM session_chunks WHERE state='failed' AND authorized_at IS NULL") != 1 {
					t.Fatal("lease did not reach final failure")
				}
			} else {
				if mode != "ordinary" && mode != "intro-ordinary" {
					l := recoveryClaim(t, s, route)
					switch mode {
					case "previously-held", "intro-loss":
						withGrant(t, s, l, false, func(a queue.Admitting) error {
							ok, e := s.CloseCopyGone(ctx, a, l)
							if !ok || e != nil {
								t.Fatal(ok, e)
							}
							return nil
						})
						admit(3, c)
					case "fatal", "pregrant-handback":
						withGrant(t, s, l, mode == "fatal", func(a queue.Admitting) error {
							var ok bool
							var e error
							if mode == "fatal" {
								ok, e = s.DeferAuthorizedGPU(ctx, a, k, l.Reservation(), 0)
							} else {
								ok, e = s.Release(ctx, a, k, l.Reservation(), 0)
							}
							if !ok || e != nil {
								t.Fatal(ok, e)
							}
							return nil
						})
					default:
						withGrant(t, s, l, true, func(a queue.Admitting) error {
							if mode == "replay" {
								return s.RecordVendorReceipt(ctx, a, k, l.Reservation(), speech)
							}
							return nil
						})
						f.exec("UPDATE session_chunks SET lease_until=now()-interval '1 minute' WHERE state='reserved'")
						if e := s.ExpireAuthorized(ctx, 6); e != nil {
							t.Fatal(e)
						}
						if mode == "lost-vendor" {
							route = session.Soniox
						}
						if mode == "rollback" {
							s.WaiveServiceRecovery = false
						}
						f.exec("UPDATE session_chunks SET ready_at=now() WHERE state='pending'")
					}
				}
				if mode == "replay" {
					// ExpireAuthorized has already replayed the saved reply.
					for range 2 {
						ok, e := s.ReplayVendorReceipt(ctx, "")
						if ok {
							t.Fatal("replayed more than once")
						}
						if e != nil {
							t.Fatal(e)
						}
					}
				} else {
					l := recoveryClaim(t, s, route)
					withGrant(t, s, l, true, func(a queue.Admitting) error {
						for i := range 2 {
							ok, e := s.Settle(ctx, a, k, l.Reservation(), speech)
							if e != nil || ok != (i == 0) {
								t.Fatal(ok, e)
							}
						}
						return nil
					})
				}
			}
			for range 2 {
				v := audioRequest(t, h, uid, "", 200)
				want := 0
				switch mode {
				case "ordinary", "rollback", "replay", "intro-ordinary", "previously-held":
					want = 30
				}
				if c != nil {
					want += 18000 - int(c.Seconds)
				}
				if int(v.SecondsUsed) != want {
					t.Errorf("got %v, want %v", v.SecondsUsed, want)
				}
			}
		})
	}
}

func TestRepeatBillingContract(t *testing.T) {
	raw, err := os.ReadFile("testdata/repeat_billing.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Name      string `json:"name"`
		Attempts  int    `json:"attempts"`
		Exhausted bool   `json:"exhausted"`
		Requested bool   `json:"requested"`
		Disabled  bool   `json:"disabled"`
		Bill      bool   `json:"bill"`
	}
	if err := json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	for _, tc := range cases {
		if waiveRepeat(!tc.Disabled, !tc.Requested, tc.Attempts > 1, tc.Exhausted) == tc.Bill {
			t.Errorf("%s: expected bill=%v", tc.Name, tc.Bill)
		}
	}
}

func TestRetryBillingPolicy(t *testing.T) {
	for _, tc := range []struct {
		name                   string
		exhausted, interrupted bool
		want                   float64
	}{
		{"policy wait", false, false, 30},
		{"server retry after policy wait", false, true, 0},
		{"server retry after exhaustion", true, true, 30},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.WaiveServiceRecovery = true
			f.Plans.Clock = clock.System{}
			admitWithMetadata(t, f.Store, "owner", 1000, 40, "{}", &session.AllowanceClaim{Period: thisMonth(), Seconds: 600})
			l := recoveryClaim(t, f.Store, session.GPU)
			withGrant(t, f.Store, l, false, func(a queue.Admitting) error {
				for _, want := range []bool{true, false} {
					changed, err := f.DeferPolicy(t.Context(), a, l.Chunk.Key, l.Reservation(), 0, tc.exhausted)
					if err != nil || changed != want {
						t.Fatalf("defer %t: %v", changed, err)
					}
				}
				return nil
			})
			if tc.interrupted {
				interruptWorker(t, f)
			}
			settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
			if got := speechOf(t, f.Store, "owner"); got != tc.want || f.one(monthlyReserved) != tc.want {
				t.Fatalf("charged %v, want %v", got, tc.want)
			}
		})
	}
}

func TestIntroFailureAndReopen(t *testing.T) {
	for _, enabled := range []bool{false, true} {
		s, _ := audioStore(t, time.Now().UTC())
		s.WaiveServiceRecovery = enabled
		s.SecondTranscriber = true
		f := coverFixture{Store: s, t: t}
		check := func(want float64) {
			t.Helper()
			if got := f.one("SELECT sum(seconds) FROM session_audio_reservations WHERE request_key LIKE 'intro:%'"); got != want {
				t.Fatalf("got %v introductory seconds, want %v", got, want)
			}
		}
		send := func() {
			admitWithMetadata(t, s, "new", 1000, 40, `{"intro_receipt":"intro:2026-12"}`, nil)
			if got := f.one("SELECT count(*) FROM session_chunks WHERE intro_receipt IS NOT NULL"); (got == 1) != enabled {
				t.Fatalf("admitted with switch %t, receipts %v", enabled, got)
			}
		}
		send()
		check(40)
		s.WaiveServiceRecovery = false // Existing grants keep their terms through failure and reopen.
		l := recoveryClaim(t, s, session.GPU)
		withGrant(t, s, l, true, func(a queue.Admitting) error {
			state, err := s.FailGPU(t.Context(), a, l.Chunk.Key, l.Reservation(), 1, true)
			if err != nil || state != session.Failed {
				t.Fatal(state, err)
			}
			return nil
		})
		if enabled {
			check(0)
		} else {
			check(40)
		}
		send()
		send()
		check(40)
		vendor := recoveryClaim(t, s, session.Modulate)
		withGrant(t, s, vendor, true, func(a queue.Admitting) error {
			_, err := s.Settle(t.Context(), a, vendor.Chunk.Key, vendor.Reservation(), session.Result{SpeechSeconds: 30, Paid: true, Payload: []byte(`{"speech_seconds":30}`)})
			return err
		})
		if enabled {
			check(0)
		} else {
			check(40)
		}
	}
}

// An expired hold is re-admitted through the same gate as a fresh upload.
// Bulk expiry must leave an unenrolled reservation alone.
func TestIntroOffAfterExpiredHold(t *testing.T) {
	s, h := audioStore(t, time.Now().UTC())
	s.SecondTranscriber = true
	s.Plans.Clock = clock.System{}
	f := coverFixture{Store: s, t: t}
	admitWithMetadata(t, s, "new", 1000, 40, "{}", &session.AllowanceClaim{Period: thisMonth(), Seconds: 0})
	f.exec("UPDATE session_chunks SET allowance_deadline=now()-interval '1 second' WHERE allowance_deadline IS NOT NULL")
	expire := func() {
		t.Helper()
		if ls, e := s.Claim(t.Context(), session.GPU, 1, 7200, time.Minute); e != nil || len(ls) != 0 {
			t.Fatal(e, len(ls))
		}
	}
	expire()
	admitWithMetadata(t, s, "new", 1000, 40, "{}", nil)
	if f.one("SELECT count(*) FROM session_chunks WHERE intro_receipt IS NOT NULL") != 0 {
		t.Fatal("receipt created on re-admission with switch off")
	}
	for range DefaultMaxAttempts {
		recoveryClaim(t, s, session.GPU)
		f.exec("UPDATE session_chunks SET lease_until=now()-interval '1 minute' WHERE state='reserved'")
	}
	expire()
	if f.one("SELECT count(*) FROM session_chunks WHERE state='failed'") != 1 || audioRequest(t, h, "new", "", 200).SecondsUsed != 40 {
		t.Fatal("switch off changed the failed reservation")
	}
}
