package main

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Every effect a session has leaves through one of these ports. Ports without a selected
// production adapter (adapters.go, wiring.go) keep shadow adapters that count and drop, and
// serve refuses to start while any port is unported. README.md lists which exist.

// settingsSource reads the owner's switches once per socket: is_audio_bytes_app_enabled,
// get_audio_bytes_webhook_seconds and get_user_private_cloud_sync_enabled.
type settingsSource interface {
	Settings(ctx context.Context, uid string) (pushd.Settings, error)
}

// transcriptSink receives one opcode-102 item. Python sends each item to realtime app
// integrations and the developer transcript webhook concurrently.
type transcriptSink interface {
	Transcript(ctx context.Context, uid, clientKind string, item pushd.TranscriptItem) error
}

// audioSink receives one batched optional audio item for its kind.
type audioSink interface {
	Audio(ctx context.Context, uid string, item pushd.AudioItem) error
}

// finalizer runs one opcode-104 finalization at process scope, so it survives the socket.
// reply sends an optional opcode-201 result; it fails quietly once the socket is gone.
type finalizer interface {
	Finalize(ctx context.Context, uid, clientKind string, p pushd.Process, reply func([]byte)) error
}

// speakerLearner schedules one opcode-105 request for the age gate.
type speakerLearner interface {
	Learn(ctx context.Context, uid string, sampleRate int, item pushd.SpeakerItem) error
}

// sinks are the named transcript and audio destinations of one binary.
type sinks struct {
	settings    settingsSource
	transcripts map[string]transcriptSink
	audio       map[pushd.AudioKind]audioSink
	finalizer   finalizer
	speaker     speakerLearner
	// custody commits private-cloud windows. It is nil unless PUSHD_CUSTODY=live, which
	// needs PUSHD_MODE=serve: a shadow pod never writes audio.
	custody custodian
}

// Destination labels for omi_pushd_dispatch_total.
const (
	sinkIntegrations      = "realtime_integrations"
	sinkTranscriptWebhook = "transcript_webhook"
	sinkAudioApp          = "audio_app"
	sinkAudioWebhook      = "audio_webhook"
	sinkFinalization      = "finalization"
	sinkSpeakerLearning   = "speaker_learning"
)

func audioSinkName(kind pushd.AudioKind) string {
	switch kind {
	case pushd.AudioApp:
		return sinkAudioApp
	case pushd.AudioWebhook:
		return sinkAudioWebhook
	}
	return "unknown"
}

// shadow is the one adapter of this build: it returns fixed settings and accepts every
// dispatch without egress, so the wire protocol, queues and drain run for real.
type shadow struct{ settings pushd.Settings }

func (s shadow) Settings(context.Context, string) (pushd.Settings, error) { return s.settings, nil }

func (shadow) Transcript(context.Context, string, string, pushd.TranscriptItem) error { return nil }

func (shadow) Audio(context.Context, string, pushd.AudioItem) error { return nil }

func (shadow) Finalize(context.Context, string, string, pushd.Process, func([]byte)) error {
	return nil
}

func (shadow) Learn(context.Context, string, int, pushd.SpeakerItem) error { return nil }

func shadowSinks(settings pushd.Settings) sinks {
	s := shadow{settings: settings}
	return sinks{
		settings:    s,
		transcripts: map[string]transcriptSink{sinkIntegrations: s, sinkTranscriptWebhook: s},
		audio:       map[pushd.AudioKind]audioSink{pushd.AudioApp: s, pushd.AudioWebhook: s},
		finalizer:   s,
		speaker:     s,
	}
}
