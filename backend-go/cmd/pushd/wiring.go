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
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdapps"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdfcm"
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
	s.speaker = shadowSpeakerLearning{m: m}
	var closers []func() error
	closeAll := func() error { return closeSinks(closers) }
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
	if cfg.adapters.appIntegrations == adapterLive {
		release, appsErr := openAppIntegrations(ctx, cfg.adapters, &s, m)
		if appsErr != nil {
			return sinks{}, closeAll, errors.Join(appsErr, closeAll())
		}
		closers = append(closers, release)
	}
	if cfg.adapters.devWebhooks == adapterLive {
		notify, closeNotify, notifyErr := openNotifier(ctx, cfg, m, fcmClient, "")
		if notifyErr != nil {
			return sinks{}, closeAll, errors.Join(notifyErr, closeAll())
		}
		closers = append(closers, closeNotify)
		hooks, closeHooks, hooksErr := openDeveloperWebhooks(ctx, cfg, redis, notify, m)
		if hooksErr != nil {
			return sinks{}, closeAll, errors.Join(hooksErr, closeAll())
		}
		closers = append(closers, closeHooks)
		s.transcripts[sinkTranscriptWebhook] = timedTranscript{name: sinkTranscriptWebhook, inner: hooks, m: m}
		s.audio[pushd.AudioWebhook] = timedAudio{name: sinkAudioWebhook, inner: hooks, m: m}
	}
	if cfg.adapters.custody == adapterLive {
		custody, owner, release, custodyErr := openCustody(ctx, cfg.adapters, m)
		if custodyErr != nil {
			return sinks{}, closeAll, errors.Join(custodyErr, closeAll())
		}
		closers = append(closers, release)
		s.custody = custody
		s.settings = fencedSettings{owner: owner, inner: s.settings}
	}
	if cfg.adapters.speakerLearning == adapterLive {
		learning, err := openSpeakerLearning(ctx, cfg.adapters.speakerTasks, m)
		if err != nil {
			return sinks{}, closeAll, errors.Join(err, closeAll())
		}
		s.speaker = learning
	}
	return s, closeAll, nil
}

// openAppIntegrations opens backend-sync's transcript and audio-bytes clients and binds
// them; release closes both.
func openAppIntegrations(ctx context.Context, a adapterConfig, s *sinks, m *metrics) (func() error, error) {
	apps, err := pushdapps.New(ctx, pushdapps.Config{URL: a.appIntegrationsURL, Audience: a.appIntegrationsAudience})
	if err != nil {
		return nil, err
	}
	audio, err := pushdapps.NewAudio(ctx, pushdapps.Config{
		URL: pushdapps.AudioURL(a.appIntegrationsURL), Audience: a.appIntegrationsAudience,
	})
	if err != nil {
		apps.Close()
		return nil, err
	}
	bindAppIntegrations(s, apps, audio, m)
	return func() error { audio.Close(); apps.Close(); return nil }, nil
}

// bindAppIntegrations puts backend-sync's realtime integrations behind the transcript port
// and its audio-bytes apps (trigger_realtime_audio_bytes) behind the audio_app port. Both
// are selected together by PUSHD_APP_INTEGRATIONS=live.
func bindAppIntegrations(s *sinks, transcripts transcriptSink, audio audioSink, m *metrics) {
	s.transcripts[sinkIntegrations] = timedTranscript{name: sinkIntegrations, inner: transcripts, m: m}
	s.audio[pushd.AudioApp] = timedAudio{name: sinkAudioApp, inner: audio, m: m}
}

// closeSinks releases connections in reverse acquisition order.
func closeSinks(closers []func() error) error {
	var errs []error
	for _, closeOne := range slices.Backward(closers) {
		errs = append(errs, closeOne())
	}
	return errors.Join(errs...)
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

func (o webhookObserver) Fragments(outcome devwebhook.Outcome, count int) {
	if outcome != devwebhook.NotConfigured && count > 0 {
		o.m.fragments.WithLabelValues("developer", string(outcome)).Add(float64(count))
	}
}

func (o webhookObserver) Delivery(w devwebhook.Webhook, outcome devwebhook.Outcome) {
	o.m.webhookDeliveries.WithLabelValues(string(w), string(outcome)).Inc()
}

func (o webhookObserver) Attempt(w devwebhook.Webhook, result string) {
	o.m.webhookAttempts.WithLabelValues(string(w), result).Inc()
}

// fcmScopes are the OAuth scopes of the FCM client: firebase_admin's application-default
// credential asks for cloud-platform, which covers messages:send.
var fcmScopes = []string{"https://www.googleapis.com/auth/cloud-platform"}

// fcmClient is the FCM HTTP client with the pod's application-default credentials.
func fcmClient(ctx context.Context) (*http.Client, error) {
	client, _, err := htransport.NewClient(ctx, option.WithScopes(fcmScopes...))
	return client, err
}

// openNotifier fills the developer webhooks' Notifier: the counting stand-in under
// PUSHD_FCM=shadow, else Python's send_notification on the owner's fenced Firestore token
// store. newClient must attach the service account's OAuth token; an empty endpoint is FCM's.
func openNotifier(ctx context.Context, cfg config, m *metrics, newClient func(context.Context) (*http.Client, error),
	endpoint string,
) (devwebhook.Notifier, func() error, error) {
	if cfg.adapters.fcm != adapterLive {
		return unsentNotifier{m: m}, func() error { return nil }, nil
	}
	client, err := newClient(ctx)
	if err != nil {
		return nil, nil, err
	}
	docs, err := docstore.Open(ctx, cfg.adapters.firestore, fcmAccounting(m))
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

// fcmAccounting counts the token store's Firestore reads in omi_pushd_firestore_reads_total
// (op fcm_lookup, fcm_not_found or fcm_query: docstore's closed read kinds) and its writes
// in omi_pushd_firestore_writes_total.
func fcmAccounting(m *metrics) docstore.Accounting {
	return docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(_, kind, _ string, count int) {
			m.firestoreReads.WithLabelValues("fcm_" + kind).Add(float64(count))
		},
		Write: func(_, operation, _ string) { m.firestoreWrites.WithLabelValues("fcm_" + operation).Inc() },
	}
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

func (n unsentNotifier) NotifyIfCurrent(ctx context.Context, _ string, _ string, _ string, current func(context.Context) bool) error {
	if !current(ctx) {
		return nil
	}
	n.m.unported.WithLabelValues("webhook_notification").Inc()
	return nil
}

func openDeveloperWebhooks(ctx context.Context, cfg config, redis *redisx.Client, notify devwebhook.Notifier, m *metrics) (*devwebhook.Webhooks, func() error, error) {
	docs, err := docstore.Open(ctx, cfg.adapters.firestore, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(_, kind, _ string, count int) {
			m.firestoreReads.WithLabelValues("source_" + kind).Add(float64(count))
		},
	})
	if err != nil {
		return nil, nil, err
	}
	clk := clock.System{}
	history, closeFlags, err := openHistory(ctx, cfg.adapters.flagStore, redis, clk)
	if err != nil {
		return nil, nil, errors.Join(err, docs.Close())
	}
	hooks, err := devwebhook.New(redis, clk, notify, webhookObserver{m: m}, devwebhook.Config{Source: liveSource(docs, clk, m, history)})
	if err != nil {
		return nil, nil, errors.Join(err, closeFlags(), docs.Close())
	}
	return hooks, func() error { hooks.Close(); return errors.Join(closeFlags(), docs.Close()) }, nil
}
