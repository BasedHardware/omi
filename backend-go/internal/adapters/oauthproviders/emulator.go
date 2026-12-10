package oauthproviders

import (
	"context"
	"errors"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"net/http"
	"net/url"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Emulator implements authsession.DevIdentity against a local Firebase Auth emulator. Its
// tokens are unsigned ("alg": "none"), which only an emulator accepts, so nothing built from
// this type can sign a token a real Firebase project would honour.
type Emulator struct {
	base  string
	http  *http.Client
	clock clock.Clock
}

// NewEmulator returns the emulator identity for host (FIREBASE_AUTH_EMULATOR_HOST, a
// host:port) and a project id. The host must be a loopback or private name: the emulator is
// a local process.
func NewEmulator(host, projectID string, dial DialFunc, c clock.Clock) (*Emulator, error) {
	if host == "" || projectID == "" || dial == nil || c == nil || strings.ContainsAny(host, "/?#@") {
		return nil, errors.New("oauthproviders: the emulator needs a host:port, a project id, a dialer and a clock")
	}
	return &Emulator{
		base:  "http://" + host + "/identitytoolkit.googleapis.com/v1/projects/" + url.PathEscape(projectID),
		http:  newHTTPClient(dial),
		clock: c,
	}, nil
}

// EnsureUser creates the emulator user when a lookup does not find it
// (backend/routers/auth.py:1320-1338).
func (e *Emulator) EnsureUser(ctx context.Context, live apix.Call, uid, email string) error {
	lookup, err := jsonBody(map[string][]string{"localId": {uid}})
	if err != nil {
		return authsession.ErrIncomplete
	}
	var found struct {
		Users []struct {
			LocalID string `json:"localId"`
		} `json:"users"`
	}
	// "owner" is the emulator's administrator bearer; it is not a credential.
	err = post(ctx, live, e.http, call{url: e.base + "/accounts:lookup", contentType: jsonType, body: lookup, bearer: "owner"}, &found)
	if err == nil && len(found.Users) > 0 {
		return nil
	}
	if err != nil && !errors.Is(err, authsession.ErrRefused) {
		return err
	}
	create, err := jsonBody(struct {
		LocalID       string `json:"localId"`
		Email         string `json:"email"`
		EmailVerified bool   `json:"emailVerified"`
	}{LocalID: uid, Email: email, EmailVerified: true})
	if err != nil {
		return authsession.ErrIncomplete
	}
	return post(ctx, live, e.http, call{url: e.base + "/accounts", contentType: jsonType, body: create, bearer: "owner"}, nil)
}

// Mint returns the unsigned custom token firebase_admin makes in emulator mode: header and
// claims, and an empty signature.
func (e *Emulator) Mint(_ context.Context, live apix.Call, uid string) (string, error) {
	if err := live.Err(); err != nil {
		return "", err
	}
	if uid == "" || utf8.RuneCountInString(uid) > maxUIDRunes {
		return "", authsession.ErrIncomplete
	}
	return customTokenInput("none", "", emulatorEmail, uid, e.clock.Now()) + ".", nil
}
