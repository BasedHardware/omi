package main

import (
	"context"
	"errors"
	"fmt"
	"os"
	"strconv"

	"github.com/jackc/pgx/v5"
	"golang.org/x/oauth2"
	"google.golang.org/api/option"
	"google.golang.org/api/transport"
)

// sqlLoginScope is the OAuth scope Cloud SQL accepts as an IAM database login, as Python's
// database/jobstore/connection.py iam_connector requests it.
const sqlLoginScope = "https://www.googleapis.com/auth/sqlservice.login"

var errLoginToken = errors.New("cannot mint a Cloud SQL IAM login token")

// databaseLogin returns APID_DATABASE_URL and, with APID_DATABASE_IAM_AUTH=true, the hook that
// logs each new connection in with a current access token of apid's own service account
// (Workload Identity, through Application Default Credentials). The URL then names the IAM
// database user (the service account email without .gserviceaccount.com), carries no
// password and requires TLS. Without the flag the URL is used as written.
func (b *batch) databaseLogin(ctx context.Context) (string, func(context.Context, *pgx.ConnConfig) error, error) {
	url := os.Getenv("APID_DATABASE_URL")
	if url == "" {
		return "", nil, errors.New("APID_DATABASE_URL required for full action-items or userstail, or for synchttp-receipts-wait or synchttp-status-poll")
	}
	raw := os.Getenv("APID_DATABASE_IAM_AUTH")
	iam := false
	if raw != "" {
		var err error
		if iam, err = strconv.ParseBool(raw); err != nil {
			return "", nil, errors.New("APID_DATABASE_IAM_AUTH must be true or false")
		}
	}
	if !iam {
		return url, nil, nil
	}
	cfg, err := pgx.ParseConfig(url)
	if err != nil {
		return "", nil, errors.New("APID_DATABASE_URL does not parse")
	}
	switch {
	case cfg.Password != "":
		// From the URL, PGPASSWORD or a password file: IAM login never takes a password.
		return "", nil, errors.New("APID_DATABASE_IAM_AUTH: APID_DATABASE_URL must not carry a password (nor PGPASSWORD or a password file)")
	case cfg.TLSConfig == nil:
		return "", nil, errors.New("APID_DATABASE_IAM_AUTH: APID_DATABASE_URL must set sslmode=require or stricter")
	}
	for _, fallback := range cfg.Fallbacks {
		if fallback.TLSConfig == nil {
			return "", nil, errors.New("APID_DATABASE_IAM_AUTH: APID_DATABASE_URL must set sslmode=require or stricter")
		}
	}
	if b.loginTokens == nil {
		// The source refreshes for the life of the process: not under the startup deadline.
		creds, credsErr := transport.Creds(context.WithoutCancel(ctx), option.WithScopes(sqlLoginScope))
		if credsErr != nil {
			return "", nil, fmt.Errorf("%w: no application default credentials: %w", errLoginToken, credsErr)
		}
		if creds.TokenSource == nil {
			return "", nil, fmt.Errorf("%w: the application default credentials have no token source", errLoginToken)
		}
		b.loginTokens = creds.TokenSource
	}
	// Fail closed at startup: a pod that cannot log in takes no traffic.
	if err = b.loginReady(ctx); err != nil {
		return "", nil, err
	}
	b.iamLogin = true
	tokens := b.loginTokens
	return url, func(_ context.Context, c *pgx.ConnConfig) error {
		token, tokenErr := loginToken(tokens)
		if tokenErr != nil {
			return tokenErr
		}
		c.Password = token
		return nil
	}, nil
}

// loginToken asks the source for a token on every new connection. Cloud SQL checks it only
// at login, so a pooled connection outlives it; the source hands out its cached token only
// while it is valid and mints a new one before expiry, so no login sends an expired token.
func loginToken(tokens oauth2.TokenSource) (string, error) {
	token, err := tokens.Token()
	if err != nil {
		return "", fmt.Errorf("%w: %w", errLoginToken, err)
	}
	if !token.Valid() {
		return "", fmt.Errorf("%w: the credentials returned an expired or empty token", errLoginToken)
	}
	return token.AccessToken, nil
}

// loginReady is the readiness of IAM database login: a token can be had now.
func (b *batch) loginReady(context.Context) error {
	_, err := loginToken(b.loginTokens)
	return err
}
