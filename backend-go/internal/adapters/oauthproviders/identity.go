package oauthproviders

import (
	"context"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"net/url"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// signInRequest is the accounts:signInWithIdp body (backend/routers/auth.py:1121-1126).
type signInRequest struct {
	PostBody            string `json:"postBody"`
	RequestURI          string `json:"requestUri"`
	ReturnIdpCredential bool   `json:"returnIdpCredential"`
	ReturnSecureToken   bool   `json:"returnSecureToken"`
}

// signInAnswer is the part of the answer a sign-in decision reads.
type signInAnswer struct {
	LocalID          string `json:"localId"`
	IDToken          string `json:"idToken"`
	DisplayName      string `json:"displayName"`
	IsNewUser        bool   `json:"isNewUser"`
	NeedConfirmation bool   `json:"needConfirmation"`
}

// SignIn signs a provider credential in to Firebase and reports the account. It is complete
// only when Firebase issued its own ID token for the account and asks for no confirmation;
// anything less is ErrIncomplete, and no custom token is minted for it.
func (c *Client) SignIn(ctx context.Context, live apix.Call, cred authsession.Credentials) (authsession.Account, error) {
	if c.cfg.FirebaseAPIKey == "" {
		return authsession.Account{}, authsession.ErrNotConfigured
	}
	// Each value is percent-encoded. For the base64url alphabet of an ID token these are the
	// bytes Python's string formatting sends.
	postBody := "id_token=" + rules.Quote(cred.IDToken, "") + "&providerId=" + cred.Provider.ID()
	if cred.AccessToken != "" {
		postBody += "&access_token=" + rules.Quote(cred.AccessToken, "")
	}
	body, err := jsonBody(signInRequest{
		PostBody: postBody, RequestURI: "http://localhost", ReturnIdpCredential: true, ReturnSecureToken: true,
	})
	if err != nil {
		return authsession.Account{}, authsession.ErrIncomplete
	}
	var answer signInAnswer
	err = post(ctx, live, c.http, call{
		url:         c.cfg.Endpoints.Identity + "/v1/accounts:signInWithIdp?key=" + url.QueryEscape(c.cfg.FirebaseAPIKey),
		contentType: jsonType, body: body,
	}, &answer)
	if err != nil {
		return authsession.Account{}, err
	}
	if answer.LocalID == "" || answer.IDToken == "" || answer.NeedConfirmation {
		return authsession.Account{}, authsession.ErrIncomplete
	}
	return authsession.Account{UID: answer.LocalID, NewUser: answer.IsNewUser, Named: answer.DisplayName != ""}, nil
}

// SetDisplayName names a Firebase account (firebase_admin's update_user,
// backend/routers/auth.py:1174-1182).
func (c *Client) SetDisplayName(ctx context.Context, live apix.Call, uid, name string) error {
	if c.cfg.Bearer == nil || c.cfg.ProjectID == "" {
		return authsession.ErrNotConfigured
	}
	bearer, err := c.cfg.Bearer(ctx)
	if err != nil || bearer == "" {
		return authsession.ErrNotConfigured
	}
	body, err := jsonBody(map[string]string{"localId": uid, "displayName": name})
	if err != nil {
		return authsession.ErrIncomplete
	}
	return post(ctx, live, c.http, call{
		url:         c.cfg.Endpoints.Identity + "/v1/projects/" + url.PathEscape(c.cfg.ProjectID) + "/accounts:update",
		contentType: jsonType, body: body, bearer: bearer,
	}, nil)
}

// Signer implements authsession.Minter with a service-account key.
type Signer struct {
	email string
	keyID string
	key   *rsa.PrivateKey
	clock clock.Clock
}

// NewSigner reads a service-account JSON key. Nothing from it is logged or returned.
func NewSigner(serviceAccountJSON string, c clock.Clock) (*Signer, error) {
	var account struct {
		Email string `json:"client_email"`
		KeyID string `json:"private_key_id"`
		Key   string `json:"private_key"`
	}
	if c == nil || json.Unmarshal([]byte(serviceAccountJSON), &account) != nil || account.Email == "" {
		return nil, errors.New("oauthproviders: a clock and a service-account key with a client_email are required")
	}
	parsed, err := parseKey(account.Key)
	if err != nil {
		return nil, err
	}
	key, ok := parsed.(*rsa.PrivateKey)
	if !ok {
		return nil, errKey
	}
	return &Signer{email: account.Email, keyID: account.KeyID, key: key, clock: c}, nil
}

// Mint signs a Firebase custom token for uid, valid for one hour from now.
func (s *Signer) Mint(_ context.Context, live apix.Call, uid string) (string, error) {
	if err := live.Err(); err != nil {
		return "", err
	}
	if uid == "" || utf8.RuneCountInString(uid) > maxUIDRunes {
		return "", authsession.ErrIncomplete
	}
	return signRS256(s.key, customTokenInput("RS256", s.keyID, s.email, uid, s.clock.Now()))
}

// NoSigner is the Minter of a deployment with no signing key: every mint is refused, so a
// token request that asks for a custom token fails closed and is counted.
type NoSigner struct{}

// Mint refuses.
func (NoSigner) Mint(context.Context, apix.Call, string) (string, error) {
	return "", authsession.ErrNotConfigured
}
