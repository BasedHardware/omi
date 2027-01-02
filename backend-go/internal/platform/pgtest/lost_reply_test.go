package pgtest

import (
	"context"
	"fmt"
	"net/url"
	"regexp"
	"runtime"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/lostreply"
)

// failingTB records a failure and its cleanups instead of failing the real test.
type failingTB struct {
	testing.TB
	failure  string
	cleanups []func()
}

func (f *failingTB) Cleanup(cleanup func()) { f.cleanups = append(f.cleanups, cleanup) }

func (f *failingTB) Fatal(args ...any) {
	f.failure = fmt.Sprint(args...)
	runtime.Goexit()
}

// The server can create a database whose reply never arrives. The failed call must still drop it.
func TestALostCreateReplyLeavesNoDatabase(t *testing.T) {
	t.Parallel()
	admin := server(t)
	lossy := func(t *testing.T) string {
		t.Helper()
		parsed, err := url.Parse(admin)
		if err != nil {
			t.Fatal(err)
		}
		parsed.Host, _ = lostreply.Proxy(t, parsed.Host, "CREATE DATABASE")
		return parsed.String()
	}
	t.Run("copy", func(t *testing.T) {
		t.Parallel()
		tb, lossyAdmin := &failingTB{TB: t}, lossy(t)
		done := make(chan struct{})
		go func() {
			defer close(done)
			create(tb, lossyAdmin, "")
		}()
		<-done
		name := regexp.MustCompile("t_[0-9a-f]{16}").FindString(tb.failure)
		if name == "" {
			t.Fatalf("no failed create: %q", tb.failure)
		}
		awaitCreate(t, admin, name)
		for _, cleanup := range tb.cleanups {
			cleanup()
		}
		if exists(t, admin, name) {
			t.Error("the copy was left behind")
		}
	})
	t.Run("template", func(t *testing.T) {
		t.Parallel()
		template := NewTemplate(func(context.Context, string) error { return nil })
		template.create(lossy(t))
		if template.err == nil || template.name == "" {
			t.Fatalf("template %q, error %v", template.name, template.err)
		}
		awaitCreate(t, admin, template.name)
		if err := template.Drop(); err != nil {
			t.Fatal(err)
		}
		if exists(t, admin, template.name) {
			t.Error("the template was left behind")
		}
	})
}

// awaitCreate waits for the server to finish the create. A slow server sees the client's
// cancellation first and then has nothing to leave behind, which is logged.
func awaitCreate(t *testing.T, admin, name string) {
	t.Helper()
	const running = "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE state='active' AND query LIKE 'CREATE DATABASE ' || $1 || '%')"
	for ask(t, admin, running, name) {
		time.Sleep(10 * time.Millisecond)
	}
	if !exists(t, admin, name) {
		t.Log("the server canceled the create")
	}
}

func exists(t *testing.T, admin, name string) bool {
	t.Helper()
	return ask(t, admin, "SELECT EXISTS (SELECT FROM pg_database WHERE datname=$1)", name)
}

func ask(t *testing.T, admin, query, name string) (answer bool) {
	t.Helper()
	conn, err := pgx.Connect(t.Context(), admin)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := conn.Close(context.Background()); err != nil {
			t.Error(err)
		}
	}()
	if err := conn.QueryRow(t.Context(), query, name).Scan(&answer); err != nil {
		t.Fatal(err)
	}
	return answer
}
