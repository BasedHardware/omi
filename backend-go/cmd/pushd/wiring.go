package main

import (
	"context"
	"errors"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devwebhook"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdsettings"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// openSinks fills each port from the configuration. Ports without a selected production
// adapter keep the shadow adapter, and custody stays nil unless PUSHD_CUSTODY=live: a shadow
// pod never writes audio. close releases every connection opened here.
func openSinks(ctx context.Context, cfg config, m *metrics) (sinks, func() error, error) {
	s := shadowSinks(cfg.shadowSettings)
	var closers []func() error
	closeAll := func() error {
		var errs []error
		for _, closeOne := range slices.Backward(closers) {
			errs = append(errs, closeOne())
		}
		return errors.Join(errs...)
	}
	if cfg.adapters.settings != adapterLive {
		return s, closeAll, nil
	}
	redis, err := redisx.New(cfg.adapters.redis)
	if err != nil {
		return sinks{}, closeAll, err
	}
	closers = append(closers, redis.Close)
	reader, err := docstore.OpenReader(ctx, cfg.adapters.firestore, docstore.WithReadCounter(m.firestoreRead))
	if err != nil {
		return sinks{}, closeAll, errors.Join(err, closeAll())
	}
	closers = append(closers, reader.Close)
	live, err := pushdsettings.New(redis, reader, docstore.NewCounter(reader))
	if err != nil {
		return sinks{}, closeAll, errors.Join(err, closeAll())
	}
	s.settings = timedSettings{inner: live, m: m}
	if cfg.adapters.devWebhooks == adapterLive {
		hooks, hooksErr := devwebhook.New(redis, clock.System{}, unsentNotifier{m: m}, webhookObserver{m: m}, devwebhook.Config{})
		if hooksErr != nil {
			return sinks{}, closeAll, errors.Join(hooksErr, closeAll())
		}
		closers = append(closers, func() error { hooks.Close(); return nil })
		s.transcripts[sinkTranscriptWebhook] = timedTranscript{name: sinkTranscriptWebhook, inner: hooks, m: m}
		s.audio[pushd.AudioWebhook] = timedAudio{name: sinkAudioWebhook, inner: hooks, m: m}
	}
	if cfg.adapters.custody == adapterLive {
		custody, owner, release, custodyErr := openCustody(ctx, cfg.adapters)
		if custodyErr != nil {
			return sinks{}, closeAll, errors.Join(custodyErr, closeAll())
		}
		closers = append(closers, release)
		s.custody = custody
		s.settings = fencedSettings{owner: owner, inner: s.settings}
	}
	return s, closeAll, nil
}

// timedSettings records the outcome and latency of each settings read.
type timedSettings struct {
	inner settingsSource
	m     *metrics
}

func (t timedSettings) Settings(ctx context.Context, uid string) (pushd.Settings, error) {
	start := time.Now()
	settings, err := t.inner.Settings(ctx, uid)
	result := "ok"
	if readErr, ok := errors.AsType[*pushdsettings.ReadError](err); ok {
		result = string(readErr.Source) + "_error"
	} else if err != nil {
		result = "error"
	}
	t.m.settingsReads.WithLabelValues(result).Inc()
	t.m.portSeconds.WithLabelValues("settings", result).Observe(time.Since(start).Seconds())
	return settings, err
}

// timedTranscript and timedAudio record each delivery port call's latency.
type timedTranscript struct {
	name  string
	inner transcriptSink
	m     *metrics
}

func (t timedTranscript) Transcript(ctx context.Context, uid, clientKind string, item pushd.TranscriptItem) error {
	start := time.Now()
	err := t.inner.Transcript(ctx, uid, clientKind, item)
	t.m.portSeconds.WithLabelValues(t.name, resultOf(err)).Observe(time.Since(start).Seconds())
	return err
}

type timedAudio struct {
	name  string
	inner audioSink
	m     *metrics
}

func (t timedAudio) Audio(ctx context.Context, uid string, item pushd.AudioItem) error {
	start := time.Now()
	err := t.inner.Audio(ctx, uid, item)
	t.m.portSeconds.WithLabelValues(t.name, resultOf(err)).Observe(time.Since(start).Seconds())
	return err
}

func resultOf(err error) string {
	if err != nil {
		return "error"
	}
	return "ok"
}

// webhookObserver counts developer webhook outcomes and attempts; every label comes from
// devwebhook's closed sets.
type webhookObserver struct{ m *metrics }

func (o webhookObserver) Delivery(w devwebhook.Webhook, outcome devwebhook.Outcome) {
	o.m.webhookDeliveries.WithLabelValues(string(w), string(outcome)).Inc()
}

func (o webhookObserver) Attempt(w devwebhook.Webhook, result string) {
	o.m.webhookAttempts.WithLabelValues(string(w), result).Inc()
}

// unsentNotifier stands in for Python's send_notification (FCM), which has no Go adapter
// yet: it counts the notification and sends nothing. serve stays refused while it is used.
type unsentNotifier struct{ m *metrics }

func (n unsentNotifier) Notify(context.Context, string, string, string) error {
	n.m.unported.WithLabelValues("webhook_notification").Inc()
	return nil
}
