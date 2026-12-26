package pushdapps

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"

	"golang.org/x/oauth2"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

const audioEndpointPath = "/internal/pushd/realtime-audio-bytes"

// Headers that carry an audio batch's owner and sample rate; the body is the raw PCM, as
// Python's trigger_realtime_audio_bytes receives it. Neither goes in the URL, so neither
// reaches request logs.
const (
	audioUIDHeader        = "X-Pushd-Uid"
	audioSampleRateHeader = "X-Pushd-Sample-Rate"
)

// audioTimeout bounds one audio POST. backend-sync accepts the batch and runs the app
// deliveries after replying, so a healthy reply is fast.
const audioTimeout = 15 * time.Second

// AudioURL is the audio-bytes route on the same backend-sync host as the realtime
// integrations route, which PUSHD_APP_INTEGRATIONS_URL names.
func AudioURL(integrationsURL string) string {
	trimmed := strings.TrimSpace(integrationsURL)
	if base, ok := strings.CutSuffix(trimmed, endpointPath); ok {
		return base + audioEndpointPath
	}
	return trimmed
}

// Audio forwards one batched audio-bytes app item to backend-sync, which calls Python's
// trigger_realtime_audio_bytes. Python keeps the app lookup, delivery, health and breaker.
type Audio struct {
	url    string
	tokens oauth2.TokenSource
	http   *http.Client
}

// NewAudio validates configuration and mints the same dedicated OIDC token as New, for the
// backend-sync audio-bytes route.
func NewAudio(ctx context.Context, cfg Config) (*Audio, error) {
	if cfg.Timeout <= 0 {
		cfg.Timeout = audioTimeout
	}
	endpoint, tokens, timeout, transport, err := open(ctx, cfg, audioEndpointPath)
	if err != nil {
		return nil, err
	}
	return newAudioWithTransport(endpoint, tokens, timeout, transport), nil
}

func newAudioWithTransport(endpoint string, tokens oauth2.TokenSource, timeout time.Duration, transport http.RoundTripper) *Audio {
	return &Audio{url: endpoint, tokens: tokens, http: noRedirectClient(timeout, transport)}
}

// Close releases idle backend-sync connections.
func (a *Audio) Close() { a.http.CloseIdleConnections() }

// Audio makes exactly one attempt. Audio-bytes apps are best effort in Python too: anything
// but 202 accepted is an error, and the batch is dropped, never retried or redelivered.
func (a *Audio) Audio(ctx context.Context, uid string, item pushd.AudioItem) (err error) {
	if strings.TrimSpace(uid) == "" || len(uid) > 128 {
		return errors.New("pushd audio apps: invalid uid")
	}
	if item.ConversationID == "" || len(item.ConversationID) > 1500 {
		return errors.New("pushd audio apps: invalid recording")
	}
	if item.SampleRate < pushd.MinSampleRate || item.SampleRate > pushd.MaxSampleRate {
		return errors.New("pushd audio apps: invalid sample rate")
	}
	if len(item.Data) == 0 || len(item.Data) > maxRequestBodyBytes {
		return errors.New("pushd audio apps: audio batch is empty or exceeds the backend-sync request limit")
	}
	token, err := a.tokens.Token()
	if err != nil {
		return errors.New("pushd audio apps: OIDC token unavailable")
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, a.url, bytes.NewReader(item.Data))
	if err != nil {
		return errors.New("pushd audio apps: request construction failed")
	}
	req.Header.Set("Authorization", "Bearer "+token.AccessToken)
	req.Header.Set("Content-Type", "application/octet-stream")
	req.Header.Set(audioUIDHeader, uid)
	req.Header.Set("X-Pushd-Conversation-Id", base64.StdEncoding.EncodeToString([]byte(item.ConversationID)))
	req.Header.Set(audioSampleRateHeader, strconv.Itoa(item.SampleRate))
	resp, err := a.http.Do(req)
	if err != nil {
		return fmt.Errorf("pushd audio apps: backend-sync request failed: %T", err)
	}
	defer func() {
		if closeErr := resp.Body.Close(); closeErr != nil && err == nil {
			err = errors.New("pushd audio apps: response body close failed")
		}
	}()
	if resp.StatusCode != http.StatusAccepted {
		return fmt.Errorf("pushd audio apps: backend-sync refused request with status %d", resp.StatusCode)
	}
	var result response
	if err := json.NewDecoder(io.LimitReader(resp.Body, 1025)).Decode(&result); err != nil {
		return errors.New("pushd audio apps: invalid backend-sync response")
	}
	if result.Outcome != "accepted" {
		return errors.New("pushd audio apps: unexpected backend-sync outcome")
	}
	return nil
}
