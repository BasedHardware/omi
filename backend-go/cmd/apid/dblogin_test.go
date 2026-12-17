package main

import (
	"context"
	"errors"
	"fmt"
	"net/url"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"golang.org/x/oauth2"
)

// mintedTokens is a token source that mints a new token on every call, so a test sees
// exactly which login used which token.
type mintedTokens struct {
	mu     sync.Mutex
	minted []string
	expiry time.Duration
	err    error
}

func (m *mintedTokens) Token() (*oauth2.Token, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.err != nil {
		return nil, m.err
	}
	token := fmt.Sprintf("ya29.iam-login-token-%d", len(m.minted)+1)
	m.minted = append(m.minted, token)
	return &oauth2.Token{AccessToken: token, Expiry: time.Now().Add(m.expiry)}, nil
}

func (m *mintedTokens) all() []string {
	m.mu.Lock()
	defer m.mu.Unlock()
	return append([]string(nil), m.minted...)
}

// hangingTokens is a token endpoint that accepts the request and never answers.
type hangingTokens chan struct{}

func (h hangingTokens) Token() (*oauth2.Token, error) {
	<-h
	return nil, errors.New("closed")
}

func noToken(t *testing.T, err error, tokens []string) {
	t.Helper()
	for _, token := range tokens {
		if err != nil && strings.Contains(err.Error(), token) {
			t.Fatalf("error carries a login token: %v", err)
		}
	}
}

func TestDatabaseLoginConfig(t *testing.T) {
	const iamURL = "postgres://apid-runtime%40based-hardware.iam@10.0.0.5:5432/workerd?sslmode=require"
	for _, tc := range []struct {
		name, url, flag, env, want string
	}{
		{name: "password login unchanged", url: "postgres://u:secret-pass@127.0.0.1/db?sslmode=disable"},
		{name: "flag off", url: "postgres://u:secret-pass@127.0.0.1/db?sslmode=disable", flag: "false"},
		{name: "unreadable flag", url: iamURL, flag: "yes", want: "APID_DATABASE_IAM_AUTH must be true or false"},
		{name: "password with IAM", url: "postgres://apid-runtime%40based-hardware.iam:secret-pass@10.0.0.5/workerd?sslmode=require", flag: "true", want: "must not carry a password"},
		{name: "PGPASSWORD with IAM", url: iamURL, flag: "true", env: "secret-pass", want: "must not carry a password"},
		{name: "plaintext with IAM", url: "postgres://apid-runtime%40based-hardware.iam@10.0.0.5/workerd?sslmode=disable", flag: "true", want: "sslmode=require"},
		{name: "plaintext fallback with IAM", url: "postgres://apid-runtime%40based-hardware.iam@10.0.0.5/workerd?sslmode=prefer", flag: "true", want: "sslmode=require"},
		{name: "IAM", url: iamURL, flag: "true"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv("APID_DATABASE_URL", tc.url)
			t.Setenv("APID_DATABASE_IAM_AUTH", tc.flag)
			t.Setenv("PGPASSWORD", tc.env)
			tokens := &mintedTokens{expiry: time.Hour}
			b := &batch{loginTokens: tokens}
			url, login, err := b.databaseLogin(t.Context())
			if tc.want != "" {
				if err == nil || !strings.Contains(err.Error(), tc.want) || strings.Contains(err.Error(), "secret-pass") {
					t.Fatalf("got %v, want %q without the password", err, tc.want)
				}
				return
			}
			iam := tc.flag == "true"
			if err != nil || url != tc.url || (login != nil) != iam || b.iamLogin != iam {
				t.Fatalf("url %q, hook %v, iam %v: %v", url, login != nil, b.iamLogin, err)
			}
		})
	}
}

// Every new connection gets a token minted for it; an expired or unavailable token stops the
// login with a named cause and never a token in the error.
func TestLoginTokenPerConnection(t *testing.T) {
	t.Setenv("APID_DATABASE_URL", "postgres://apid-runtime%40based-hardware.iam@10.0.0.5/workerd?sslmode=require")
	t.Setenv("APID_DATABASE_IAM_AUTH", "true")
	tokens := &mintedTokens{expiry: time.Hour}
	b := &batch{loginTokens: tokens}
	_, login, err := b.databaseLogin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	var used []string
	for range 3 {
		c := &pgx.ConnConfig{}
		if err = login(t.Context(), c); err != nil {
			t.Fatal(err)
		}
		used = append(used, c.Password)
	}
	// One token for the startup check, then one per connection, each used once.
	minted := tokens.all()
	if len(minted) != 4 || strings.Join(used, ",") != strings.Join(minted[1:], ",") {
		t.Fatalf("used %v, minted %v", used, minted)
	}
	tokens.expiry = -time.Minute
	err = login(t.Context(), &pgx.ConnConfig{})
	if !errors.Is(err, errLoginToken) || !strings.Contains(err.Error(), "expired") {
		t.Fatalf("expired token: %v", err)
	}
	noToken(t, err, tokens.all())
	tokens.err = errors.New("metadata server unreachable")
	err = login(t.Context(), &pgx.ConnConfig{})
	if !errors.Is(err, errLoginToken) || !strings.Contains(err.Error(), "metadata server unreachable") {
		t.Fatalf("source down: %v", err)
	}
	if b.loginReady(context.Background()) == nil {
		t.Fatal("readiness passed without a token")
	}
	// A token request that never answers fails the login at the caller's deadline.
	hung := make(chan struct{})
	defer close(hung)
	b.loginTokens = hangingTokens(hung)
	deadline, cancel := context.WithTimeout(t.Context(), 50*time.Millisecond)
	defer cancel()
	if err = b.loginReady(deadline); !errors.Is(err, context.DeadlineExceeded) || !errors.Is(err, errLoginToken) {
		t.Fatalf("hung token request: %v", err)
	}
	// Startup fails closed with the cause.
	_, _, err = (&batch{loginTokens: tokens}).databaseLogin(t.Context())
	if !errors.Is(err, errLoginToken) || !strings.Contains(err.Error(), "metadata server unreachable") {
		t.Fatalf("startup without a token: %v", err)
	}
	noToken(t, err, tokens.all())
}

// issuing mints through mintedTokens and registers each token with the login proxy, as
// Google's token service and Cloud SQL share the truth about which tokens are current.
type issuing struct {
	minted *mintedTokens
	proxy  *loginProxy
}

func (s issuing) Token() (*oauth2.Token, error) {
	token, err := s.minted.Token()
	if err == nil {
		s.proxy.accept(token.AccessToken)
	}
	return token, err
}

// End to end over TLS against a server that takes the token as the password: apid's pools
// log in with a token minted for each new connection; a pooled connection keeps working after
// its token expires; connections made after expiry (the pool's hourly recycle) log in with a
// new token; a stale token is refused without leaking into the error.
func TestIAMLoginEndToEnd(t *testing.T) {
	database := audioDatabase(t)
	admin, err := url.Parse(database)
	if err != nil {
		t.Fatal(err)
	}
	proxy, addr := newLoginProxy(t, database)
	iam := *admin
	iam.Host, iam.User = addr, url.User(admin.User.Username())
	query := iam.Query()
	query.Set("sslmode", "require")
	iam.RawQuery = query.Encode()
	t.Setenv("APID_DATABASE_URL", iam.String())
	t.Setenv("APID_DATABASE_IAM_AUTH", "true")
	ctx := t.Context()

	minted := &mintedTokens{expiry: time.Hour}
	b := &batch{loginTokens: issuing{minted, proxy}}
	if err = b.openQueue(ctx, true); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := b.close(); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	logins, refused := proxy.attempts()
	if len(logins) < 2 || refused != 0 || len(slices.Compact(slices.Sorted(slices.Values(logins)))) != len(logins) {
		t.Fatalf("logins %v refused %d: want one fresh token per connection", logins, refused)
	}
	t.Logf("startup: %d connections, %d tokens minted, each login a distinct token", len(logins), len(minted.all()))

	held, err := b.audioPool.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	proxy.expire()
	if _, err = held.Exec(ctx, "SELECT 1"); err != nil {
		t.Fatalf("pooled connection after its token expired: %v", err)
	}
	held.Release()
	before := len(logins)
	b.audioPool.Reset() // what MaxConnLifetime (1 h) does to every connection
	var who string
	if err = b.audioPool.QueryRow(ctx, "SELECT current_user").Scan(&who); err != nil {
		t.Fatalf("new connection after expiry: %v", err)
	}
	if err = b.jobs.Ping(ctx); err != nil {
		t.Fatal(err)
	}
	logins, refused = proxy.attempts()
	if refused != 0 || len(logins) <= before {
		t.Fatalf("after expiry: logins %v refused %d", logins, refused)
	}

	// A source that keeps serving an expired token cannot log in, and says why without it.
	stale := logins[0]
	proxy.expire()
	b2 := &batch{loginTokens: oauth2.StaticTokenSource(&oauth2.Token{AccessToken: stale, Expiry: time.Now().Add(time.Hour)})}
	err = b2.openQueue(ctx, true)
	if err == nil {
		t.Fatal("a stale token logged in")
	}
	noToken(t, err, minted.all())
	if _, refused = proxy.attempts(); refused == 0 {
		t.Fatal("the proxy refused nothing")
	}
	if closeErr := b2.close(); closeErr != nil {
		t.Error(closeErr)
	}
}
