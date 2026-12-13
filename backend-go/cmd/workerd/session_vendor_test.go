package main

import (
	"encoding/json"
	"testing"
	"time"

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
