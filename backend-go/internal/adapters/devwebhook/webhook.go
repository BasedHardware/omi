// Package devwebhook delivers a listen session's realtime transcript and audio bytes to the
// user's developer webhooks, as backend/utils/webhooks.py realtime_transcript_webhook and
// send_audio_bytes_developer_webhook do: settings read from Redis per delivery, a 1/5/30 s
// retry schedule with no retry on deterministic 4xx, a per-target circuit breaker, Redis
// health with auto-disable at 100 failures, and a Redis dead-letter list.
package devwebhook

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/webhookkeys"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Webhook is the developer webhook type, as WebhookType's wire value. The set is closed.
type Webhook string

// The realtime webhooks this adapter delivers.
const (
	RealtimeTranscript Webhook = "realtime_transcript"
	AudioBytes         Webhook = "audio_bytes"
)

func (w Webhook) pythonName() string {
	switch w {
	case RealtimeTranscript:
		return "realtime_transcript_webhook"
	case AudioBytes:
		return "send_audio_bytes_developer_webhook"
	}
	return "unknown"
}

// Outcome is how one delivery ended. The set is closed.
type Outcome string

// Delivery outcomes.
const (
	// NotConfigured: the webhook is toggled off or has no URL. Nothing was sent.
	NotConfigured Outcome = "not_configured"
	// InvalidInput: the uid, sample rate, URL or payload failed Python's checks. Nothing was sent.
	InvalidInput Outcome = "invalid_input"
	// BreakerOpen: the target's circuit breaker refused the delivery. Nothing was sent.
	BreakerOpen Outcome = "breaker_open"
	// Delivered: every request got a 2xx.
	Delivered Outcome = "delivered"
	// Rejected: the final attempt got a non-2xx status, or the target was not public.
	Rejected Outcome = "rejected"
	// Failed: the final attempt got no response.
	Failed Outcome = "failed"
	// Cancelled: the caller's context ended; no health or dead-letter record is written,
	// as Python's CancelledError skips them.
	Cancelled Outcome = "cancelled"
)

// Observer receives one outcome per delivery and one result per HTTP attempt. Labels come
// only from the closed sets here: no uid, URL or remote text.
type Observer interface {
	Delivery(w Webhook, o Outcome)
	Attempt(w Webhook, result string)
}

// Notifier sends the user a push notification (Python's send_notification). Delivery never
// waits on its outcome beyond the call.
type Notifier interface {
	Notify(ctx context.Context, uid, title, body string) error
}

// Config tunes the adapter. Zero values take Python's.
type Config struct {
	// RetryDelays is DEV_WEBHOOK_RETRY_DELAYS: (1, 5, 30) seconds.
	RetryDelays []time.Duration
	// ConnectTimeout and ResponseTimeout are the pinned delivery client's httpx.Timeout(30,
	// connect=2).
	ConnectTimeout  time.Duration
	ResponseTimeout time.Duration
	// Concurrency is get_webhook_semaphore's 64 requests in flight per process.
	Concurrency int
}

// Webhooks delivers developer webhooks. It is safe for concurrent use.
type Webhooks struct {
	redis    *redisx.Client
	client   *http.Client
	clock    clock.Clock
	breakers *safehttp.Breakers
	notify   Notifier
	obs      Observer
	delays   []time.Duration
	slots    chan struct{}
	locks    uidLocks
}

// New returns an adapter that dials only public addresses.
func New(redis *redisx.Client, c clock.Clock, notify Notifier, obs Observer, cfg Config) (*Webhooks, error) {
	if cfg.ConnectTimeout <= 0 {
		cfg.ConnectTimeout = 2 * time.Second
	}
	transport := &http.Transport{
		DialContext:       safehttp.PublicDial(&net.Resolver{}, &net.Dialer{Timeout: cfg.ConnectTimeout}),
		ForceAttemptHTTP2: true,
		MaxIdleConns:      64,
		IdleConnTimeout:   30 * time.Second,
	}
	return newWithTransport(redis, c, notify, obs, cfg, transport)
}

const liveMaxRetryDelay = 250 * time.Millisecond

func newWithTransport(redis *redisx.Client, c clock.Clock, notify Notifier, obs Observer, cfg Config, rt http.RoundTripper) (*Webhooks, error) {
	if redis == nil || c == nil || notify == nil || obs == nil {
		return nil, errors.New("devwebhook: redis, clock, notifier and observer are required")
	}
	if cfg.RetryDelays == nil {
		cfg.RetryDelays = []time.Duration{time.Second, 5 * time.Second, 30 * time.Second}
	}
	var delays []time.Duration
	if len(cfg.RetryDelays) > 0 {
		delays = []time.Duration{min(cfg.RetryDelays[0], liveMaxRetryDelay)}
	}
	if cfg.ResponseTimeout <= 0 {
		cfg.ResponseTimeout = 30 * time.Second
	}
	if cfg.Concurrency <= 0 {
		cfg.Concurrency = 64
	}
	client := &http.Client{
		Transport: rt,
		// Python bounds connect, write and read separately (2 s, 30 s, 30 s); one outer bound
		// covers a request body and response of this size.
		Timeout:       cfg.ResponseTimeout,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	return &Webhooks{
		redis: redis, client: client, clock: c, breakers: safehttp.NewBreakers(c), notify: notify, obs: obs,
		delays: delays, slots: make(chan struct{}, cfg.Concurrency), locks: uidLocks{held: map[string]*uidLock{}},
	}, nil
}

// Close releases idle connections.
func (w *Webhooks) Close() { w.client.CloseIdleConnections() }

// Transcript is realtime_transcript_webhook for one queued item.
func (w *Webhooks) Transcript(ctx context.Context, uid, _ string, item pushd.TranscriptItem) error {
	target, outcome, err := w.target(ctx, uid, RealtimeTranscript)
	if err != nil || outcome != "" {
		w.obs.Delivery(RealtimeTranscript, cmpOutcome(outcome, Failed))
		return err
	}
	body, err := transcriptBody(item.Segments, uid)
	if err != nil {
		w.obs.Delivery(RealtimeTranscript, InvalidInput)
		return err
	}
	target = withQuery(target, safehttp.QueryParam{Name: "uid", Value: uid})
	if !w.breakers.Allow(target) {
		w.obs.Delivery(RealtimeTranscript, BreakerOpen)
		return nil
	}
	resp, err := w.post(ctx, delivery{hook: RealtimeTranscript, uid: uid, target: target, body: body,
		contentType: "application/json", readMessage: true})
	return w.settle(ctx, RealtimeTranscript, uid, target, resp, err)
}

// Audio is send_audio_bytes_developer_webhook for one batched webhook item: one request per
// second of audio, serialized per uid, stopping at the first non-2xx.
func (w *Webhooks) Audio(ctx context.Context, uid string, item pushd.AudioItem) error {
	if len(item.Data) == 0 {
		return nil
	}
	if !validUID(uid) || !validSampleRate(item.SampleRate) {
		w.obs.Delivery(AudioBytes, InvalidInput)
		return nil
	}
	target, outcome, err := w.target(ctx, uid, AudioBytes)
	if err != nil || outcome != "" {
		w.obs.Delivery(AudioBytes, cmpOutcome(outcome, Failed))
		return err
	}
	if !validAudioURL(target) {
		w.obs.Delivery(AudioBytes, InvalidInput)
		return nil
	}
	target = withQuery(target, safehttp.QueryParam{Name: "sample_rate", Value: strconv.Itoa(item.SampleRate)},
		safehttp.QueryParam{Name: "uid", Value: uid})
	if !w.breakers.Allow(target) {
		w.obs.Delivery(AudioBytes, BreakerOpen)
		return nil
	}
	unlock, err := w.locks.lock(ctx, uid)
	if err != nil {
		w.breakers.Release(target)
		w.obs.Delivery(AudioBytes, Cancelled)
		return err
	}
	defer unlock()
	return w.sendAudioChunks(ctx, uid, target, item)
}

func (w *Webhooks) sendAudioChunks(ctx context.Context, uid, target string, item pushd.AudioItem) error {
	chunk := max(item.SampleRate, 1) * 2
	hadFailure := false
	anySucceeded := false
	for start := 0; start < len(item.Data); start += chunk {
		if start > 0 && !w.breakers.Allow(target) {
			w.obs.Delivery(AudioBytes, BreakerOpen)
			hadFailure = true
			break
		}
		resp, err := w.post(ctx, delivery{hook: AudioBytes, uid: uid, target: target,
			body: item.Data[start:min(start+chunk, len(item.Data))], contentType: "application/octet-stream"})
		if ctx.Err() != nil {
			w.breakers.Release(target)
			w.obs.Delivery(AudioBytes, Cancelled)
			return ctx.Err()
		}
		if err != nil {
			return w.settle(ctx, AudioBytes, uid, target, resp, err)
		}
		if !success(resp.status) {
			hadFailure = true
			w.breakers.Failure(target)
			w.obs.Delivery(AudioBytes, Rejected)
			if w.recordFailure(ctx, uid, AudioBytes, resp.status, "HTTP "+strconv.Itoa(resp.status)) {
				return w.disable(ctx, uid, AudioBytes)
			}
			continue
		}
		anySucceeded = true
	}
	if anySucceeded {
		w.breakers.Success(target)
	}
	if !hadFailure {
		w.recordSuccess(ctx, uid, AudioBytes)
		w.obs.Delivery(AudioBytes, Delivered)
	}
	return nil
}

// target reads the webhook's toggle and stored setting from Redis. A non-empty outcome means
// there is nothing to send.
func (w *Webhooks) target(ctx context.Context, uid string, hook Webhook) (string, Outcome, error) {
	status, ok, err := w.redis.Get(ctx, webhookStatusKey(uid, hook))
	if err != nil {
		return "", "", err
	}
	if !ok || status != "true" {
		return "", NotConfigured, nil
	}
	setting, _, err := w.redis.Get(ctx, webhookSettingKey(uid, hook))
	if err != nil {
		return "", "", err
	}
	if hook == AudioBytes {
		// webhook_url_from_setting: audio_bytes stores "<url>,<seconds>".
		setting, _, _ = strings.Cut(setting, ",")
		setting = strings.TrimSpace(setting)
	}
	if setting == "" {
		return "", NotConfigured, nil
	}
	return setting, "", nil
}

// Python formats a (str, Enum) member as "WebhookType.<name>" in settings keys.
// Health and DLQ keys keep using the wire value.
func webhookStatusKey(uid string, hook Webhook) string {
	return webhookkeys.EnumStatusKey(uid, webhookkeys.Kind(hook))
}

func webhookSettingKey(uid string, hook Webhook) string {
	return webhookkeys.EnumSettingKey(uid, webhookkeys.Kind(hook))
}

// settle applies Python's post-delivery bookkeeping: breaker, Redis health, auto-disable and
// the `message` notification. A cancelled delivery records nothing.
func (w *Webhooks) settle(ctx context.Context, hook Webhook, uid, target string, resp response, err error) error {
	if ctx.Err() != nil {
		w.breakers.Release(target)
		w.obs.Delivery(hook, Cancelled)
		return ctx.Err()
	}
	if err == nil && success(resp.status) {
		w.breakers.Success(target)
		w.recordSuccess(ctx, uid, hook)
		w.obs.Delivery(hook, Delivered)
		length := utf8.RuneCountInString(resp.message)
		if message := resp.message; resp.status == http.StatusOK && isHTTPS(target) && length > 5 && length <= 240 {
			// Python swallows a failed `message` notification.
			if notifyErr := w.notify.Notify(ctx, uid, "Webhook says", message); notifyErr != nil {
				w.obs.Attempt(hook, "notify_error")
			}
		}
		return nil
	}
	w.breakers.Failure(target)
	status, cause := resp.status, "HTTP "+strconv.Itoa(resp.status)
	outcome := Rejected
	if err != nil {
		status, cause, outcome = 0, exceptionName(err), Failed
	}
	w.obs.Delivery(hook, outcome)
	if w.recordFailure(ctx, uid, hook, status, cause) {
		return w.disable(ctx, uid, hook)
	}
	return nil
}

// isHTTPS reports whether a reply from target may reach the user as a notification.
func isHTTPS(target string) bool {
	u, err := url.Parse(target)
	return err == nil && strings.EqualFold(u.Scheme, "https")
}

func success(status int) bool { return status >= 200 && status < 300 }

func cmpOutcome(o, fallback Outcome) Outcome {
	if o == "" {
		return fallback
	}
	return o
}

// withQuery is _append_query_params on a whole URL; the fragment is kept, as urlunsplit does.
func withQuery(target string, params ...safehttp.QueryParam) string {
	base, fragment, hasFragment := strings.Cut(target, "#")
	base, query, _ := strings.Cut(base, "?")
	out := base + "?" + safehttp.AppendQueryParams(query, params...)
	if hasFragment {
		out += "#" + fragment
	}
	return out
}

var (
	uidPattern        = regexp.MustCompile(`^[A-Za-z0-9_-]{1,128}$`)
	sampleRatePattern = regexp.MustCompile(`^[1-9][0-9]{2,5}$`)
	audioURLPattern   = regexp.MustCompile(`(?i)^https?://` +
		`(?:(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}|localhost|[0-9]{1,3}(?:\.[0-9]{1,3}){3}|\[[0-9a-fA-F:.]+\])` +
		`(?::[0-9]{1,5})?(?:[/?#]\S*)?$`)
)

// validUID and validSampleRate are _is_valid_audio_bytes_payload_fields.
func validUID(uid string) bool { return uidPattern.MatchString(uid) }

func validSampleRate(rate int) bool {
	return sampleRatePattern.MatchString(strconv.Itoa(rate)) && rate >= 1000 && rate <= 192000
}

// validAudioURL is _is_valid_audio_bytes_webhook_url.
func validAudioURL(target string) bool {
	return audioURLPattern.MatchString(strings.TrimSpace(target))
}

// uidLocks serializes audio deliveries per uid, as _audio_bytes_send_locks does, and frees
// an entry once nobody holds or waits for it.
type uidLocks struct {
	mu   sync.Mutex
	held map[string]*uidLock
}

type uidLock struct {
	ch   chan struct{}
	refs int
}

func (l *uidLocks) lock(ctx context.Context, uid string) (func(), error) {
	l.mu.Lock()
	entry, ok := l.held[uid]
	if !ok {
		entry = &uidLock{ch: make(chan struct{}, 1)}
		l.held[uid] = entry
	}
	entry.refs++
	l.mu.Unlock()
	release := func() {
		l.mu.Lock()
		defer l.mu.Unlock()
		entry.refs--
		if entry.refs == 0 {
			delete(l.held, uid)
		}
	}
	select {
	case entry.ch <- struct{}{}:
		return func() { <-entry.ch; release() }, nil
	case <-ctx.Done():
		release()
		return nil, ctx.Err()
	}
}
