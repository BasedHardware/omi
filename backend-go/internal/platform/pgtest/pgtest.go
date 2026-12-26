// Package pgtest gives each test its own empty Postgres database.
//
// Tests that share one database delete each other's rows and block on each other's advisory
// locks, across packages and across worktrees on one machine. A database per test removes
// both, so database tests can run in parallel and two agents can run them at once.
package pgtest

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"net/url"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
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

// Template belongs to one package and one schema. Defer Close in TestMain.
// Only the seed is reused. Each clone still has its own data and advisory locks.
type Template struct {
	mu          sync.Mutex
	admin, name string
	ready       bool
}

// Clone runs prepare once on an empty database before copying it. All
// connections opened by prepare must be closed before it returns.
func (t *Template) Clone(tb testing.TB, prepare func(string)) string {
	tb.Helper()
	admin := server(tb)
	name := t.seed(tb, admin, prepare)
	return create(tb, admin, name)
}

func (t *Template) seed(tb testing.TB, admin string, prepare func(string)) string {
	tb.Helper()
	t.mu.Lock()
	defer t.mu.Unlock()
	if t.name == "" {
		t.admin, t.name = admin, databaseName()
		execute(tb, admin, "CREATE DATABASE "+t.name)
		prepare(databaseURL(tb, admin, t.name))
		t.ready = true
	}
	if !t.ready || admin != t.admin {
		tb.Fatal("database template unavailable or test server changed")
	}
	return t.name
}

// Close drops the seed after the package's tests have finished.
func (t *Template) Close() {
	if t.name != "" {
		if err := exec(t.admin, drop(t.name)); err != nil {
			panic(err)
		}
	}
}

func server(tb testing.TB) string {
	tb.Helper()
	admin := os.Getenv(URLEnv)
	if admin == "" {
		if os.Getenv(RequiredEnv) == "1" {
			tb.Fatalf("%s is not set and %s=1: this run must not skip database tests", URLEnv, RequiredEnv)
		}
		tb.Skipf("set %s to a disposable Postgres 16 server (see `make check`)", URLEnv)
	}
	return admin
}

func databaseName() string {
	suffix := make([]byte, 8)
	rand.Read(suffix)
	return "t_" + hex.EncodeToString(suffix)
}

func databaseURL(tb testing.TB, admin, name string) string {
	tb.Helper()
	parsed, err := url.Parse(admin)
	if err != nil {
		tb.Fatalf("parse %s: %v", URLEnv, err)
	}
	parsed.Path = "/" + name
	return parsed.String()
}

func create(tb testing.TB, admin, seed string) string {
	tb.Helper()
	name := databaseName()
	statement := "CREATE DATABASE " + name
	if seed != "" {
		statement += " TEMPLATE " + seed
	}
	execute(tb, admin, statement)
	tb.Cleanup(func() { execute(tb, admin, drop(name)) })
	return databaseURL(tb, admin, name)
}

func drop(name string) string {
	return "DROP DATABASE IF EXISTS " + name + " WITH (FORCE)"
}

func execute(tb testing.TB, admin, statement string) {
	tb.Helper()
	if err := exec(admin, statement); err != nil {
		tb.Fatal(err)
	}
}

func exec(admin, statement string) error {
	ctx, cancel := context.WithTimeout(context.Background(), setupLimit)
	defer cancel()
	conn, err := pgx.Connect(ctx, admin)
	if err != nil {
		return fmt.Errorf("connect to %s: %w", URLEnv, err)
	}
	_, err = conn.Exec(ctx, statement)
	closeErr := conn.Close(ctx)
	if err != nil {
		return fmt.Errorf("%s: %w", statement, err)
	}
	return closeErr
}
