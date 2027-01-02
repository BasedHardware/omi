// Exercise a native recording across the GPU claim priority boundary and
// check capture order on the workerd publication path.
package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSplitNativeRecording(t *testing.T) {
	t.Parallel()
	// The sustained-load case shares its expected capture order with the Python
	// ordered-merge test. Go also verifies real settlement and publication.
	var parity struct {
		FreshArrivals int   `json:"fresh_arrivals"`
		CaptureOrder  []int `json:"capture_order"`
	}
	raw, err := os.ReadFile("testdata/split_recording_parity.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(raw, &parity); err != nil {
		t.Fatal(err)
	}

	order := []int{1, 2, 3, 4, 5, 6, 7}
	for _, tc := range []struct {
		name         string
		backfill     int
		lateParts    int
		arrivals     int
		captureOrder []int
	}{
		{"zero_backfill_idle", 0, 1, 0, order},
		{"one_backfill_idle", 1, 1, 0, order},
		{"one_backfill_steady_fresh", 1, 1, 16, order},
		{"pl1169_one_backfill_steady_fresh", 1, 1, parity.FreshArrivals, parity.CaptureOrder},
		{"two_late_one_slot", 1, 2, 16, order},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			f := openRecordFixture(t, nil)
			ctx := t.Context()
			want := make([]string, len(tc.captureOrder))
			for i := range want {
				want[i] = fmt.Sprintf("Part%d.", i+1)
			}
			f.admitSplitRecording(len(want), tc.lateParts)
			if tc.arrivals > 0 {
				// Same owner, different session. Its old chunk waits for an aged turn.
				f.admitOtherClip(recordCapture-3600, false)
			}
			loadStart := float64(time.Now().Unix() - 120)
			var settled []int
			for round := 1; round <= max(16, tc.arrivals); round++ {
				if round <= tc.arrivals {
					f.admitOtherClip(loadStart+float64(6*round), true)
				}
				parts, total := f.claimAndSettleSplit(tc.backfill, want)
				if total > 4 || (len(parts) > tc.backfill && parts[tc.backfill] <= tc.lateParts) {
					t.Fatalf("claim exceeded capacity: total=%d native=%v", total, parts)
				}
				settled = append(settled, parts...)
				t.Logf("round %02d: native=%v unrelated=%d", round, parts, total-len(parts))
				if total == 0 {
					if round <= tc.arrivals {
						t.Fatal("fresh arrival went unclaimed")
					}
					break
				}
			}
			// Steady fresh arrivals cannot starve it: an aged turn claims it once.
			if tc.arrivals > 0 && f.count(`SELECT count(*) FROM session_chunks WHERE kind='external_upload'
				AND metadata->>'fresh'='false' AND state<>'pending' AND attempts=1`) != 1 {
				t.Fatal("an unrelated late chunk starved behind fresh arrivals")
			}
			// Bind, then publish after the ordinary debounce, including partial results.
			target := sessionprivacy.PublicationTarget{UID: f.uid, ID: f.sid}
			for range 2 {
				if err := f.runtime.publishOne(ctx, target, time.Now().Add(time.Minute)); err != nil {
					t.Fatal(err)
				}
			}
			got := f.transcript()
			pending := f.count(`SELECT count(*) FROM session_chunks WHERE kind='native_record' AND state='pending'`)
			t.Logf("native settlement order=%v pending=%d published=%v", settled, pending, got)
			if tc.backfill == 0 {
				partial := append([]string{"provisional"}, want[1:]...)
				if pending != 1 || !slices.Equal(settled, tc.captureOrder[1:]) || !slices.Equal(got, partial) {
					t.Fatal("zero backfill should exclude only the late part")
				}
				return
			}
			if pending != 0 || !slices.Equal(settled, tc.captureOrder) || !slices.Equal(got, want) {
				t.Fatalf("expected all parts settled and published in capture order, settled=%v published=%v", settled, got)
			}
		})
	}
}

func (f *recordFixture) admitSplitRecording(n, lateParts int) {
	f.t.Helper()
	wire := recordAdmission(f.audio, sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish})
	for i := 1; i < n; i++ {
		c := wire.Chunks[0]
		c.Capture += float64(i * 6)
		c.Meta.Fresh = i >= lateParts
		wire.Chunks = append(wire.Chunks, c)
	}
	if code := f.post(f.uid, wire); code != http.StatusOK {
		f.t.Fatalf("native admission = %d", code)
	}
	ctx := f.t.Context()
	if err := f.pool.QueryRow(ctx, `SELECT session_id FROM sessions WHERE kind='native_record'`).Scan(&f.sid); err != nil {
		f.t.Fatal(err)
	}
	// One receipt 903s after the last late part ends and 897s after its successor.
	tag, err := f.pool.Exec(ctx, `UPDATE session_chunks SET received_at=to_timestamp($1) WHERE session_id=$2`, float64(recordCapture+903+6*lateParts), f.sid)
	if err != nil || tag.RowsAffected() != int64(n) {
		f.t.Fatalf("set receipt clock: %v %v", tag, err)
	}
}

func (f *recordFixture) admitOtherClip(capture float64, fresh bool) {
	f.t.Helper()
	wire := sessionAdmissionWire{Version: 1, Files: 1, Lane: "fresh", Chunks: []sessionAudioWire{{
		Bytes: f.audio, Capture: capture, Route: session.GPU, Meta: session.Metadata{EngineEpoch: 1, Fresh: fresh},
	}}}
	if code := f.post(f.uid, wire); code != http.StatusOK {
		f.t.Fatalf("load admission = %d", code)
	}
}

func (f *recordFixture) claimAndSettleSplit(backfill int, words []string) ([]int, int) {
	f.t.Helper()
	ctx := f.t.Context()
	leases, err := f.store.ClaimGPU(ctx, 4, backfill, 10, time.Minute, 3)
	if err != nil {
		f.t.Fatal(err)
	}
	var parts []int
	f.scope(func(a queue.Admitting) error {
		for _, held := range leases {
			c := held.Chunk
			word := "Other."
			if c.SessionID == f.sid {
				i := int(c.CaptureStart-recordCapture) / 6
				word = words[i]
				parts = append(parts, i+1)
			}
			granted, err := f.store.Authorize(ctx, a, c.Key, held.Reservation())
			if err != nil || !granted {
				f.t.Fatalf("authorize: %v %v", granted, err)
			}
			raw := fmt.Appendf(nil, `{"audio_seconds":6,"speech_seconds":3.5,"words":[{"word":%q,"timestamp":[1.25,4.75]}],"diarization":{"turns":[{"start":1,"end":5,"speaker":"SPEAKER_02"}]}}`, word)
			changed, err := f.store.Settle(ctx, a, c.Key, held.Reservation(), session.Result{Payload: raw, SpeechSeconds: 3.5, Paid: true})
			if err != nil || !changed {
				f.t.Fatalf("settle: %v %v", changed, err)
			}
		}
		return nil
	})
	return parts, len(leases)
}
