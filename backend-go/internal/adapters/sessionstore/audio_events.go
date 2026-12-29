package sessionstore

import (
	"errors"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// AudioEvent is one committed chunk transition, in capture seconds. Each is emitted
// after the transaction that made it commits and only when that transaction changed
// the row, so a retried upload, a replayed vendor receipt, a duplicate settle or a
// second vendor send counts once per real event. A process that dies between the
// commit and the increment loses the event; it never repeats one.
type AudioEvent struct {
	// Kind is "admitted", "completed" or "failed".
	Kind string
	// Outcome is the completed outcome: success, silence or no_recoverable_speech.
	Outcome string
	// Vendor is the vendor attempt this event settled: "modulate", "soniox" or "".
	Vendor string
	// VendorOutcome is the attempt outcome: ok, empty_validated or abandoned.
	VendorOutcome string
	Seconds       float64
}

func (s *Store) observeAudio(e AudioEvent) {
	if s.observeAudioEvent != nil && e.Seconds > 0 {
		s.observeAudioEvent(e)
	}
}

// RegisterAudioEvents exports the audio-second counters under the names, labels and
// unit (seconds) Python uses, so a query over both engines adds them:
// omi_batch_pipeline_correctness_audio_seconds_total{event}, omi_batch_pipeline_completed_audio_seconds_total{outcome}
// and omi_batch_pipeline_vendor_attempt_audio_seconds_total{provider,outcome}.
// Python's series carry other jobs (Cloud Run application metrics, the GKE batch worker); these carry
// job prod-omi-workerd (admitted audio also prod-omi-apid), so the sets never overlap.
func (s *Store) RegisterAudioEvents(reg *prometheus.Registry) error {
	correctness := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_batch_pipeline_correctness_audio_seconds_total",
		Help: "Captured duration at each observed transition",
	}, []string{"event"})
	completed := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_batch_pipeline_completed_audio_seconds_total",
		Help: "Capture audio seconds at unique fenced completion, including silence",
	}, []string{"outcome"})
	vendor := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_batch_pipeline_vendor_attempt_audio_seconds_total",
		Help: "Audio seconds sent to a vendor, by settled outcome",
	}, []string{"provider", "outcome"})
	var err error
	if correctness, err = registerOnce(reg, correctness); err != nil {
		return err
	}
	if completed, err = registerOnce(reg, completed); err != nil {
		return err
	}
	if vendor, err = registerOnce(reg, vendor); err != nil {
		return err
	}
	releaseFailed, err := registerOnce(reg, prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_go_batch_release_settled_failures_total",
		Help: "Settled chunks whose unused held audio could not be released after the settlement committed. A repeated failure leaves the owner's audio held.",
	}))
	if err != nil {
		return err
	}
	s.observeReleaseFailed = releaseFailed.Inc
	damaged, err := registerOnce(reg, prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_go_batch_session_audio_damaged_total",
		Help: "Recording scans stopped by invalid packed audio spans, including retries.",
	}))
	if err != nil {
		return err
	}
	s.observeDamagedAudio = damaged.Inc
	for _, event := range []string{"admitted", "failed"} {
		correctness.WithLabelValues(event)
	}
	for _, outcome := range []string{"success", "silence", "no_recoverable_speech"} {
		completed.WithLabelValues(outcome)
	}
	for _, provider := range []string{"modulate", "soniox"} {
		for _, outcome := range []string{"ok", "empty_validated", "abandoned"} {
			vendor.WithLabelValues(provider, outcome)
		}
	}
	s.observeAudioEvent = func(e AudioEvent) {
		switch e.Kind {
		case "admitted", "failed":
			correctness.WithLabelValues(e.Kind).Add(e.Seconds)
		case "completed":
			completed.WithLabelValues(e.Outcome).Add(e.Seconds)
		}
		if e.Vendor == string(session.Modulate) || e.Vendor == string(session.Soniox) {
			vendor.WithLabelValues(e.Vendor, e.VendorOutcome).Add(e.Seconds)
		}
	}
	return s.registerRepeatChecks(reg)
}

func (s *Store) registerRepeatChecks(reg *prometheus.Registry) error {
	decisions, err := registerOnce(reg, prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_repeat_checks_total", Help: "Pending file speech checks at usage publication.",
	}, []string{"outcome"}))
	if err != nil {
		return err
	}
	dropped, err := registerOnce(reg, prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_go_batch_repeat_seconds_total", Help: "Speech seconds excluded because a live recording already has the audio.",
	}))
	if err != nil {
		return err
	}
	s.observeRepeat = func(outcome string, seconds float64) {
		decisions.WithLabelValues(outcome).Inc()
		if outcome == "repeat" {
			dropped.Add(seconds)
		}
	}
	return nil
}

// vendorAttempt names a settled vendor attempt. Go cannot yet tell a lost reply from an
// invalid one at settlement, so a paid failure is "abandoned".
func vendorAttempt(route session.Route, paid, failed, hasPayload bool) (vendor, outcome string) {
	if route != session.Modulate && route != session.Soniox || !paid {
		return "", ""
	}
	switch {
	case failed:
		return string(route), "abandoned"
	case hasPayload:
		return string(route), "ok"
	}
	return string(route), "empty_validated"
}

// settledAudio is what settle read from the row it changed: the route the chunk
// actually ran on (the route column, not the gpu-handover display route) and its length.
type settledAudio struct {
	route   session.Route
	seconds float64
	extra   bool
}

// observeResent counts a paid send that failed while its chunk moves on to the other vendor.
// The chunk itself has neither failed nor completed.
func (s *Store) observeResent(a settledAudio, paid bool) {
	vendor, outcome := vendorAttempt(a.route, paid, true, false)
	s.observeAudio(AudioEvent{Vendor: vendor, VendorOutcome: outcome, Seconds: a.seconds})
}

func (s *Store) observeSettled(a settledAudio, r session.Result) {
	if a.extra {
		outcome := "words"
		if r.Failed {
			outcome = "failed_again"
		}
		if r.FailureReason == string(VendorNoWords) {
			outcome = "no_words"
		}
		s.finalOutcome(outcome, 1)
	}
	if s.observeAudioEvent == nil {
		return
	}
	e := AudioEvent{Seconds: a.seconds}
	e.Vendor, e.VendorOutcome = vendorAttempt(a.route, r.Paid, r.Failed, r.Payload != nil)
	switch {
	case r.Failed:
		e.Kind = "failed"
	case a.route != session.GPU:
		// Python counts completed audio on the GPU worker only, and readers call it GPU hours.
	case r.Payload != nil:
		e.Kind, e.Outcome = "completed", "success"
	case r.SpeechDetectedNoText:
		e.Kind, e.Outcome = "completed", "no_recoverable_speech"
	default:
		e.Kind, e.Outcome = "completed", "silence"
	}
	s.observeAudio(e)
}

// registerOnce registers c, or returns the collector already registered under its name, so two
// stores on one registry share their counters.
func registerOnce[C prometheus.Collector](reg *prometheus.Registry, c C) (C, error) {
	err := reg.Register(c)
	if err == nil {
		return c, nil
	}
	if dup, ok := errors.AsType[prometheus.AlreadyRegisteredError](err); ok {
		if existing, same := dup.ExistingCollector.(C); same {
			return existing, nil
		}
	}
	return c, err
}

// afterSettle reports one committed settlement: the route outcome, then its audio seconds.
func (s *Store) afterSettle(route session.Route, result session.Result, audio settledAudio) {
	if s.observeRoute != nil {
		outcome := "settled"
		if result.Failed {
			outcome = "failed"
		}
		s.observeRoute(route, outcome)
	}
	s.observeSettled(audio, result)
}

// audioSeconds is the capture seconds of the rows one upload newly inserted, for the audio counters.
type audioSeconds struct{ admittedSeconds float64 }

// add counts a row of this call, and reports whether it was newly inserted.
func (a *audioSeconds) add(row session.Chunk, fresh bool) bool {
	if fresh {
		a.admittedSeconds += row.CaptureEnd - row.CaptureStart
	}
	return fresh
}
