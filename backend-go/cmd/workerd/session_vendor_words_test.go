package main

import (
	"encoding/json"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestVendorSettlementKeepsPointWordsWithoutAddingVoiceTime(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	store, _, _, q := openSessionHTTPTestStores(t)
	store.KeepStagedAudio = true
	gpu := sessionGPU{store: store, queue: q}
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		c := admitPrivacyTestChunk(t, store, a, 100, session.Soniox)
		leases, claimErr := gpu.claimVendor(ctx, c.Route)
		if claimErr != nil || len(leases) != 1 {
			t.Fatalf("claim: %v %v", leases, claimErr)
		}
		if ok, err := store.Authorize(ctx, a, c.Key, leases[0].Reservation()); err != nil || !ok {
			t.Fatalf("authorize: %t %v", ok, err)
		}
		transcript := speech.Transcript{Utterances: []speech.Utterance{
			{Text: "do", Start: .1, End: .4, Speaker: "SPEAKER_00"},
			{Text: "not", Start: .5, End: .5, Speaker: "SPEAKER_00"},
			{Text: "go", Start: .6, End: .8, Speaker: "SPEAKER_00"},
		}}
		if err := gpu.finishVendor(ctx, a, leases[0], transcript, .8, []session.SpeechSpan{{End: .8}}); err != nil {
			return err
		}
		row, err := store.Lookup(ctx, a, c.Key)
		if err != nil {
			return err
		}
		var got struct {
			Words       []vendorWord `json:"words"`
			Diarization struct {
				Turns []vendorSpan `json:"turns"`
			} `json:"diarization"`
		}
		if err = json.Unmarshal(row.Result, &got); err != nil {
			return err
		}
		if len(got.Words) != 3 || got.Words[1].Text != "not" || got.Words[1].Timestamp != [2]float64{.5, .5} || len(got.Diarization.Turns) != 2 {
			t.Fatalf("settled transcript: %+v", got)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
