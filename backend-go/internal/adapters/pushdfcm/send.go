// Package pushdfcm is Python's send_notification(uid, title, body) for pushd: it flattens
// the body, reads the owner's device tokens behind the deletion fence, posts one FCM v1
// message per token the way firebase_admin's send_each does, and removes the tokens FCM
// reports as gone. README.md lists the contract and its tests.
package pushdfcm

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"
	"sync"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Tokens is the owner's FCM token store.
type Tokens interface {
	// Tokens returns get_all_tokens(uid) in Python's order. It returns
	// docstore.ErrOwnerDeleting when the owner's deletion marker forbids user work.
	Tokens(ctx context.Context, uid string) ([]string, error)
	// Remove deletes the owner's token documents holding a refused token, given with its
	// platform code. One created after freshSince survives "not registered".
	Remove(ctx context.Context, uid string, refused map[string]string, freshSince time.Time) error
}

// Outcome is the closed result of one Notify call.
type Outcome string

// Notify outcomes.
const (
	// Sent means at least one device accepted the message.
	Sent Outcome = "sent"
	// Undelivered means every device send failed.
	Undelivered Outcome = "undelivered"
	// NoTokens means the owner has no device token.
	NoTokens Outcome = "no_tokens"
	// Suppressed means the owner's deletion marker forbids user work.
	Suppressed Outcome = "suppressed"
	// TokenReadError means the tokens could not be read; Notify returns the error.
	TokenReadError Outcome = "token_read_error"
	// Aborted is firebase_admin raising out of send_each: more than 500 tokens, or a
	// response it cannot parse. Python counts no success and removes no token.
	Aborted Outcome = "aborted"
	// CleanupError means invalid tokens were found but could not be removed.
	CleanupError Outcome = "cleanup_error"
	// Cancelled means the caller's context ended first.
	Cancelled Outcome = "cancelled"
)

// Observer receives every outcome and the final platform code of each device send. Codes
// come from firebase_admin's closed set, plus "OK".
type Observer interface {
	Notification(outcome Outcome)
	Device(code string)
}

// Config locates FCM. Zero values take the defaults.
type Config struct {
	// Project is the Firebase project whose messages:send endpoint is called.
	Project string
	// Endpoint is the FCM origin, https://fcm.googleapis.com by default.
	Endpoint string
	// RequestTimeout bounds each HTTP attempt; 30 s by default.
	RequestTimeout time.Duration
}

// Sender sends Python's plain notification. It is safe for concurrent use.
type Sender struct {
	client  *http.Client
	tokens  Tokens
	clock   clock.Clock
	obs     Observer
	url     string
	timeout time.Duration
}

// maxTokens is firebase_admin's send_each limit; a larger batch raises ValueError.
const maxTokens = 500

const responseLimit = 64 << 10

// New returns a Sender. client must attach the service account's OAuth token.
func New(client *http.Client, tokens Tokens, clk clock.Clock, obs Observer, cfg Config) (*Sender, error) {
	if client == nil || tokens == nil || clk == nil || obs == nil {
		return nil, errors.New("pushdfcm: client, tokens, clock and observer are required")
	}
	if cfg.Project == "" || strings.ContainsAny(cfg.Project, "/?#") {
		return nil, errors.New("pushdfcm: a Firebase project id is required")
	}
	if cfg.Endpoint == "" {
		cfg.Endpoint = "https://fcm.googleapis.com"
	}
	if cfg.RequestTimeout <= 0 {
		cfg.RequestTimeout = 30 * time.Second
	}
	return &Sender{
		client: client, tokens: tokens, clock: clk, obs: obs, timeout: cfg.RequestTimeout,
		url: strings.TrimSuffix(cfg.Endpoint, "/") + "/v1/projects/" + cfg.Project + "/messages:send",
	}, nil
}

// Notify is send_notification(uid, title, body) with no data. Like Python it reports only
// a token read failure: a deleting owner, a failed send or a failed token cleanup is counted
// and swallowed.
func (s *Sender) Notify(ctx context.Context, uid, title, body string) error {
	outcome, err := s.notify(ctx, uid, title, body)
	s.obs.Notification(outcome)
	return err
}

func (s *Sender) notify(ctx context.Context, uid, title, body string) (Outcome, error) {
	body = PlainText(body)
	tokens, err := s.tokens.Tokens(ctx, uid)
	switch {
	case ctx.Err() != nil:
		return Cancelled, ctx.Err()
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return Suppressed, nil
	case err != nil:
		return TokenReadError, err
	case len(tokens) == 0:
		return NoTokens, nil
	case len(tokens) > maxTokens:
		return Aborted, nil
	}
	results, err := s.sendEach(ctx, uid, title, body, tokens)
	if err != nil {
		return Cancelled, err
	}
	invalid := map[string]string{}
	succeeded, aborted := 0, false
	for i, r := range results {
		s.obs.Device(r.code)
		switch {
		case r.abort:
			aborted = true
		case r.code == codeOK:
			succeeded++
		case permanentFailure(r.code):
			invalid[tokens[i]] = r.code
		}
	}
	if aborted {
		return Aborted, nil
	}
	// Python logs a failed remove_bulk_tokens and returns 0; the caller sees no error.
	if len(invalid) > 0 && !s.removed(ctx, uid, invalid) {
		return CleanupError, nil
	}
	if succeeded == 0 {
		return Undelivered, nil
	}
	return Sent, nil
}

// removed reports whether the invalid tokens were deleted. Python's failure is logged, not
// raised, so it becomes an outcome rather than an error.
func (s *Sender) removed(ctx context.Context, uid string, invalid map[string]string) bool {
	return s.tokens.Remove(ctx, uid, invalid, s.clock.Now().Add(-freshTokenGrace)) == nil
}

// sendEach posts every message concurrently, as send_each's thread pool does.
func (s *Sender) sendEach(ctx context.Context, uid, title, body string, tokens []string) ([]result, error) {
	key := tag(uid, title, body)
	results := make([]result, len(tokens))
	var wg sync.WaitGroup
	payloads := make([][]byte, len(tokens))
	for i, token := range tokens {
		payload, err := json.Marshal(newMessage(token, key, title, body))
		if err != nil {
			return nil, err
		}
		payloads[i] = payload
	}
	for i, payload := range payloads {
		wg.Go(func() { results[i] = s.sendOne(ctx, payload) })
	}
	wg.Wait()
	return results, ctx.Err()
}

// result is one device send: firebase_admin's exception code, or "OK". abort marks a
// response firebase_admin's error parser raises on, which fails the whole send_each; its
// code is "ABORTED_PARSE" for the device metric.
type result struct {
	code  string
	abort bool
}

// sendOne is one firebase_admin HTTP call under its urllib3 Retry: four retries of a 500 or
// 503 (or a 413, 429 or 503 carrying Retry-After), one retry of a transport failure, and a
// backoff of 0, 1, 2 then 4 s unless Retry-After names a positive delay.
func (s *Sender) sendOne(ctx context.Context, payload []byte) result {
	statusRetries, transportRetried, consecutive := 0, false, 0
	for {
		status, header, body, err := s.post(ctx, payload)
		if ctx.Err() != nil {
			return result{code: "CANCELLED"}
		}
		var delay time.Duration
		switch {
		case err != nil && !transportRetried:
			transportRetried = true
		case err != nil:
			return result{code: transportCode(err)}
		case statusRetries < 4 && retryable(status, header):
			statusRetries++
			delay = retryAfter(header.Get("Retry-After"), s.clock.Now())
		default:
			return classify(status, body)
		}
		consecutive++
		if delay <= 0 {
			delay = backoff(consecutive)
		}
		if delay > 0 {
			select {
			case <-s.clock.After(delay):
			case <-ctx.Done():
				return result{code: "CANCELLED"}
			}
		}
	}
}

func (s *Sender) post(ctx context.Context, payload []byte) (int, http.Header, []byte, error) {
	ctx, cancel := context.WithTimeout(ctx, s.timeout)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, s.url, bytes.NewReader(payload))
	if err != nil {
		return 0, nil, nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-GOOG-API-FORMAT-VERSION", "2")
	req.Header.Set("X-FIREBASE-CLIENT", "omi-pushd")
	resp, err := s.client.Do(req)
	if err != nil {
		return 0, nil, nil, err
	}
	// requests reads the whole body before returning; a failed read is a transport failure.
	body, readErr := io.ReadAll(io.LimitReader(resp.Body, responseLimit+1))
	closeErr := resp.Body.Close()
	if readErr != nil {
		return 0, nil, nil, readErr
	}
	if closeErr != nil && len(body) <= responseLimit {
		return 0, nil, nil, closeErr
	}
	return resp.StatusCode, resp.Header, body, nil
}

// retryable is urllib3's Retry.is_retry for firebase_admin's status_forcelist [500, 503].
func retryable(status int, header http.Header) bool {
	if status == http.StatusInternalServerError || status == http.StatusServiceUnavailable {
		return true
	}
	_, has := header["Retry-After"]
	return has && (status == http.StatusRequestEntityTooLarge || status == http.StatusTooManyRequests)
}

// backoff is urllib3's get_backoff_time with backoff_factor 0.5: nothing after the first
// error, then 0.5·2^(n−1) s, at most 120 s.
func backoff(consecutive int) time.Duration {
	if consecutive <= 1 {
		return 0
	}
	return min(time.Duration(500<<(consecutive-1))*time.Millisecond, 120*time.Second)
}

// retryAfter is urllib3's parse_retry_after: whole seconds or an HTTP date, never negative,
// at most six hours. An unparseable value falls back to the backoff.
func retryAfter(value string, now time.Time) time.Duration {
	value = strings.TrimSpace(value)
	if value == "" {
		return 0
	}
	var delay time.Duration
	if strings.Trim(value, "0123456789") == "" {
		seconds := 0
		for _, r := range value {
			seconds = min(seconds*10+int(r-'0'), 21600)
		}
		delay = time.Duration(seconds) * time.Second
	} else if at, err := http.ParseTime(value); err == nil {
		delay = at.Sub(now)
	}
	return min(max(delay, 0), 6*time.Hour)
}

// transportCode is firebase_admin's handle_requests_error for a request with no response.
func transportCode(err error) string {
	if errors.Is(err, context.DeadlineExceeded) {
		return "DEADLINE_EXCEEDED"
	}
	return "UNAVAILABLE"
}

const (
	codeOK = "OK"
	// codeAbortedParse labels a response firebase_admin's parser raises on.
	codeAbortedParse = "ABORTED_PARSE"
)

// permanentFailure is Python's PERMANENT_FAILURE_CODES. Only NOT_FOUND can occur:
// firebase_admin reports UNREGISTERED as an UnregisteredError, whose code is NOT_FOUND.
func permanentFailure(code string) bool {
	return notRegistered(code) || code == "INVALID_REGISTRATION_TOKEN"
}

func notRegistered(code string) bool {
	return code == "UNREGISTERED" || code == "NOT_FOUND"
}

// canonical is firebase_admin's _ERROR_CODE_TO_EXCEPTION_TYPE: any other code is UNKNOWN.
func canonical(code string) string {
	switch code {
	case "INVALID_ARGUMENT", "FAILED_PRECONDITION", "OUT_OF_RANGE", "UNAUTHENTICATED", "PERMISSION_DENIED",
		"NOT_FOUND", "ABORTED", "ALREADY_EXISTS", "CONFLICT", "RESOURCE_EXHAUSTED", "CANCELLED", "DATA_LOSS",
		"UNKNOWN", "INTERNAL", "UNAVAILABLE", "DEADLINE_EXCEEDED":
		return code
	}
	return "UNKNOWN"
}

// httpCode is firebase_admin's _HTTP_STATUS_TO_ERROR_CODE.
func httpCode(status int) string {
	switch status {
	case 400:
		return "INVALID_ARGUMENT"
	case 401:
		return "UNAUTHENTICATED"
	case 403:
		return "PERMISSION_DENIED"
	case 404:
		return "NOT_FOUND"
	case 409:
		return "CONFLICT"
	case 412:
		return "FAILED_PRECONDITION"
	case 429:
		return "RESOURCE_EXHAUSTED"
	case 500:
		return "INTERNAL"
	case 503:
		return "UNAVAILABLE"
	}
	return "UNKNOWN"
}

// fcmBase is _MessagingService.FCM_ERROR_TYPES, as the code of each exception's base type.
func fcmBase(errorCode string) string {
	switch errorCode {
	case "APNS_AUTH_ERROR", "THIRD_PARTY_AUTH_ERROR":
		return "UNAUTHENTICATED"
	case "QUOTA_EXCEEDED":
		return "RESOURCE_EXHAUSTED"
	case "SENDER_ID_MISMATCH":
		return "PERMISSION_DENIED"
	case "UNREGISTERED":
		return "NOT_FOUND"
	}
	return ""
}

const fcmErrorType = "type.googleapis.com/google.firebase.fcm.v1.FcmError"

// classify is what firebase_admin makes of a final response: success when requests does
// not raise and the body is JSON, else the exception handle_platform_error_from_requests
// builds. A body over the read limit is treated as unparseable.
func classify(status int, body []byte) result {
	if len(body) > responseLimit {
		return result{code: "UNKNOWN"}
	}
	if status < http.StatusBadRequest {
		if json.Valid(body) {
			return result{code: codeOK}
		}
		return result{code: "UNKNOWN"}
	}
	if !utf8.Valid(body) {
		return result{code: codeAbortedParse, abort: true}
	}
	errorDict, abort := platformError(body)
	if abort {
		return result{code: codeAbortedParse, abort: true}
	}
	if fcm, abort := fcmCode(errorDict); abort {
		return result{code: codeAbortedParse, abort: true}
	} else if fcm != "" {
		return result{code: fcm}
	}
	// handle_requests_error: a falsy status falls back to the HTTP status; an unhashable one
	// raises in the exception-type lookup.
	var code string
	switch v := errorDict["status"].(type) {
	case string:
		code = v
	case []any:
		if len(v) > 0 {
			return result{code: codeAbortedParse, abort: true}
		}
	case map[string]any:
		if len(v) > 0 {
			return result{code: codeAbortedParse, abort: true}
		}
	default:
		if truthy(v) {
			code = "UNKNOWN"
		}
	}
	if code == "" {
		code = httpCode(status)
	}
	code = canonical(code)
	return result{code: code}
}

// platformError is _parse_platform_error's data.get('error', {}). A present error that is
// not an object raises AttributeError in Python, which aborts send_each.
func platformError(body []byte) (map[string]any, bool) {
	var data any
	if json.Unmarshal(body, &data) != nil {
		return map[string]any{}, false
	}
	object, ok := data.(map[string]any)
	if !ok {
		return map[string]any{}, false
	}
	raw, present := object["error"]
	if !present {
		return map[string]any{}, false
	}
	errorDict, ok := raw.(map[string]any)
	return errorDict, !ok
}

// fcmCode is _build_fcm_error: the errorCode of the first FcmError detail. Shapes Python
// cannot iterate or hash abort.
func fcmCode(errorDict map[string]any) (string, bool) {
	if len(errorDict) == 0 {
		return "", false
	}
	raw, present := errorDict["details"]
	if !present {
		return "", false
	}
	var details []any
	switch v := raw.(type) {
	case []any:
		details = v
	case string:
		if v != "" {
			return "", true
		}
	case map[string]any:
		if len(v) != 0 {
			return "", true
		}
	default:
		return "", true
	}
	for _, d := range details {
		detail, ok := d.(map[string]any)
		if !ok {
			return "", true
		}
		if detail["@type"] != fcmErrorType {
			continue
		}
		switch code := detail["errorCode"].(type) {
		case string:
			return fcmBase(code), false
		case []any, map[string]any:
			return "", true
		default:
			return "", false
		}
	}
	return "", false
}

func truthy(v any) bool {
	switch v := v.(type) {
	case nil:
		return false
	case bool:
		return v
	case float64:
		return v != 0
	}
	return true
}
