package devwebhook

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/url"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

const responseLimit = 64 << 10

var errSourceUnavailable = errors.New("devwebhook: source unavailable")

type delivery struct {
	recording   string
	hook        Webhook
	uid         string
	target      string
	body        []byte
	contentType string
	readMessage bool
}

type response struct {
	status  int
	message string
}

// errUnsafeTarget is Python's UnsafeWebhookURLError/ValueError from safe_request_targets:
// the stored URL is malformed or not public. Python answers it with a synthetic 400 and no
// network call or retry.
var errUnsafeTarget = errors.New("devwebhook: target is not a public http(s) URL")

// post is _post_dev_webhook: one Idempotency-Key for every attempt, a retry after each
// delay in the schedule unless the response was 2xx or a deterministic 4xx, then a dead
// letter for the final failure. A context end returns at once and records nothing.
func (w *Webhooks) post(ctx context.Context, d delivery) (response, error) {
	key, err := uuid4()
	if err != nil {
		return response{}, err
	}
	var last response
	var lastErr error
	for attempt := 0; attempt <= len(w.delays); attempt++ {
		resp, err := w.attempt(ctx, d, key)
		switch {
		case ctx.Err() != nil:
			return response{}, ctx.Err()
		case errors.Is(err, errSourceUnavailable) || !w.source(ctx, d.uid, d.hook, d.recording):
			return response{}, errSourceUnavailable
		case errors.Is(err, errUnsafeTarget):
			last, lastErr = response{status: http.StatusBadRequest}, nil
			w.obs.Attempt(d.hook, "unsafe")
		case err != nil:
			last, lastErr = response{}, err
			w.obs.Attempt(d.hook, "transport")
		default:
			last, lastErr = resp, nil
			w.obs.Attempt(d.hook, strconv.Itoa(resp.status/100)+"xx")
		}
		if lastErr == nil && (success(last.status) || deterministic(last.status)) {
			break
		}
		if attempt < len(w.delays) {
			select {
			case <-w.clock.After(w.delays[attempt]):
			case <-ctx.Done():
				return response{}, ctx.Err()
			}
		}
	}
	if lastErr == nil && success(last.status) {
		return last, nil
	}
	status, cause := last.status, "HTTP "+strconv.Itoa(last.status)
	if lastErr != nil {
		status, cause = 0, exceptionName(lastErr)
	}
	w.deadLetter(ctx, d, key, status, cause)
	return last, lastErr
}

// deterministic is _is_deterministic_rejection: a 4xx other than 408 and 429.
func deterministic(status int) bool {
	return status >= 400 && status < 500 && status != http.StatusRequestTimeout && status != http.StatusTooManyRequests
}

func (w *Webhooks) attempt(ctx context.Context, d delivery, key string) (response, error) {
	u, err := url.Parse(d.target)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Hostname() == "" || u.Opaque != "" {
		return response{}, errUnsafeTarget
	}
	u.Fragment, u.RawFragment = "", ""
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, u.String(), bytes.NewReader(d.body))
	if err != nil {
		return response{}, errUnsafeTarget
	}
	req.Header.Set("Content-Type", d.contentType)
	req.Header.Set("Idempotency-Key", key)
	select {
	case w.slots <- struct{}{}:
	case <-ctx.Done():
		return response{}, ctx.Err()
	}
	defer func() { <-w.slots }()
	if !w.source(ctx, d.uid, d.hook, d.recording) {
		return response{}, errSourceUnavailable
	}
	resp, err := w.client.Do(req)
	// Python resolves the host in safe_request_targets and turns any socket.gaierror into
	// UnsafeWebhookURLError (utils/http_client.py), which is a synthetic 400 with no retry.
	var dnsErr *net.DNSError
	if errors.Is(err, safehttp.ErrUnsafeAddress) || errors.As(err, &dnsErr) {
		return response{}, errUnsafeTarget
	}
	if err != nil {
		return response{}, err
	}
	// httpx reads a non-streamed body before returning and raises when that read fails, so a
	// truncated or timed-out body is a transport failure that the retry loop sees. A body over
	// the limit is not a failure: it is only not read past the limit.
	data, readErr := io.ReadAll(io.LimitReader(resp.Body, responseLimit+1))
	closeErr := resp.Body.Close()
	if readErr != nil {
		return response{}, readErr
	}
	out := response{status: resp.StatusCode}
	if d.readMessage && resp.StatusCode == http.StatusOK && closeErr == nil && len(data) <= responseLimit {
		out.message = parseMessage(data)
	}
	return out, nil
}

// parseMessage reads the string `message` of a JSON object body, as Python's
// response.json().get('message') does; anything else, including a non-string message, is
// no message.
func parseMessage(data []byte) string {
	var payload map[string]json.RawMessage
	if json.Unmarshal(data, &payload) != nil {
		return ""
	}
	var message string
	if json.Unmarshal(payload["message"], &message) != nil {
		return ""
	}
	return message
}

// exceptionName is the httpx exception class Python records for a failed attempt
// (`type(e).__name__`), from a closed set.
func exceptionName(err error) string {
	opErr, isOp := errors.AsType[*net.OpError](err)
	isDial := isOp && opErr.Op == "dial"
	netErr, isNet := errors.AsType[net.Error](err)
	timeout := isNet && netErr.Timeout()
	switch {
	case isDial && timeout:
		return "ConnectTimeout"
	case isDial:
		return "ConnectError"
	case timeout:
		return "ReadTimeout"
	}
	return "RemoteProtocolError"
}

// uuid4 is str(uuid.uuid4()).
func uuid4() (string, error) {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	b[6] = b[6]&0x0f | 0x40
	b[8] = b[8]&0x3f | 0x80
	h := hex.EncodeToString(b[:])
	return h[0:8] + "-" + h[8:12] + "-" + h[12:16] + "-" + h[16:20] + "-" + h[20:], nil
}
