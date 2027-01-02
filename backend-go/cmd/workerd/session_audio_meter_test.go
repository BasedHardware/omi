package main

import (
	"context"
	"maps"
	"strconv"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// audioMeter reads the nonzero children of one audio counter, keyed by label values.
func audioMeter(t *testing.T, reg *prometheus.Registry, name string) map[string]float64 {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]float64{}
	for _, family := range families {
		if family.GetName() != name {
			continue
		}
		for _, metric := range family.GetMetric() {
			labels := map[string]string{}
			for _, label := range metric.GetLabel() {
				labels[label.GetName()] = label.GetValue()
			}
			if value := metric.GetCounter().GetValue(); value > 0 {
				out[strings.Trim(labels["provider"]+"/"+labels["event"]+labels["outcome"], "/")] = value
			}
		}
	}
	return out
}

// Every vendor send that may have been billed counts the chunk's ten seconds once.
func TestVendorAudioCountsEachBilledSendOnce(t *testing.T) {
	t.Parallel()
	heard := func() *countingVendor { return &countingVendor{words: heardWords()} }
	for name, tc := range map[string]struct {
		run  func(*handoverFixture)
		want map[string]float64
	}{
		"success": {func(f *handoverFixture) {
			f.admitVendor(session.Modulate)
			f.vendor(session.Modulate, heard())
		}, map[string]float64{"modulate/ok": 10}},
		"billed failure then retry": {func(f *handoverFixture) {
			f.admitVendor(session.Modulate)
			f.fail(session.Modulate, refusingVendor{})
			f.vendor(session.Soniox, heard())
		}, map[string]float64{"modulate/abandoned": 10, "soniox/ok": 10}},
		"two billed failures": {func(f *handoverFixture) {
			f.admitVendor(session.Soniox)
			f.fail(session.Soniox, refusingVendor{})
			f.fail(session.Modulate, &countingVendor{})
		}, map[string]float64{"soniox/abandoned": 10, "modulate/abandoned": 10}},
		"unbilled refusal then retry": {func(f *handoverFixture) {
			f.admitVendor(session.Modulate)
			f.fail(session.Modulate, &speech.Modulate{})
			f.vendor(session.Soniox, heard())
		}, map[string]float64{"soniox/ok": 10}},
		"lost workers": {func(f *handoverFixture) {
			f.admitVendor(session.Soniox)
			f.loseVendor(session.Soniox)
			f.expire()
			f.loseVendor(session.Modulate)
			f.expire()
			f.expire()
		}, map[string]float64{"soniox/abandoned": 10, "modulate/abandoned": 10}},
		"resumed Soniox job": {func(f *handoverFixture) {
			f.admitVendor(session.Soniox)
			f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_job":"/transcriptions/x"}'`)
			f.loseVendor(session.Soniox)
			f.expire()
			f.exec("UPDATE session_chunks SET ready_at=now()")
			f.fail(session.Soniox, errorVendor{speech.ErrJobPending})
			f.exec("UPDATE session_chunks SET ready_at=now()")
			f.vendor(session.Soniox, heard())
		}, map[string]float64{"soniox/ok": 10}},
		"GPU handover, no words from either": {func(f *handoverFixture) {
			f.admit()
			f.failGPU(new(6.0))
			f.vendor(session.Modulate, &countingVendor{})
			f.vendor(session.Soniox, &countingVendor{})
		}, map[string]float64{"modulate/empty_validated": 10, "soniox/empty_validated": 10}},
		"replayed receipt": {func(f *handoverFixture) {
			f.admitVendor(session.Modulate)
			f.loseVendor(session.Modulate)
			f.exec(`UPDATE session_chunks SET paid=true,speech_seconds=1,result='{"words":[]}'`)
			for i := range 2 {
				replayed, err := f.gpu.store.ReplayVendorReceipt(f.t.Context(), session.Modulate)
				if err != nil || replayed != (i == 0) {
					f.t.Fatalf("replay %d: %t %v", i, replayed, err)
				}
			}
		}, map[string]float64{"modulate/ok": 10}},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newHandoverFixture(t)
			reg := prometheus.NewRegistry()
			if err := f.gpu.store.RegisterAudioEvents(reg); err != nil {
				t.Fatal(err)
			}
			tc.run(f)
			if got := audioMeter(t, reg, "omi_batch_pipeline_vendor_attempt_audio_seconds_total"); !maps.Equal(got, tc.want) {
				t.Fatalf("audio seconds = %v, want %v", got, tc.want)
			}
		})
	}
}

// A second upload of the same audio admits nothing new; silence is captured audio too.
func TestAdmittedAudioCountsEachNewChunkOnce(t *testing.T) {
	t.Parallel()
	f := newHandoverFixture(t)
	reg := prometheus.NewRegistry()
	if err := f.gpu.store.RegisterAudioEvents(reg); err != nil {
		t.Fatal(err)
	}
	f.admit()
	f.admit()
	f.tenant(func(a queue.Admitting) error {
		_, _, err := f.gpu.store.Admit(t.Context(), a, session.Chunk{UID: "owner", Key: session.Key("owner", 500, [32]byte{1}),
			CaptureStart: 500, CaptureEnd: 504, State: session.Silent})
		return err
	})
	if got := audioMeter(t, reg, "omi_batch_pipeline_correctness_audio_seconds_total"); !maps.Equal(got, map[string]float64{"admitted": 14}) {
		t.Fatalf("audio seconds = %v, want 14 admitted", got)
	}
}

// The Python GPU worker never counts a Go lease, so workerd counts each GPU completion once,
// and only those: a vendor completion after a handover is not GPU audio.
func TestCompletedAudioCountsGPUChunksOnly(t *testing.T) {
	t.Parallel()
	const metric = "omi_batch_pipeline_completed_audio_seconds_total"
	for want, result := range map[string]session.Result{
		"success":               {Paid: true, SpeechSeconds: 1, Payload: []byte(`{"words":[]}`)},
		"silence":               {Paid: true},
		"no_recoverable_speech": {Paid: true, SpeechDetectedNoText: true},
		"":                      {Paid: true, Failed: true},
	} {
		t.Run("gpu/"+want, func(t *testing.T) {
			t.Parallel()
			f := newHandoverFixture(t)
			reg := prometheus.NewRegistry()
			if err := f.gpu.store.RegisterAudioEvents(reg); err != nil {
				t.Fatal(err)
			}
			f.admit()
			lease := f.claimGPU(nil).Lease
			for i := range 2 {
				f.tenant(func(a queue.Admitting) error {
					changed, err := f.gpu.store.Settle(t.Context(), a, handoverKey(), strconv.FormatInt(lease.Token, 10), result)
					if changed != (i == 0) {
						t.Fatalf("settle %d: %t", i, changed)
					}
					return err
				})
			}
			expected := map[string]float64{}
			if want != "" {
				expected[want] = 10
			}
			if got := audioMeter(t, reg, metric); !maps.Equal(got, expected) {
				t.Fatalf("audio seconds = %v, want %v", got, expected)
			}
		})
	}
	t.Run("handed to a vendor", func(t *testing.T) {
		t.Parallel()
		f := newHandoverFixture(t)
		reg := prometheus.NewRegistry()
		if err := f.gpu.store.RegisterAudioEvents(reg); err != nil {
			t.Fatal(err)
		}
		f.admit()
		f.failGPU(new(6.0))
		f.vendor(session.Modulate, &countingVendor{words: heardWords()})
		if got := audioMeter(t, reg, metric); len(got) != 0 {
			t.Fatalf("vendor audio counted as GPU: %v", got)
		}
	})
}

// errorVendor ends every send with err.
type errorVendor struct{ err error }

func (v errorVendor) SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error) {
	return speech.Transcript{}, v.err
}
