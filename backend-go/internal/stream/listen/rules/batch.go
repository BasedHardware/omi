package rules

import (
	"slices"
	"time"
)

// BatchPolicy is server-resolved. No client query flag proves batch custody.
// This first subset of config/server_batch.py excludes language detection,
// preview promotion, BYOK, meetings, onboarding and custom transcription.
type BatchPolicy struct {
	Platform, Source, Language, Primary                               string
	Expected                                                          []string
	PrivateSync, Outbox, Pusher, Reconnect, QuietCheck                bool
	CustomSTT, BYOK, Onboarding, MultiChannel, FirstRun, LocalPreview bool
}

// Eligible reports whether to try resuming an English mobile batch recording.
// The transaction must still prove the durable owner and recording binding.
func (p BatchPolicy) Eligible() bool {
	return (p.Platform == "ios" || p.Platform == "android") && (p.Source == "omi" || p.Source == "phone") &&
		p.Language == "en" && p.Primary == "en" && slices.Equal(p.Expected, []string{"en"}) &&
		p.PrivateSync && p.Outbox && p.Pusher && p.Reconnect && p.QuietCheck &&
		!p.CustomSTT && !p.BYOK && !p.Onboarding && !p.MultiChannel && !p.FirstRun && !p.LocalPreview
}

// DisconnectDeadline mirrors listen_batch_reconnect.disconnect for a drained
// producer. A quiet or recording boundary can shorten, never extend, grace.
func DisconnectDeadline(now, dropped, quiet, boundary time.Time, grace time.Duration, terminal, hasAudio bool) time.Time {
	if terminal || !hasAudio {
		return now
	}
	end := dropped.Add(grace)
	if quiet.Before(end) {
		end = quiet
	}
	if boundary.Before(end) {
		end = boundary
	}
	if !end.After(now) {
		return now
	}
	return end
}
