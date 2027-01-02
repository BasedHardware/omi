package pgtest

import (
	"context"
	"errors"
	"fmt"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

// buildLimit bounds building a template: every migration, once per package.
const buildLimit = 2 * time.Minute

// Template is a database that is built once and then copied for each test, so that a package
// whose tests all start from the same migrated schema runs its migrations once. Every copy is
// a whole database of its own, exactly as isolated as one from New.
type Template struct {
	build func(ctx context.Context, url string) error

	once  sync.Once
	admin string
	name  string
	err   error
}

// NewTemplate returns a template that the first test to use it builds: build gets the URL of
// an empty database and must close its own connections before it returns. Keep the template in
// a package variable and call Drop from TestMain.
func NewTemplate(build func(ctx context.Context, url string) error) *Template {
	return &Template{build: build}
}

// New creates a copy of the template and returns its URL. Like the package's New, it drops
// the copy when the test ends, and skips or fails when there is no server.
func (p *Template) New(tb testing.TB) string {
	tb.Helper()
	admin := server(tb)
	p.once.Do(func() { p.create(admin) })
	if p.err != nil {
		tb.Fatalf("build the template database: %v", p.err)
	}
	return create(tb, admin, " TEMPLATE "+p.name)
}

// Drop removes the template. It does nothing when no test used it.
func (p *Template) Drop() error {
	if p.name == "" {
		return nil
	}
	return run(p.admin, "DROP DATABASE IF EXISTS "+p.name+" WITH (FORCE)")
}

func (p *Template) create(admin string) {
	// A build that panics or exits the test must not look like a finished one.
	p.err = errors.New("the build did not finish")
	name, err := newName()
	if err != nil {
		p.err = err
		return
	}
	// Drop must know the name first: a lost reply can report a database that exists as failed.
	p.admin, p.name = admin, name
	if err = run(admin, "CREATE DATABASE "+name); err != nil {
		p.err = err
		return
	}
	url, err := databaseURL(admin, name)
	if err != nil {
		p.err = err
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), buildLimit)
	defer cancel()
	if err = p.build(ctx, url); err != nil {
		p.err = err
		return
	}
	// Postgres refuses to copy a database that has a connection. From here on nothing can
	// open one, so a test can neither change the template nor block the next copy.
	p.err = run(admin, "ALTER DATABASE "+name+" WITH ALLOW_CONNECTIONS false")
}

// server returns the admin URL. Without one the test is skipped, or fails when RequiredEnv is 1.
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

// create makes one database that lives as long as the test.
func create(tb testing.TB, admin, options string) string {
	tb.Helper()
	name, err := newName()
	if err != nil {
		tb.Fatal(err)
	}
	url, err := databaseURL(admin, name)
	if err != nil {
		tb.Fatal(err)
	}
	// Registered first: a lost reply can report a database that exists as failed.
	tb.Cleanup(func() {
		if dropErr := run(admin, "DROP DATABASE IF EXISTS "+name+" WITH (FORCE)"); dropErr != nil {
			tb.Fatal(dropErr)
		}
	})
	if err = run(admin, "CREATE DATABASE "+name+options); err != nil {
		tb.Fatal(err)
	}
	return url
}

// run executes one statement on its own admin connection. Database names are generated here
// from hex digits, so the statement text holds no outside input.
func run(admin, statement string) error {
	ctx, cancel := context.WithTimeout(context.Background(), setupLimit)
	defer cancel()
	conn, err := pgx.Connect(ctx, admin)
	if err != nil {
		return fmt.Errorf("connect to %s: %w", URLEnv, err)
	}
	if _, err = conn.Exec(ctx, statement); err != nil {
		return errors.Join(fmt.Errorf("%s: %w", statement, err), conn.Close(ctx))
	}
	return conn.Close(ctx)
}
