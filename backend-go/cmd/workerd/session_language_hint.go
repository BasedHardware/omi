package main

import (
	"context"
	"errors"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// languagePrefsTimeout is Python's SINGLE_LANGUAGE_PREFS_TIMEOUT_SECONDS.
const languagePrefsTimeout = 750 * time.Millisecond

type singleLanguagePrefs interface {
	SingleLanguage(context.Context, queue.Admitting) (bool, error)
}

// hintFallback is why a hintable chunk kept Velma-2 auto-detection.
type hintFallback string

const (
	hintTimeout     hintFallback = "timeout"
	hintUnavailable hintFallback = "unavailable"
)

// languageGate names a language to Velma-2 only as Python's
// single_language_hint_for_user_async does (#28989): the chunk's language is one
// batch Parakeet cannot serve and the owner chose single-language mode. A slow or
// failed preference read keeps auto-detection and counts on omi_fallback_total
// with the labels Python's record_fallback uses for the same branch.
type languageGate struct {
	prefs     singleLanguagePrefs
	fallbacks *prometheus.CounterVec
	replies   *prometheus.CounterVec
}

func newLanguageGate(prefs singleLanguagePrefs, registry prometheus.Registerer) languageGate {
	fallbacks := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_fallback_total",
		Help: "Fallback / resilience transitions by component, path, reason, and outcome",
	}, []string{"component", "from_mode", "to_mode", "reason", "outcome"})
	for _, reason := range []hintFallback{hintTimeout, hintUnavailable} {
		fallbacks.WithLabelValues(hintFallbackLabels(reason)...)
	}
	// Python counts its own vendor replies under the same name and labels.
	replies := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_batch_pipeline_vendor_language_total",
		Help: "Vendor replies with words, by requested language and whether most of the text came back in it",
	}, []string{"provider", "language", "outcome"})
	// The exporter drops a series' first sample, so a count that starts at 1 would be lost.
	for _, route := range []session.Route{session.Modulate, session.Soniox} {
		for _, language := range speech.CountedLanguages() {
			for _, outcome := range []speech.LanguageOutcome{speech.LanguageSame, speech.LanguageOther, speech.LanguageUnknown} {
				replies.WithLabelValues(string(route), language, string(outcome))
			}
		}
	}
	registry.MustRegister(fallbacks, replies)
	return languageGate{prefs: prefs, fallbacks: fallbacks, replies: replies}
}

// reply counts one vendor reply with words. A language outside the closed set,
// including automatic, asks for nothing to compare.
func (g languageGate) reply(route session.Route, language string, lines []speech.Utterance) {
	requested := speech.ModulateLanguageHint(language)
	if g.replies == nil || requested == "" || len(lines) == 0 {
		return
	}
	g.replies.WithLabelValues(string(route), requested, string(speech.OutcomeIn(requested, lines))).Inc()
}

func hintFallbackLabels(reason hintFallback) []string {
	return []string{"stt_prerecorded", "language_hint", "auto_detect", string(reason), "degraded"}
}

// hint returns the Request.LanguageHint for one vendor chunk, or "". It returns
// docstore.ErrOwnerDeleting when the deletion fence refuses the owner: the caller must
// then send nothing, and no fallback is counted.
func (g languageGate) hint(ctx context.Context, a queue.Admitting, route session.Route, language string) (string, error) {
	hint := speech.ModulateLanguageHint(language)
	if route != session.Modulate || hint == "" || g.prefs == nil {
		return "", nil
	}
	read, cancel := context.WithTimeout(ctx, languagePrefsTimeout)
	defer cancel()
	single, err := g.prefs.SingleLanguage(read, a)
	switch {
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return "", err
	case err == nil && single:
		return hint, nil
	case err == nil || ctx.Err() != nil || a.Err() != nil:
		// Not single-language, or the call itself ended and SendReserved refuses it.
	case errors.Is(read.Err(), context.DeadlineExceeded) || errors.Is(err, context.DeadlineExceeded):
		g.fallback(hintTimeout)
	default:
		g.fallback(hintUnavailable)
	}
	return "", nil
}

func (g languageGate) fallback(reason hintFallback) {
	if g.fallbacks != nil {
		g.fallbacks.WithLabelValues(hintFallbackLabels(reason)...).Inc()
	}
}
