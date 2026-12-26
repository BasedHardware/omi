package main

import (
	"context"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenws"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

// A read-only preparation. Returning false leaves all resources and
// authority with the proxy. No producer may be claimed during preparation.
type batchFactory func(context.Context, string, *http.Request) (listen.Batch, bool)

func directQuery(r *http.Request) (rules.Query, bool) {
	return directQueryFor(r, "en")
}

func directQueryFor(r *http.Request, language string) (rules.Query, bool) {
	q := rules.ParseQuery(r.URL.RawQuery)
	if r.URL.Path != listenPath || rules.Admit(&q, true) != rules.AdmitEdge || q.SampleRate != 16000 || q.Language != language ||
		len(r.Header.Values("Authorization")) != 1 || !strings.HasPrefix(r.Header.Get("Authorization"), "Bearer ") ||
		r.Header.Get("Sec-WebSocket-Protocol") != "" {
		return q, false
	}
	for key := range r.Header {
		if strings.HasPrefix(strings.ToLower(key), "x-byok-") {
			return q, false
		}
	}
	params, err := url.ParseQuery(r.URL.RawQuery)
	if err != nil || params.Get("language") != language || params.Get("client_conversation_id") == "" ||
		(params.Get("source") != "omi" && params.Get("source") != "phone") {
		return q, false
	}
	for key, values := range params {
		if len(values) != 1 {
			return q, false
		}
		switch key {
		case "stt_service", "vad_gate", "language", "sample_rate", "codec", "channels", "source", "client_conversation_id", "uid",
			"include_speech_profile", "conversation_timeout", "speaker_auto_assign", "create_speakers", "audio_custody", "capture_receipts":
		default:
			return q, false
		}
	}
	return q, true
}

func (s *server) tryBatch(w http.ResponseWriter, r *http.Request, token string) bool {
	if !s.directAvailable() {
		return false
	}
	q, ok := directQuery(r)
	sub, parsed := firebaseauth.ExtractUnverifiedSubject(token)
	if !ok || !parsed || listen.Bucket(sub, "listend_direct_v1") >= s.directPercent {
		return false
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	uid, err := s.verifier.Verify(ctx, token)
	if requested := r.URL.Query().Get("uid"); err != nil || uid != sub || requested != "" && requested != uid {
		return false
	}
	decoder, err := opusdec.New(q.Codec, q.SampleRate)
	if err != nil {
		return false
	}
	defer closeQuietly(decoder)
	b, ok := s.prepareBatch(ctx, uid, r)
	if !ok || b.Producer == nil || b.Sink == nil || len(b.Opening) == 0 || !s.directAvailable() {
		return false
	}
	client, err := upgrade(w, r, "")
	if err != nil {
		return true
	}
	defer s.track("direct_batch", directBatch)()
	b.Audio = listen.EdgeAudio{Decoder: decoder, Rate: q.SampleRate, VAD: s.model.Stream()}
	lifetime, stop := context.WithCancel(r.Context())
	defer stop()
	s.observeReconnect(r.Header)
	go s.drainSession(lifetime, stop, s.directDrain)
	b.Run(lifetime, s.wall, listenws.New(client, s.wall, s.closeErrors.Inc))
	return true
}
