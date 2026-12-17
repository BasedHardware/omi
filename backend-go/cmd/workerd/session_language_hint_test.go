package main

import (
	"context"
	"errors"
	"log/slog"
	"sync"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type fakePrefs struct {
	single bool
	err    error
	block  bool
	reads  int
}

func (p *fakePrefs) SingleLanguage(ctx context.Context, _ queue.Admitting) (bool, error) {
	p.reads++
	if p.block {
		<-ctx.Done()
		return false, ctx.Err()
	}
	return p.single, p.err
}

// The gate is Python's single_language_hint_for_user_async: a Velma-only language and an
// explicit single-language owner, with a bounded read that fails open to auto-detect.
func TestLanguageGateMirrorsPythonSingleLanguageHint(t *testing.T) {
	a := queuetest.Admitting(t, "owner")
	for _, tc := range []struct {
		name     string
		route    session.Route
		language string
		prefs    fakePrefs
		want     string
		reads    int
		fallback hintFallback
	}{
		{"single hebrew", session.Modulate, "he", fakePrefs{single: true}, "he", 1, ""},
		{"multilingual hebrew", session.Modulate, "he", fakePrefs{}, "", 1, ""},
		{"legacy hebrew alias", session.Modulate, "iw", fakePrefs{single: true}, "he", 1, ""},
		{"single english", session.Modulate, "en", fakePrefs{single: true}, "", 0, ""},
		{"multi", session.Modulate, "multi", fakePrefs{single: true}, "", 0, ""},
		{"blank", session.Modulate, "", fakePrefs{single: true}, "", 0, ""},
		{"soniox route", session.Soniox, "he", fakePrefs{single: true}, "", 0, ""},
		{"read error", session.Modulate, "he", fakePrefs{single: true, err: errors.New("synthetic outage")}, "", 1, hintUnavailable},
		{"read timeout", session.Modulate, "he", fakePrefs{block: true}, "", 1, hintTimeout},
	} {
		t.Run(tc.name, func(t *testing.T) {
			prefs := tc.prefs
			gate := newLanguageGate(&prefs, prometheus.NewRegistry())
			if got := gate.hint(t.Context(), a, tc.route, tc.language); got != tc.want || prefs.reads != tc.reads {
				t.Fatalf("hint %q after %d reads, want %q after %d", got, prefs.reads, tc.want, tc.reads)
			}
			for _, reason := range []hintFallback{hintTimeout, hintUnavailable} {
				want := 0.0
				if reason == tc.fallback {
					want = 1
				}
				if got := fallbackCount(t, gate, reason); got != want {
					t.Errorf("%s fallbacks = %v, want %v", reason, got, want)
				}
			}
		})
	}
}

// A call that ended on its own is not a preference fallback: SendReserved refuses it.
func TestLanguageGateDoesNotCountAnEndedCall(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	gate := newLanguageGate(&fakePrefs{block: true}, prometheus.NewRegistry())
	if got := gate.hint(ctx, queuetest.Admitting(t, "owner"), session.Modulate, "he"); got != "" {
		t.Fatalf("hint %q on an ended call", got)
	}
	for _, reason := range []hintFallback{hintTimeout, hintUnavailable} {
		if got := fallbackCount(t, gate, reason); got != 0 {
			t.Fatalf("%s fallbacks = %v on an ended call", reason, got)
		}
	}
}

// fallbackCount reads one series without pulling in prometheus/testutil.
func fallbackCount(t *testing.T, gate languageGate, reason hintFallback) float64 {
	t.Helper()
	var m dto.Metric
	if err := gate.fallbacks.WithLabelValues(hintFallbackLabels(reason)...).Write(&m); err != nil {
		t.Fatal(err)
	}
	return m.GetCounter().GetValue()
}

type capturingVendor struct{ requests chan speech.Request }

func (v capturingVendor) SendReserved(_ context.Context, _ queue.Admitting, in speech.Request) (speech.Transcript, error) {
	v.requests <- in
	return speech.Transcript{Utterances: []speech.Utterance{{Text: "word", Start: .1, End: .5}}}, nil
}

// A claimed Modulate chunk carries the gated hint beside its unchanged language.
func TestVendorSendsGatedLanguageHint(t *testing.T) {
	for _, tc := range []struct {
		name, language string
		single         bool
		want           string
	}{
		{"single hebrew", "he", true, "he"},
		{"multilingual hebrew", "he", false, ""},
		{"single english", "en", true, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx := t.Context()
			store, _, pool, q := openSessionHTTPTestStores(t)
			gpu := sessionGPU{store: store, queue: q, logger: slog.New(slog.DiscardHandler),
				language: languageGate{prefs: &fakePrefs{single: tc.single}}}
			seedVendorWork(t, &gpu, []session.Route{session.Modulate})
			if _, err := pool.Exec(ctx, `UPDATE session_chunks SET metadata=metadata||jsonb_build_object('language',$1::text)`, tc.language); err != nil {
				t.Fatal(err)
			}
			vendor := capturingVendor{make(chan speech.Request, 1)}
			var group sync.WaitGroup
			claimed, err := gpu.startVendor(ctx, session.Modulate, vendor, make(chan struct{}, 1), &group)
			group.Wait()
			if !claimed || err != nil {
				t.Fatalf("claim %t: %v", claimed, err)
			}
			if got := <-vendor.requests; got.Language != tc.language || got.LanguageHint != tc.want {
				t.Fatalf("request language %q, hint %q; want %q, %q", got.Language, got.LanguageHint, tc.language, tc.want)
			}
		})
	}
}
