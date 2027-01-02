// Package pgtest gives each test its own empty Postgres database.
//
// Tests that share one database delete each other's rows and block on each other's advisory
// locks, across packages and across worktrees on one machine. A database per test removes
// both, so database tests can run in parallel and two agents can run them at once.
package pgtest

import (
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"net/url"
	"testing"
	"time"
)

const (
	// URLEnv names the variable holding the URL of a Postgres 16 server the tests may
	// create databases on.
	URLEnv = "TEST_DATABASE_URL"
	// RequiredEnv names the variable that, when set to 1, turns a missing URLEnv from a skip
	// into a failure. CI and `make check` set it, so a run with no database can never pass
	// as green.
	RequiredEnv = "TEST_DATABASE_REQUIRED"

	setupLimit = 30 * time.Second
)

// New creates an empty database and returns its URL. The database is dropped when the test
// ends. Without URLEnv the test is skipped, or fails when RequiredEnv is 1.
func New(tb testing.TB) string {
	tb.Helper()
	return create(tb, server(tb), "")
}

// newName returns a database name no other test, package or worktree uses.
func newName() (string, error) {
	suffix := make([]byte, 8)
	if _, err := rand.Read(suffix); err != nil {
		return "", err
	}
	return "t_" + hex.EncodeToString(suffix), nil
}

func databaseURL(admin, name string) (string, error) {
	parsed, err := url.Parse(admin)
	if err != nil {
		return "", fmt.Errorf("parse %s: %w", URLEnv, err)
	}
	parsed.Path = "/" + name
	return parsed.String(), nil
}
