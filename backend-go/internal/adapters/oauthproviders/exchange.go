package oauthproviders

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// tokenAnswer is a provider token endpoint's 200 body.
type tokenAnswer struct {
	IDToken     string `json:"id_token"`
	AccessToken string `json:"access_token"`
}

// Exchange trades a provider authorization code for that provider's tokens
// (backend/routers/auth.py:895-1085).
func (c *Client) Exchange(ctx context.Context, live apix.Call, p rules.Provider, code string) (authsession.Credentials, error) {
	switch p {
	case rules.ProviderGoogle:
		return c.exchangeGoogle(ctx, live, code)
	case rules.ProviderApple:
		return c.exchangeApple(ctx, live, code)
	}
	return authsession.Credentials{}, authsession.ErrNotConfigured
}

func (c *Client) exchangeGoogle(ctx context.Context, live apix.Call, code string) (authsession.Credentials, error) {
	g := c.cfg.Google
	if g.ClientID == "" || g.ClientSecret == "" || c.cfg.BaseURL == "" {
		return authsession.Credentials{}, authsession.ErrNotConfigured
	}
	var answer tokenAnswer
	err := post(ctx, live, c.http, call{
		url: c.cfg.Endpoints.GoogleToken, contentType: formType,
		body: formBody(
			[2]string{"code", code},
			[2]string{"client_id", g.ClientID},
			[2]string{"client_secret", g.ClientSecret},
			[2]string{"redirect_uri", c.cfg.BaseURL + rules.ProviderGoogle.CallbackPath()},
			[2]string{"grant_type", "authorization_code"},
		),
	}, &answer)
	if err != nil {
		return authsession.Credentials{}, err
	}
	// Google must return both tokens (routers/auth.py:950).
	if answer.IDToken == "" || answer.AccessToken == "" {
		return authsession.Credentials{}, authsession.ErrIncomplete
	}
	return authsession.Credentials{Provider: rules.ProviderGoogle, IDToken: answer.IDToken, AccessToken: answer.AccessToken}, nil
}

func (c *Client) exchangeApple(ctx context.Context, live apix.Call, code string) (authsession.Credentials, error) {
	a := c.cfg.Apple
	if a.ClientID == "" || a.TeamID == "" || a.KeyID == "" || a.PrivateKeyPEM == "" || c.cfg.BaseURL == "" {
		return authsession.Credentials{}, authsession.ErrNotConfigured
	}
	secret, err := appleClientSecret(a, c.cfg.Clock.Now())
	if err != nil {
		return authsession.Credentials{}, authsession.ErrSecret
	}
	var answer tokenAnswer
	err = post(ctx, live, c.http, call{
		url: c.cfg.Endpoints.AppleToken, contentType: formType,
		body: formBody(
			[2]string{"client_id", a.ClientID},
			[2]string{"client_secret", secret},
			[2]string{"code", code},
			[2]string{"grant_type", "authorization_code"},
			[2]string{"redirect_uri", c.cfg.BaseURL + rules.ProviderApple.CallbackPath()},
		),
	}, &answer)
	if err != nil {
		return authsession.Credentials{}, err
	}
	// Apple must return an ID token; its access token is optional (routers/auth.py:1049).
	if answer.IDToken == "" {
		return authsession.Credentials{}, authsession.ErrIncomplete
	}
	return authsession.Credentials{Provider: rules.ProviderApple, IDToken: answer.IDToken, AccessToken: answer.AccessToken}, nil
}
