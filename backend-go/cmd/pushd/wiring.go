package main

import (
	"context"
	"errors"
	"net/http"
	"slices"
	"time"

	"google.golang.org/api/option"
	htransport "google.golang.org/api/transport/http"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devwebhook"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdfcm"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdsettings"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// openSinks fills each port from the configuration. Ports without a selected production
// adapter keep the shadow adapter. close releases every connection opened here.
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
	if cfg.adapters.devWebhooks != adapterLive {
		return s, closeAll, nil
	}
	var notify devwebhook.Notifier = unsentNotifier{m: m}
	if cfg.adapters.fcm == adapterLive {
		client, _, clientErr := htransport.NewClient(ctx, option.WithScopes(fcmScopes...))
		if clientErr != nil {
			return sinks{}, closeAll, errors.Join(clientErr, closeAll())
		}
		sender, closeFCM, fcmErr := openFCM(ctx, cfg, m, client, "")
		if fcmErr != nil {
			return sinks{}, closeAll, errors.Join(fcmErr, closeAll())
		}
		closers = append(closers, closeFCM)
		notify = sender
	}
	hooks, err := devwebhook.New(redis, clock.System{}, notify, webhookObserver{m: m}, devwebhook.Config{})
	if err != nil {
		return sinks{}, closeAll, errors.Join(err, closeAll())
	}
	closers = append(closers, func() error { hooks.Close(); return nil })
	s.transcripts[sinkTranscriptWebhook] = timedTranscript{name: sinkTranscriptWebhook, inner: hooks, m: m}
	s.audio[pushd.AudioWebhook] = timedAudio{name: sinkAudioWebhook, inner: hooks, m: m}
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

// fcmScopes are the OAuth scopes of the FCM client: firebase_admin's application-default
// credential asks for cloud-platform, which covers messages:send.
var fcmScopes = []string{"https://www.googleapis.com/auth/cloud-platform"}

// openFCM builds Python's send_notification on the owner's fenced Firestore token store.
// client must attach the service account's OAuth token; an empty endpoint is FCM's.
func openFCM(ctx context.Context, cfg config, m *metrics, client *http.Client, endpoint string) (*pushdfcm.Sender, func() error, error) {
	docs, err := docstore.Open(ctx, cfg.adapters.firestore)
	if err != nil {
		return nil, nil, err
	}
	sender, err := pushdfcm.New(client, pushdfcm.FirestoreTokens{Docs: docs}, clock.System{}, fcmObserver{m: m},
		pushdfcm.Config{Project: cfg.adapters.firestore.Project, Endpoint: endpoint})
	if err != nil {
		return nil, nil, errors.Join(err, docs.Close())
	}
	return sender, docs.Close, nil
}

// fcmObserver counts notification outcomes and per-device platform codes, both closed sets.
type fcmObserver struct{ m *metrics }

func (o fcmObserver) Notification(outcome pushdfcm.Outcome) {
	o.m.fcmNotifications.WithLabelValues(string(outcome)).Inc()
}

func (o fcmObserver) Device(code string) { o.m.fcmDevices.WithLabelValues(code).Inc() }

// unsentNotifier stands in for Python's send_notification (FCM) while PUSHD_FCM=shadow: it
// counts the notification and sends nothing. serve stays refused while it is used.
type unsentNotifier struct{ m *metrics }

func (n unsentNotifier) Notify(context.Context, string, string, string) error {
	n.m.unported.WithLabelValues("webhook_notification").Inc()
	return nil
}
