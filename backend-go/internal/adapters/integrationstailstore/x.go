package integrationstailstore

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"errors"
	"net/url"
	"strings"
	"time"

	tail "github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const stateKey = "x_oauth_state:"

func validDest(s string) bool {
	return s == "omi://x/callback" || s == "omi-computer://x/callback" || s == "omi-computer-dev://x/callback"
}

func random(n int) string {
	b := make([]byte, n)
	rand.Read(b)
	return base64.RawURLEncoding.EncodeToString(b)
}

// Authorize builds the URL locally and stores the Python-compatible Redis value.
func (s Store) Authorize(ctx context.Context, c apix.Call, target *string) (string, error) {
	if s.ClientID == "" || s.Callback == "" {
		return "", tail.ErrDisabled
	}
	dest := ""
	if target != nil {
		dest = strings.TrimSpace(*target)
		if !validDest(dest) {
			return "", tail.ErrRedirect
		}
	}
	if err := c.Err(); err != nil {
		return "", err
	}
	if c.Tenant() == "" || strings.ContainsAny(c.Tenant(), "\r\n") {
		return "", docstore.ErrPath
	}
	verifier, state := random(64), random(32)
	sum := sha256.Sum256([]byte(verifier))
	if err := s.Redis.SetEX(ctx, stateKey+state, c.Tenant()+"\n"+verifier+"\n"+dest, 10*time.Minute); err != nil {
		return "", err
	}
	return "https://x.com/i/oauth2/authorize?response_type=code&client_id=" + url.QueryEscape(s.ClientID) +
		"&redirect_uri=" + url.QueryEscape(s.Callback) + "&scope=" + url.QueryEscape(s.scopes()) +
		"&state=" + state + "&code_challenge=" + base64.RawURLEncoding.EncodeToString(sum[:]) + "&code_challenge_method=S256", nil
}
func (s Store) scopes() string {
	if s.Scopes != nil {
		return *s.Scopes
	}
	return "tweet.read users.read bookmark.read like.read offline.access"
}

// callbackOwner binds the public request lifetime to the owner recovered from Redis.
type callbackOwner struct {
	docstore.Live
	uid string
}

func (l callbackOwner) Tenant() string { return l.uid }

// Consume burns the nonce before exchange, including on account deletion.
func (s Store) Consume(ctx context.Context, c apix.Call, state string) (tail.Grant, error) {
	var g tail.Grant
	if err := c.Err(); err != nil {
		return g, err
	}
	v, ok, err := s.Redis.GetDel(ctx, stateKey+state)
	if err != nil || !ok {
		return g, err
	}
	fields := strings.Split(v, "\n")
	if len(fields) != 3 || fields[0] == "" || fields[1] == "" {
		return g, errors.New("invalid state")
	}
	g.Owner, g.Verifier = fields[0], fields[1]
	if validDest(fields[2]) {
		g.Redirect = fields[2]
	}
	err = s.Docs.FencedRead(ctx, callbackOwner{c, g.Owner}, g.Owner, func(*docstore.Tx) error { return nil })
	return g, err
}

// Connect checks deletion again after the provider exchange.
func (s Store) Connect(ctx context.Context, c apix.Call, g tail.Grant, t tail.Tokens, now time.Time) error {
	if t.Access == "" {
		return errors.New("missing access token")
	}
	if t.Lifetime == 0 {
		t.Lifetime = 2 * time.Hour
	}
	if t.Scope == "" {
		t.Scope = s.scopes()
	}
	data := fields{"connected": true, "access_token": t.Access, "scope": t.Scope, "expires_at": now.Add(t.Lifetime).Format(time.RFC3339Nano)}
	for k, v := range map[string]string{"refresh_token": t.Refresh, "handle": t.Handle, "x_user_id": t.UserID} {
		if v != "" {
			data[k] = v
		}
	}
	return s.integration(ctx, callbackOwner{c, g.Owner}, "x", data, now)
}

// Disconnect commits the integration first. Python treats unregistering as best effort.
func (s Store) Disconnect(ctx context.Context, c apix.Call, now time.Time) error {
	if err := s.integration(ctx, c, "x", fields{"connected": false, "access_token": "", "refresh_token": ""}, now); err != nil {
		return err
	}
	reg, err := docstore.Doc("x_connector_users", c.Tenant())
	if err != nil {
		return err
	}
	if err := s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error { return tx.Delete(reg) }); err != nil {
		return c.Err()
	}
	return nil
}
