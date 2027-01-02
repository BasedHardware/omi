package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"sync"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
	t.Parallel()
	a := queuetest.Admitting(t, "owner")
	for _, tc := range []struct {
		name     string
		route    session.Route
		language string
		prefs    fakePrefs
		want     string
		reads    int
		fallback hintFallback
		err      error
	}{
		{"single hebrew", session.Modulate, "he", fakePrefs{single: true}, "he", 1, "", nil},
		{"multilingual hebrew", session.Modulate, "he", fakePrefs{}, "", 1, "", nil},
		{"legacy hebrew alias", session.Modulate, "iw", fakePrefs{single: true}, "he", 1, "", nil},
		{"single english", session.Modulate, "en", fakePrefs{single: true}, "", 0, "", nil},
		{"multi", session.Modulate, "multi", fakePrefs{single: true}, "", 0, "", nil},
		{"blank", session.Modulate, "", fakePrefs{single: true}, "", 0, "", nil},
		{"soniox route", session.Soniox, "he", fakePrefs{single: true}, "", 0, "", nil},
		{"read error", session.Modulate, "he", fakePrefs{single: true, err: errors.New("synthetic outage")}, "", 1, hintUnavailable, nil},
		{"read timeout", session.Modulate, "he", fakePrefs{block: true}, "", 1, hintTimeout, nil},
		// The store's own deadline arrives before the local timer fires.
		{"server deadline", session.Modulate, "he", fakePrefs{err: fmt.Errorf("synthetic read: %w", context.DeadlineExceeded)}, "", 1, hintTimeout, nil},
		{"owner deleting", session.Modulate, "he", fakePrefs{single: true, err: fmt.Errorf("synthetic read: %w", docstore.ErrOwnerDeleting)}, "", 1, "", docstore.ErrOwnerDeleting},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			prefs := tc.prefs
			gate := newLanguageGate(&prefs, prometheus.NewRegistry())
			got, err := gate.hint(t.Context(), a, tc.route, tc.language)
			if got != tc.want || prefs.reads != tc.reads || !errors.Is(err, tc.err) {
				t.Fatalf("hint %q, %v after %d reads; want %q, %v after %d", got, err, prefs.reads, tc.want, tc.err, tc.reads)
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
	t.Parallel()
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	gate := newLanguageGate(&fakePrefs{block: true}, prometheus.NewRegistry())
	if got, err := gate.hint(ctx, queuetest.Admitting(t, "owner"), session.Modulate, "he"); got != "" || err != nil {
		t.Fatalf("hint %q, %v on an ended call", got, err)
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
	t.Parallel()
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
			t.Parallel()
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

// A deleting owner's chunk is neither authorized nor sent, and counts no fallback.
func TestVendorSendsNothingForADeletingOwner(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	store, _, pool, q := openSessionHTTPTestStores(t)
	gate := newLanguageGate(&fakePrefs{single: true, err: fmt.Errorf("synthetic read: %w", docstore.ErrOwnerDeleting)}, prometheus.NewRegistry())
	gpu := sessionGPU{store: store, queue: q, logger: slog.New(slog.DiscardHandler), language: gate}
	seedVendorWork(t, &gpu, []session.Route{session.Modulate})
	if _, err := pool.Exec(ctx, `UPDATE session_chunks SET metadata=metadata||'{"language":"he"}'::jsonb`); err != nil {
		t.Fatal(err)
	}
	vendor := capturingVendor{make(chan speech.Request, 1)}
	var group sync.WaitGroup
	claimed, err := gpu.startVendor(ctx, session.Modulate, vendor, make(chan struct{}, 1), &group)
	group.Wait()
	if !claimed || err != nil {
		t.Fatalf("claim %t: %v", claimed, err)
	}
	if sent := len(vendor.requests); sent != 0 {
		t.Fatalf("sent %d requests for a deleting owner", sent)
	}
	var authorized, paid int
	err = pool.QueryRow(ctx, `SELECT count(*) FILTER (WHERE authorized_at IS NOT NULL), count(*) FILTER (WHERE paid)
		FROM session_chunks`).Scan(&authorized, &paid)
	if err != nil || authorized != 0 || paid != 0 {
		t.Fatalf("authorized %d, paid %d: %v", authorized, paid, err)
	}
	for _, reason := range []hintFallback{hintTimeout, hintUnavailable} {
		if got := fallbackCount(t, gate, reason); got != 0 {
			t.Fatalf("%s fallbacks = %v for a deleting owner", reason, got)
		}
	}
}

// One vendor reply counts once, by the chunk's requested language. Every series is
// registered at zero, because the exporter drops a series' first sample.
func TestVendorReplyCountsReportedLanguage(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	store, _, pool, q := openSessionHTTPTestStores(t)
	registry := prometheus.NewRegistry()
	gpu := sessionGPU{store: store, queue: q, logger: slog.New(slog.DiscardHandler), language: newLanguageGate(&fakePrefs{}, registry)}
	if got := languageReplies(t, registry); len(got) != 2*3*len(speech.CountedLanguages()) {
		t.Fatalf("registered series = %d", len(got))
	}
	seedVendorWork(t, &gpu, []session.Route{session.Modulate})
	if _, err := pool.Exec(ctx, `UPDATE session_chunks SET metadata=metadata||'{"language":"iw"}'::jsonb`); err != nil {
		t.Fatal(err)
	}
	var group sync.WaitGroup
	claimed, err := gpu.startVendor(ctx, session.Modulate, arabicVendor{}, make(chan struct{}, 1), &group)
	group.Wait()
	if !claimed || err != nil {
		t.Fatalf("claim %t: %v", claimed, err)
	}
	for series, count := range languageReplies(t, registry) {
		want := 0.0
		if series == "he/other/modulate" {
			want = 1
		}
		if count != want {
			t.Errorf("%s = %v, want %v", series, count, want)
		}
	}
	// Automatic and batch-Parakeet languages ask for nothing to compare.
	for _, language := range []string{"", "multi", "en"} {
		gpu.language.reply(session.Soniox, language, []speech.Utterance{{Text: "word", Language: "en"}})
	}
	if got := languageReplies(t, registry); len(got) != 2*3*len(speech.CountedLanguages()) {
		t.Fatalf("series after uncounted languages = %d", len(got))
	}
}

type arabicVendor struct{}

func (arabicVendor) SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error) {
	return speech.Transcript{Language: "ar", Utterances: []speech.Utterance{{Text: "word", Start: .1, End: .5, Language: "ar"}}}, nil
}

func languageReplies(t *testing.T, registry *prometheus.Registry) map[string]float64 {
	t.Helper()
	families, err := registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]float64{}
	for _, family := range families {
		if family.GetName() != "omi_batch_pipeline_vendor_language_total" {
			continue
		}
		for _, metric := range family.GetMetric() {
			labels := metric.GetLabel() // sorted by name: language, outcome, provider
			out[labels[0].GetValue()+"/"+labels[1].GetValue()+"/"+labels[2].GetValue()] = metric.GetCounter().GetValue()
		}
	}
	return out
}
