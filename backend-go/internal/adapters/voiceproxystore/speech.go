package voiceproxystore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Speech shares Python's rolling minute and local-midnight limits.
type Speech struct {
	prefs     *VoicePrefs
	redis     *redisx.Client
	clock     clock.Clock
	legacy    bool
	key       string
	transport http.RoundTripper
	slots     chan struct{}
}

// NewSpeech uses only the selected provider's server key.
func NewSpeech(prefs *VoicePrefs, redis *redisx.Client, c clock.Clock, legacy bool, key string, transport http.RoundTripper) *Speech {
	return &Speech{prefs: prefs, redis: redis, clock: c, legacy: legacy, key: key, transport: transport, slots: make(chan struct{}, 32)}
}

const speechLimit = `
local now = tonumber(ARGV[1])
local chars = tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE',KEYS[1],0,now-60000)
if redis.call('ZCARD',KEYS[1]) >= 20 then return 1 end
if tonumber(redis.call('GET',KEYS[2]) or '0') + chars > 50000 then return 2 end
redis.call('ZADD',KEYS[1],now,now .. ':' .. math.random())
redis.call('PEXPIRE',KEYS[1],60000)
if redis.call('INCRBY',KEYS[2],chars)==chars then redis.call('EXPIRE',KEYS[2],ARGV[3]) end
return 0`

// Admit counts instructions too, even if the server key is missing.
func (s *Speech) Admit(ctx context.Context, c apix.Call, chars int) (int, error) {
	var fields map[string]any
	err := s.prefs.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error { _, e := tx.Get(nil, &fields); return e })
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return 0, err
	}
	zone, ok := fields["time_zone"].(string)
	loc, loadErr := time.LoadLocation(zone)
	if !ok || loadErr != nil || zone == "Local" {
		loc = time.UTC
	}
	now := s.clock.Now().In(loc)
	// Python subtracts two wall-clock values with the same tzinfo across DST.
	ttl := max(1, 86400-now.Hour()*3600-now.Minute()*60-now.Second())
	if now.Nanosecond() > 0 {
		ttl = max(1, ttl-1)
	}
	if err = c.Err(); err != nil {
		return 0, err
	}
	v, err := s.redis.Do(ctx, "EVAL", speechLimit, "2", "tts:burst:"+c.Tenant(), "tts:chars:"+c.Tenant()+":"+now.Format("20060102"), strconv.FormatInt(now.UnixMilli(), 10), strconv.Itoa(chars), strconv.Itoa(ttl))
	return int(v.Int), err
}

func (s *Speech) request(ctx context.Context, r voiceproxy.SpeechRequest) (*http.Request, error) {
	url := "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash-lite-tts:streamGenerateContent?alt=sse"
	header, key := "x-goog-api-key", s.key
	type obj = map[string]any
	var body obj
	if s.legacy {
		url = "https://api.openai.com/v1/audio/speech"
		header, key = "Authorization", "Bearer "+s.key
		body = obj{"model": "gpt-4o-mini-tts", "input": r.Text, "voice": r.Voice, "response_format": "mp3"}
		if r.Style != "" {
			body["instructions"] = r.Style
		}
	} else {
		if r.Style == "" {
			r.Style = "Clear, friendly, neutral assistant voice at a natural conversational pace; no dramatic emphasis."
		}
		part := obj{"text": r.Text, "speech_metadata": obj{"style": r.Style}}
		body = obj{"contents": []obj{{"role": "user", "parts": []obj{part}}}, "generationConfig": obj{"responseModalities": []string{"AUDIO"}, "speechConfig": obj{"voiceConfig": obj{"voice": r.Voice}}}}
	}
	data, err := json.Marshal(body)
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, url, bytes.NewReader(data))
	if err != nil {
		return nil, err
	}
	req.Close = true
	req.Header.Set(header, key)
	req.Header.Set("Content-Type", "application/json")
	return req, nil
}

// Open makes one attempt and primes a stream before committing the HTTP status.
func (s *Speech) Open(ctx context.Context, c apix.Call, r voiceproxy.SpeechRequest) (voiceproxy.Audio, int) {
	var empty voiceproxy.Audio
	if s.key == "" {
		return empty, 0
	}
	timeout := 30 * time.Second
	if !s.legacy {
		select {
		case s.slots <- struct{}{}:
		case <-ctx.Done():
			return empty, 502
		}
		timeout = 60 * time.Second
	}
	upstream, cancel := context.WithTimeout(ctx, timeout)
	release := func() {
		cancel()
		if !s.legacy {
			<-s.slots
		}
	}
	req, err := s.request(upstream, r)
	if err != nil || c.Err() != nil {
		release()
		return empty, 502
	}
	client := http.Client{Transport: s.transport, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	res, err := client.Do(req)
	if err != nil {
		release()
		return empty, 502
	}
	if s.legacy || res.StatusCode >= 400 {
		defer release()

		if res.StatusCode >= 400 {
			closeRejected(res.Body)
			return empty, res.StatusCode
		}
		const limit = 32 << 20
		raw, readErr := io.ReadAll(io.LimitReader(res.Body, limit+1))
		if closeErr := res.Body.Close(); closeErr != nil || readErr != nil || len(raw) > limit {
			return empty, 502
		}
		return voiceproxy.Audio{Bytes: raw}, 200
	}
	return openMP3(upstream, res.Body, release)
}

// A failed response already has its authoritative upstream status.
func closeRejected(body io.Closer) {
	if err := body.Close(); err != nil {
		return
	}
}
