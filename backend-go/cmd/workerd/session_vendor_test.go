package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestVendorResultUsesAcousticSpeechSeconds(t *testing.T) {
	spans := []session.SpeechSpan{{Start: .25, End: .75}, {Start: 1, End: 2}}
	seconds, err := session.SpeechLength(spans, 3)
	if err != nil {
		t.Fatal(err)
	}
	result, err := vendorResult(speech.Transcript{Utterances: []speech.Utterance{
		{Text: "word", Start: .3, End: .4, Speaker: "SPEAKER_00"},
	}}, 3, seconds, spans, "modulate")
	if err != nil || !result.Paid || result.SpeechSeconds != 1.5 {
		t.Fatalf("vendor settlement: %+v %v", result, err)
	}
	var wire struct {
		Recovery int                  `json:"recovery_version"`
		Spans    []session.SpeechSpan `json:"speech_spans"`
	}
	if err := json.Unmarshal(result.Payload, &wire); err != nil || wire.Recovery != 1 || len(wire.Spans) != 2 {
		t.Fatalf("vendor material: %+v %v", wire, err)
	}
}

func TestVendorSettlementRacesExpiry(t *testing.T) {
	for _, tc := range []struct {
		name    string
		route   session.Route
		elapsed time.Duration
	}{
		{"slow modulate", session.Modulate, vendorTimeout},
		{"slow soniox", session.Soniox, vendorTimeout},
		{"expired", session.Modulate, vendorLease + time.Second},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx := t.Context()
			store, _, pool, q := openSessionHTTPTestStores(t)
			gpu := sessionGPU{store: store, queue: q, lease: time.Minute}
			err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
				a := sc.Admitting()
				c := admitPrivacyTestChunk(t, store, a, 100, tc.route)
				leases, claimErr := gpu.claimVendor(ctx, tc.route)
				if claimErr != nil || len(leases) != 1 {
					t.Fatalf("claim: %v %v", leases, claimErr)
				}
				token := leases[0].Reservation()
				for _, want := range []bool{true, false} {
					if grant, err := store.Authorize(ctx, a, c.Key, token); err != nil || grant != want {
						t.Fatalf("grant %t, want %t: %v", grant, want, err)
					}
				}
				if _, err := pool.Exec(ctx, "UPDATE session_chunks SET lease_until=lease_until-$1::bigint*interval '1 microsecond' WHERE chunk_key=$2", tc.elapsed.Microseconds(), c.Key); err != nil {
					return err
				}
				if tc.elapsed == vendorTimeout {
					if err := store.ExpireAuthorized(ctx); err != nil {
						return err
					}
				}
				swept := make(chan error, 1)
				go func() { swept <- store.ExpireAuthorized(ctx) }()
				result := session.Result{Paid: true, SpeechSeconds: 1, Payload: []byte(`{"speech_seconds":1}`)}
				won, settleErr := store.Settle(ctx, a, c.Key, token, result)
				if sweepErr := <-swept; settleErr != nil || sweepErr != nil {
					t.Fatalf("settle %v, sweep %v", settleErr, sweepErr)
				}
				if !won && tc.elapsed == vendorTimeout {
					t.Fatal("sweeper expired an active vendor")
				}
				if err := store.ExpireAuthorized(ctx); err != nil {
					return err
				}
				if changed, err := store.Settle(ctx, a, c.Key, token, result); err != nil || changed {
					t.Fatalf("replay %t: %v", changed, err)
				}
				row, err := store.Lookup(ctx, a, c.Key)
				if err != nil || !row.Paid || (won && (row.State != session.Complete || len(row.Result) == 0)) || (!won && row.State != session.Failed) {
					t.Fatalf("settled row %+v: %v", row, err)
				}
				var calls int
				var seconds float64
				err = pool.QueryRow(ctx, "SELECT paid_calls,speech_seconds FROM owner_usage WHERE uid='owner'").Scan(&calls, &seconds)
				if err != nil || calls != 1 || seconds != row.SpeechSeconds || won != (seconds == 1) {
					t.Fatalf("usage %d %v: %v", calls, seconds, err)
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
		})
	}
}

func TestVendorReceiptSurvivesRelease(t *testing.T) {
	for _, recovery := range []string{"expiry", "replay"} {
		t.Run(recovery, func(t *testing.T) {
			ctx := t.Context()
			store, privacy, pool, q := openSessionHTTPTestStores(t)
			gpu := sessionGPU{store: store, queue: q}
			vendor := &refusedVendor{}
			err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
				a := sc.Admitting()
				c := admitPrivacyTestChunk(t, store, a, 100, session.Soniox)
				leases, claimErr := gpu.claimVendor(ctx, session.Soniox)
				if claimErr != nil || len(leases) != 1 {
					t.Fatalf("claim: %v %v", leases, claimErr)
				}
				if granted, err := store.Authorize(ctx, a, c.Key, leases[0].Reservation()); err != nil || !granted {
					t.Fatalf("authorize: %t %v", granted, err)
				}
				if recovery == "replay" {
					// Sequence increments survive rollback. Reject two writes before
					// allowing the receipt to commit in this disposable database.
					if _, err := pool.Exec(ctx, `CREATE SEQUENCE receipt_attempt;
						CREATE FUNCTION reject_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
						BEGIN
							IF nextval('receipt_attempt') <= 2 THEN RAISE EXCEPTION 'write interrupted'; END IF;
							RETURN NEW;
						END $$;
						CREATE TRIGGER reject_receipt BEFORE UPDATE OF result ON session_chunks
						FOR EACH ROW EXECUTE FUNCTION reject_receipt()`); err != nil {
						return err
					}
				}
				// Lose the worker immediately after it removes the vendor copy.
				pass, stop := context.WithTimeout(ctx, 15*time.Second)
				defer stop()
				transcript := speech.Transcript{
					Utterances: []speech.Utterance{{Text: "saved", Start: .1, End: .5}},
					Release: func() {
						row, err := store.Lookup(ctx, a, c.Key)
						if err != nil || row.State != session.Reserved || !row.Paid || !bytes.Contains(row.Result, []byte("saved")) {
							t.Fatalf("missing durable receipt at release: %+v %v", row, err)
						}
						stop()
					},
				}
				finishErr := gpu.finishVendor(pass, a, leases[0], transcript, .75, []session.SpeechSpan{{End: .75}})
				if !errors.Is(finishErr, context.Canceled) {
					t.Fatalf("interrupted settlement: %v", finishErr)
				}
				if recovery == "expiry" {
					if _, err := pool.Exec(ctx, "UPDATE session_chunks SET lease_until=statement_timestamp() WHERE chunk_key=$1", c.Key); err != nil {
						return err
					}
					if err := store.ExpireAuthorized(ctx); err != nil {
						return err
					}
				} else if err := gpu.vendorPass(ctx, session.Soniox, vendor); err != nil {
					return err
				}
				row, err := store.Lookup(ctx, a, c.Key)
				if err != nil || row.State != session.Complete || !row.Paid || row.SpeechSeconds != .75 || !bytes.Contains(row.Result, []byte("saved")) {
					t.Fatalf("recovered chunk: %+v %v", row, err)
				}
				if replayErr := gpu.vendorPass(ctx, session.Soniox, vendor); replayErr != nil || vendor.calls != 0 {
					t.Fatalf("replay sent %d vendor calls: %v", vendor.calls, replayErr)
				}
				var removed int
				worked, purgeErr := privacy.Purge(ctx, func(_ context.Context, uid, key string) error {
					if uid != c.UID || key != string(c.Key) {
						t.Fatalf("wrong staging scope: %q %q", uid, key)
					}
					removed++
					return nil
				}, nil)
				if purgeErr != nil || !worked || removed != 1 {
					t.Fatalf("staging purge: worked=%t removed=%d err=%v", worked, removed, purgeErr)
				}
				var calls, revision int
				var seconds float64
				err = pool.QueryRow(ctx, `SELECT paid_calls,speech_seconds,revision FROM owner_usage JOIN sessions USING(uid)
					WHERE uid='owner'`).Scan(&calls, &seconds, &revision)
				if err != nil || calls != 1 || seconds != .75 || revision != 1 {
					t.Fatalf("usage %d %v, revision %d: %v", calls, seconds, revision, err)
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
		})
	}
}

func TestVendorReceiptRefusalReleasesSoniox(t *testing.T) {
	ctx := t.Context()
	store, privacy, _, q := openSessionHTTPTestStores(t)
	gpu := sessionGPU{store: store, queue: q}
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		c := admitPrivacyTestChunk(t, store, a, 100, session.Soniox)
		leases, claimErr := gpu.claimVendor(ctx, session.Soniox)
		if claimErr != nil || len(leases) != 1 {
			t.Fatalf("claim: %v %v", leases, claimErr)
		}
		if granted, err := store.Authorize(ctx, a, c.Key, leases[0].Reservation()); err != nil || !granted {
			t.Fatalf("authorize: %t %v", granted, err)
		}
		if err := privacy.Apply(ctx, sessionprivacy.Notice{UID: c.UID, Revision: time.Unix(1234, 0), Refused: true}); err != nil {
			return err
		}
		var releases int
		transcript := speech.Transcript{
			Utterances: []speech.Utterance{{Text: "refused", Start: .1, End: .5}},
			Release:    func() { releases++ },
		}
		finishErr := gpu.finishVendor(ctx, a, leases[0], transcript, .75, []session.SpeechSpan{{End: .75}})
		if !errors.Is(finishErr, session.ErrLease) || releases != 1 {
			t.Fatalf("revoked receipt: released %d times, %v", releases, finishErr)
		}
		row, err := store.Lookup(ctx, a, c.Key)
		if err != nil || row.State != session.Failed || !row.Paid || row.Result != nil {
			t.Fatalf("refused chunk: %+v %v", row, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

// TestSonioxStagingOutlivesTheVendorPass keeps the sweep from deleting a copy
// a live pass may still release or read.
func TestSonioxStagingOutlivesTheVendorPass(t *testing.T) {
	if sessionstore.SonioxStagingGrace <= vendorLease {
		t.Fatalf("staging grace %v must exceed the vendor lease %v", sessionstore.SonioxStagingGrace, vendorLease)
	}
}
