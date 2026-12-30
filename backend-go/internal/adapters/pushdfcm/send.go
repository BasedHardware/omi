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
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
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
	// RequestTimeout bounds each HTTP attempt; 120 s by default.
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
		cfg.RequestTimeout = 120 * time.Second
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
	body = PlainText(body)
	key := tag(uid, title, body)
	outcome, err := s.notify(ctx, uid, func(token string) any { return newMessage(token, key, title, body) })
	s.obs.Notification(outcome)
	return err
}

func (s *Sender) notify(ctx context.Context, uid string, messageFor func(string) any) (Outcome, error) {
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
	results, err := s.sendEach(ctx, messageFor, tokens)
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
func (s *Sender) sendEach(ctx context.Context, messageFor func(string) any, tokens []string) ([]result, error) {
	results := make([]result, len(tokens))
	var wg sync.WaitGroup
	payloads := make([][]byte, len(tokens))
	for i, token := range tokens {
		payload, err := json.Marshal(messageFor(token))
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

// sendOne is one firebase_admin HTTP call under its urllib3 Retry: four retries of a 500 or
// 503 (or a 413, 429 or 503 carrying Retry-After), one dial retry, one header read retry and a
// backoff of 0, 1, 2 then 4 s unless Retry-After names a positive delay.
func (s *Sender) sendOne(ctx context.Context, payload []byte) result {
	statusRetries, consecutive := 0, 0
	var dialRetried, readRetried bool
	for {
		status, header, body, err := s.post(ctx, payload)
		if ctx.Err() != nil {
			return result{code: "CANCELLED"}
		}
		var delay time.Duration
		switch {
		case err != nil && status != 0:
			// requests consumes the body after urllib3 has returned the response.
			return result{code: "UNKNOWN"}
		case err != nil && !dialRetried && dialFailure(err):
			dialRetried = true
		case err != nil && !readRetried && !dialFailure(err):
			readRetried = true
		case err != nil:
			return result{code: transportCode(err)}
		case statusRetries < 4 && retryable(status, header):
			statusRetries++
			var valid bool
			delay, valid = retryAfter(header.Get("Retry-After"), s.clock.Now())
			if !valid {
				return result{code: "UNKNOWN"}
			}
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
	req.Header.Set("X-FIREBASE-CLIENT", "fire-admin-python/6.5.0")
	resp, err := s.client.Do(req)
	if err != nil {
		return 0, nil, nil, err
	}
	body, readErr := io.ReadAll(io.LimitReader(resp.Body, responseLimit+1))
	closeErr := resp.Body.Close()
	if readErr != nil {
		return resp.StatusCode, nil, nil, readErr
	}
	if closeErr != nil && len(body) <= responseLimit {
		return resp.StatusCode, nil, nil, closeErr
	}
	return resp.StatusCode, resp.Header, body, nil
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

// classify is what firebase_admin makes of a final response: success when the response
// carries a message ID, else the exception handle_platform_error_from_requests
// builds. A body over the read limit is treated as unparseable.
func classify(status int, body []byte) result {
	if len(body) > responseLimit {
		return result{code: "UNKNOWN"}
	}
	if status < http.StatusBadRequest {
		return sendResponse(body)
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
		if pyvalue.FloatOrBool(v) {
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

// Reminder sends the task's new deadline, or cancels the alarm for an empty
// deadline. The collapse key stays the same across changes to the due time.
func (s *Sender) Reminder(ctx context.Context, uid, id, description, due string) error {
	data := map[string]string{"type": "action_item_delete", "action_item_id": id}
	if due != "" {
		data["type"] = "action_item_update"
		data["description"] = description
		data["due_at"] = due
	}
	key := tag(uid, data["type"], id)
	outcome, err := s.notify(ctx, uid, func(token string) any { return reminderMessage(token, key, data) })
	s.obs.Notification(outcome)
	return err
}
