// Package twilio implements the phone-calls unit's Provider and Signer ports: the three
// Twilio REST calls the unit makes, the signature Twilio puts on its callbacks, and the
// call token the client SDK presents to Twilio.
//
// It holds the account's credentials, which arrive in Config from the binary and appear in
// no log, error or metric. It never retries: whether a call may be repeated is the unit's
// decision, made on its own record of intent. A failure carries a status code and nothing
// from Twilio's message.
package twilio

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// DefaultBaseURL is Twilio's REST API.
const DefaultBaseURL = "https://api.twilio.com"

const (
	apiVersion    = "/2010-04-01"
	responseLimit = 1 << 20
	// codeAlreadyValidating is Twilio's error for a number that is verified already or is
	// being validated.
	codeAlreadyValidating = 21450
	// codeNotFound is Twilio's error for a resource that does not exist.
	codeNotFound = 20404
)

// Config is the Twilio account the unit acts for. Every field is required.
type Config struct {
	// BaseURL is the REST API's origin; DefaultBaseURL in production.
	BaseURL string
	// AccountSID and AuthToken authenticate REST calls; AuthToken also signs callbacks.
	AccountSID, AuthToken string
	// APIKeySID and APIKeySecret sign call tokens.
	APIKeySID, APIKeySecret string
	// TwiMLAppSID is the application whose voice URL is the unit's TwiML route.
	TwiMLAppSID string
	// WebhookURL is the TwiML route's public URL, the one Twilio signs.
	WebhookURL string
	// Timeout bounds one REST call.
	Timeout time.Duration
}

// Client talks to Twilio for one account. It is safe for concurrent use.
type Client struct {
	cfg  Config
	base string
	http *http.Client
	// signed are the forms of WebhookURL a signature may cover: without and with a port.
	signed [2]string
}

// New returns a client that sends through transport. The binary passes a transport that
// dials only public addresses; a test passes one that reaches its loopback stub.
func New(cfg Config, transport http.RoundTripper) (*Client, error) {
	for name, value := range map[string]string{"BaseURL": cfg.BaseURL, "AccountSID": cfg.AccountSID,
		"AuthToken": cfg.AuthToken, "APIKeySID": cfg.APIKeySID, "APIKeySecret": cfg.APIKeySecret,
		"TwiMLAppSID": cfg.TwiMLAppSID, "WebhookURL": cfg.WebhookURL} {
		if value == "" {
			return nil, fmt.Errorf("twilio: %s is required", name)
		}
	}
	base, err := url.Parse(cfg.BaseURL)
	if err != nil || base.Host == "" || (base.Scheme != "https" && base.Scheme != "http") || base.User != nil ||
		base.RawQuery != "" || base.Fragment != "" {
		return nil, errors.New("twilio: BaseURL must be an http(s) origin without credentials, query or fragment")
	}
	signed, err := signedURLs(cfg.WebhookURL)
	if err != nil {
		return nil, err
	}
	if cfg.Timeout <= 0 || transport == nil {
		return nil, errors.New("twilio: a positive Timeout and a transport are required")
	}
	return &Client{cfg: cfg, base: strings.TrimRight(cfg.BaseURL, "/"), signed: signed, http: &http.Client{
		Transport: transport, Timeout: cfg.Timeout,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}, nil
}

// Close releases idle connections.
func (c *Client) Close() { c.http.CloseIdleConnections() }

func (c *Client) callerIDs() string {
	return c.base + apiVersion + "/Accounts/" + url.PathEscape(c.cfg.AccountSID) + "/OutgoingCallerIds"
}

// answer is one REST response: its status, and its body when it could be read whole.
type answer struct {
	status int
	body   []byte
}

func (a answer) ok() bool { return a.status >= 200 && a.status < 300 }

// code is Twilio's error code in a failed answer's body, 0 when there is none.
func (a answer) code() int {
	var payload struct {
		Code int `json:"code"`
	}
	if json.Unmarshal(a.body, &payload) != nil {
		return 0
	}
	return payload.Code
}

// do sends one request. A returned error means no complete response arrived: Twilio may
// have acted.
func (c *Client) do(ctx context.Context, call apix.Call, method, target string, form string) (answer, error) {
	if err := call.Err(); err != nil {
		return answer{}, err
	}
	var body io.Reader
	if form != "" {
		body = strings.NewReader(form)
	}
	req, err := http.NewRequestWithContext(ctx, method, target, body)
	if err != nil {
		return answer{}, fmt.Errorf("twilio: build request: %w", phonecalls.ErrProviderRefused)
	}
	req.SetBasicAuth(c.cfg.AccountSID, c.cfg.AuthToken)
	req.Header.Set("Accept", "application/json")
	if form != "" {
		req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		// The transport must not replay a body on its own.
		req.GetBody = nil
	}
	resp, err := c.http.Do(req)
	if err != nil {
		if live := call.Err(); live != nil {
			return answer{}, live
		}
		return answer{}, fmt.Errorf("twilio: no response: %w", phonecalls.ErrProviderUnavailable)
	}
	data, readErr := io.ReadAll(io.LimitReader(resp.Body, responseLimit))
	if closeErr := resp.Body.Close(); readErr != nil || closeErr != nil {
		return answer{}, fmt.Errorf("twilio: status %d, body unread: %w", resp.StatusCode, phonecalls.ErrProviderUnavailable)
	}
	return answer{status: resp.StatusCode, body: data}, nil
}

// failure classifies an answer that is not a success. A 4xx means Twilio did not act; any
// other status leaves the outcome unknown.
func failure(a answer) error {
	if a.status >= 400 && a.status < 500 {
		return fmt.Errorf("twilio: status %d: %w", a.status, phonecalls.ErrProviderRefused)
	}
	return fmt.Errorf("twilio: status %d: %w", a.status, phonecalls.ErrProviderUnavailable)
}

// validationWire is the part of Twilio's validation request answer the unit serves. Twilio
// documents the code as a string; a number is read too, because the call it belongs to has
// already been placed.
type validationWire struct {
	CallSID        string      `json:"call_sid"`
	ValidationCode json.Number `json:"validation_code"`
}

// StartValidation asks Twilio to call the number. It is the unit's paid call. The form is
// written in the order the Python SDK sends it.
func (c *Client) StartValidation(ctx context.Context, call apix.Call, phone string) (phonecalls.Validation, error) {
	form := "PhoneNumber=" + url.QueryEscape(phone) + "&FriendlyName=" + url.QueryEscape(phone)
	a, err := c.do(ctx, call, http.MethodPost, c.callerIDs()+".json", form)
	switch {
	case err != nil:
		return phonecalls.Validation{}, err
	case a.code() == codeAlreadyValidating:
		return phonecalls.Validation{}, fmt.Errorf("twilio: status %d: %w", a.status, phonecalls.ErrProviderAlreadyValidating)
	case !a.ok():
		return phonecalls.Validation{}, failure(a)
	}
	var wire validationWire
	if json.Unmarshal(a.body, &wire) != nil || wire.CallSID == "" || wire.ValidationCode == "" {
		// The call was placed and its code cannot be read: the outcome is not "refused".
		return phonecalls.Validation{}, fmt.Errorf("twilio: status %d, answer unreadable: %w", a.status, phonecalls.ErrProviderUnavailable)
	}
	return phonecalls.Validation{VerificationSID: wire.CallSID, PhoneNumber: phone,
		ValidationCode: wire.ValidationCode.String()}, nil
}

type callerIDsWire struct {
	OutgoingCallerIDs []struct {
		SID          string  `json:"sid"`
		FriendlyName *string `json:"friendly_name"`
	} `json:"outgoing_caller_ids"`
}

// CallerID looks the number up among the account's verified caller ids. A number has at
// most one, so the first page is the whole answer.
func (c *Client) CallerID(ctx context.Context, call apix.Call, phone string) (phonecalls.CallerID, bool, error) {
	a, err := c.do(ctx, call, http.MethodGet, c.callerIDs()+".json?PhoneNumber="+url.QueryEscape(phone), "")
	switch {
	case err != nil:
		return phonecalls.CallerID{}, false, err
	case !a.ok():
		return phonecalls.CallerID{}, false, fmt.Errorf("twilio: status %d: %w", a.status, phonecalls.ErrProviderUnavailable)
	}
	var wire callerIDsWire
	if json.Unmarshal(a.body, &wire) != nil {
		return phonecalls.CallerID{}, false, fmt.Errorf("twilio: status %d, answer unreadable: %w", a.status, phonecalls.ErrProviderUnavailable)
	}
	if len(wire.OutgoingCallerIDs) == 0 {
		return phonecalls.CallerID{}, false, nil
	}
	first := wire.OutgoingCallerIDs[0]
	return phonecalls.CallerID{SID: first.SID, FriendlyName: first.FriendlyName}, true, nil
}

// DeleteCallerID removes a verified caller id. One that Twilio no longer has (404, or
// error 20404) is already deleted.
func (c *Client) DeleteCallerID(ctx context.Context, call apix.Call, sid string) error {
	a, err := c.do(ctx, call, http.MethodDelete, c.callerIDs()+"/"+url.PathEscape(sid)+".json", "")
	switch {
	case err != nil:
		return err
	case a.ok() || a.status == http.StatusNotFound || a.code() == codeNotFound:
		return nil
	}
	return failure(a)
}
