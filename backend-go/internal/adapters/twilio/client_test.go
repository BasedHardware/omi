package twilio_test

import (
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/twilio"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// Every credential here is synthetic.
const (
	accountSID   = "ACtest00000000000000000000000000"
	authToken    = "test-auth-token-0000000000000000"
	apiKeySID    = "SKtest00000000000000000000000000"
	apiKeySecret = "test-api-key-secret-000000000000"
	appSID       = "APtest00000000000000000000000000"
	webhook      = "https://api.example.test/v1/phone/twiml"
	owner        = "uid-test-1"
	phone        = "+15550100001"
	callerIDs    = "/2010-04-01/Accounts/" + accountSID + "/OutgoingCallerIds"
)

// seen is one request the stub received.
type seen struct{ method, target, body, contentType, user, password string }

// stub is a loopback stand-in for Twilio that answers every request with one fixture.
type stub struct {
	mu       sync.Mutex
	requests []seen
	status   int
	body     string
}

func (s *stub) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	body, err := io.ReadAll(r.Body)
	if err != nil {
		http.Error(w, "unreadable request", http.StatusBadRequest)
		return
	}
	user, password, _ := r.BasicAuth()
	s.mu.Lock()
	s.requests = append(s.requests, seen{r.Method, r.URL.RequestURI(), string(body), r.Header.Get("Content-Type"), user, password})
	status, answer := s.status, s.body
	s.mu.Unlock()
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if _, err := io.WriteString(w, answer); err != nil {
		return
	}
}

func fixture(t *testing.T, name string) string {
	t.Helper()
	data, err := os.ReadFile("testdata/" + name)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

func config(base string) twilio.Config {
	return twilio.Config{BaseURL: base, AccountSID: accountSID, AuthToken: authToken, APIKeySID: apiKeySID,
		APIKeySecret: apiKeySecret, TwiMLAppSID: appSID, WebhookURL: webhook, Timeout: 5 * time.Second}
}

// open starts a stub that answers with status and body, and a client that reaches it.
func open(t *testing.T, status int, body string) (*twilio.Client, *stub, apix.Call) {
	t.Helper()
	s := &stub{status: status, body: body}
	server := httptest.NewServer(s)
	t.Cleanup(server.Close)
	client, err := twilio.New(config(server.URL), &http.Transport{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(client.Close)
	return client, s, apitest.CallForTest(t, owner)
}

func (s *stub) only(t *testing.T) seen {
	t.Helper()
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(s.requests) != 1 {
		t.Fatalf("the stub saw %d requests, want 1", len(s.requests))
	}
	return s.requests[0]
}

func TestStartValidationPostsTheFormThePythonSDKPostsAndReturnsTheCallAndCode(t *testing.T) {
	t.Parallel()
	client, s, call := open(t, http.StatusCreated, fixture(t, "validation_created.json"))
	got, err := client.StartValidation(t.Context(), call, phone)
	want := phonecalls.Validation{VerificationSID: "CAtest00000000000000000000000001", PhoneNumber: phone, ValidationCode: "123456"}
	if err != nil || got != want {
		t.Fatalf("StartValidation = %+v, %v", got, err)
	}
	request := s.only(t)
	if request.method != http.MethodPost || request.target != callerIDs+".json" ||
		request.body != "PhoneNumber=%2B15550100001&FriendlyName=%2B15550100001" ||
		request.contentType != "application/x-www-form-urlencoded" || request.user != accountSID || request.password != authToken {
		t.Fatalf("request = %+v", request)
	}
}

func TestAValidationCodeSentAsANumberIsStillRead(t *testing.T) {
	t.Parallel()
	client, _, call := open(t, http.StatusOK, `{"call_sid":"CAtest1","validation_code":654321}`)
	got, err := client.StartValidation(t.Context(), call, phone)
	if err != nil || got.ValidationCode != "654321" {
		t.Fatalf("StartValidation = %+v, %v", got, err)
	}
}

func TestStartValidationSaysWhetherTwilioActed(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		status int
		body   string
		want   error
	}{
		"error 21450 is its own outcome":            {400, "validation_already.json", phonecalls.ErrProviderAlreadyValidating},
		"another 4xx means Twilio did not act":      {400, `{"code":21211,"message":"synthetic"}`, phonecalls.ErrProviderRefused},
		"a 401 means Twilio did not act":            {401, `{}`, phonecalls.ErrProviderRefused},
		"a 5xx leaves the outcome unknown":          {503, `oops`, phonecalls.ErrProviderUnavailable},
		"a redirect is not followed and is unknown": {302, ``, phonecalls.ErrProviderUnavailable},
		"a success that cannot be read is unknown":  {201, `{"call_sid":`, phonecalls.ErrProviderUnavailable},
		"a success without a code is unknown":       {201, `{"call_sid":"CAtest1"}`, phonecalls.ErrProviderUnavailable},
	} {
		body := c.body
		if strings.HasSuffix(body, ".json") {
			body = fixture(t, body)
		}
		client, s, call := open(t, c.status, body)
		_, err := client.StartValidation(t.Context(), call, phone)
		if !errors.Is(err, c.want) {
			t.Errorf("%s: err = %v, want %v", name, err, c.want)
		}
		if err != nil && (strings.Contains(err.Error(), "synthetic") || strings.Contains(err.Error(), phone)) {
			t.Errorf("%s: the error quotes Twilio or the number: %v", name, err)
		}
		s.only(t)
	}
}

func TestNoAnswerLeavesTheOutcomeUnknownAndAnEndedCallSendsNothing(t *testing.T) {
	t.Parallel()
	server := httptest.NewServer(http.NotFoundHandler())
	server.Close()
	client, err := twilio.New(config(server.URL), &http.Transport{})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := client.StartValidation(t.Context(), apitest.CallForTest(t, owner), phone); !errors.Is(err, phonecalls.ErrProviderUnavailable) {
		t.Fatalf("no listener: err = %v", err)
	}
}

func TestCallerIDFindsTheNumbersVerifiedCallerID(t *testing.T) {
	t.Parallel()
	client, s, call := open(t, http.StatusOK, fixture(t, "caller_ids_one.json"))
	got, found, err := client.CallerID(t.Context(), call, phone)
	if err != nil || !found || got.SID != "PNtest00000000000000000000000001" || got.FriendlyName == nil || *got.FriendlyName != phone {
		t.Fatalf("CallerID = %+v, %v, %v", got, found, err)
	}
	if request := s.only(t); request.method != http.MethodGet || request.target != callerIDs+".json?PhoneNumber=%2B15550100001" || request.body != "" {
		t.Fatalf("request = %+v", request)
	}
	client, _, call = open(t, http.StatusOK, fixture(t, "caller_ids_none.json"))
	if _, found, err := client.CallerID(t.Context(), call, phone); err != nil || found {
		t.Fatalf("an empty list is not found: %v, %v", found, err)
	}
	for _, c := range []struct {
		status int
		body   string
	}{{500, `{}`}, {404, fixture(t, "not_found.json")}, {200, `not json`}} {
		client, _, call = open(t, c.status, c.body)
		if _, _, err := client.CallerID(t.Context(), call, phone); !errors.Is(err, phonecalls.ErrProviderUnavailable) {
			t.Fatalf("status %d: a lookup that fails is never read as not verified: %v", c.status, err)
		}
	}
}

func TestDeleteCallerIDTreatsOneAlreadyGoneAsDeleted(t *testing.T) {
	t.Parallel()
	const sid = "PNtest00000000000000000000000001"
	for name, c := range map[string]struct {
		status int
		body   string
		want   error
	}{
		"deleted":                                   {204, ``, nil},
		"a 404 is already deleted":                  {404, `{}`, nil},
		"error 20404 is already deleted":            {400, fixture(t, "not_found.json"), nil},
		"another 4xx is a refusal":                  {401, `{}`, phonecalls.ErrProviderRefused},
		"a 5xx leaves the caller id's fate unknown": {500, ``, phonecalls.ErrProviderUnavailable},
	} {
		client, s, call := open(t, c.status, c.body)
		if err := client.DeleteCallerID(t.Context(), call, sid); !errors.Is(err, c.want) {
			t.Errorf("%s: err = %v, want %v", name, err, c.want)
		}
		if request := s.only(t); request.method != http.MethodDelete || request.target != callerIDs+"/"+sid+".json" {
			t.Errorf("%s: request = %+v", name, request)
		}
	}
}

func TestNewRefusesAnIncompleteOrUnsafeConfig(t *testing.T) {
	t.Parallel()
	for name, change := range map[string]func(*twilio.Config){
		"no account":                  func(c *twilio.Config) { c.AccountSID = "" },
		"no auth token":               func(c *twilio.Config) { c.AuthToken = "" },
		"no key secret":               func(c *twilio.Config) { c.APIKeySecret = "" },
		"no application":              func(c *twilio.Config) { c.TwiMLAppSID = "" },
		"no webhook URL":              func(c *twilio.Config) { c.WebhookURL = "" },
		"a webhook URL with a query":  func(c *twilio.Config) { c.WebhookURL = webhook + "?a=1" },
		"a base URL with credentials": func(c *twilio.Config) { c.BaseURL = "https://u:p@api.example.test" },
		"no timeout":                  func(c *twilio.Config) { c.Timeout = 0 },
	} {
		cfg := config(twilio.DefaultBaseURL)
		change(&cfg)
		if _, err := twilio.New(cfg, &http.Transport{}); err == nil {
			t.Errorf("%s: New accepted it", name)
		}
	}
	if _, err := twilio.New(config(twilio.DefaultBaseURL), nil); err == nil {
		t.Error("New accepted no transport")
	}
}
