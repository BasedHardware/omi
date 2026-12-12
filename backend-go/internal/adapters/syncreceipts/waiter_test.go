package syncreceipts_test

import (
	"context"
	"errors"
	"net"
	"os"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type fixture struct {
	redis  *redisx.Client
	owner  string
	call   apix.Call
	waiter syncreceipts.Waiter
}

func open(t *testing.T, stage string) fixture {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	owner := redistest.Unique(t, "owner")
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: owner}})
	return fixture{redis, owner, c, syncreceipts.Waiter{Redis: redis, Clock: clock.System{}, Stage: stage, Window: 2 * time.Second}}
}

// note is Python's leave_receipt_note.
func (f fixture) note(t *testing.T, key string) {
	t.Helper()
	if err := f.redis.SetEX(t.Context(), key, "1", time.Hour); err != nil {
		t.Fatal(err)
	}
}

func TestANoteLeftBeforeTheWaitAnswersAtOnce(t *testing.T) {
	for _, stage := range []string{"", "prod", "dev"} {
		f := open(t, stage)
		prefix := ""
		if stage == "dev" {
			prefix = "dev:"
		}
		f.note(t, prefix+"sync_receipt_done:"+f.owner+":bp_b")
		start := time.Now()
		got, err := f.waiter.Wait(t.Context(), f.call, []string{"bp_a", "bp_b", "bp_c"})
		if err != nil || !slices.Equal(got, []string{"bp_b"}) || time.Since(start) > time.Second {
			t.Fatal(stage, got, err)
		}
	}
}

func TestAPublishedCompletionWakesTheWait(t *testing.T) {
	f := open(t, "")
	done := make(chan []string, 1)
	go func() {
		got, err := f.waiter.Wait(t.Context(), f.call, []string{"bp_a", "bp_b"})
		if err != nil {
			t.Error(err)
		}
		done <- got
	}()
	// Publish until the waiter has subscribed; a foreign job and another owner's job never wake it.
	deadline := time.After(5 * time.Second)
	for {
		for _, msg := range [][2]string{{f.owner, "bp_other"}, {"someone", "bp_b"}, {f.owner, "bp_b"}} {
			if _, err := f.redis.Do(t.Context(), "PUBLISH", "sync_receipt_ready:"+msg[0], msg[1]); err != nil {
				t.Fatal(err)
			}
		}
		select {
		case got := <-done:
			if !slices.Equal(got, []string{"bp_b"}) {
				t.Fatal(got)
			}
			return
		case <-time.After(20 * time.Millisecond):
		case <-deadline:
			t.Fatal("no wake")
		}
	}
}

func TestNothingFinishedAnswersEmptyAtTheWindowDrainOrDisconnect(t *testing.T) {
	f := open(t, "")
	f.waiter.Window = 100 * time.Millisecond
	got, err := f.waiter.Wait(t.Context(), f.call, []string{"bp_a"})
	if err != nil || got == nil || len(got) != 0 {
		t.Fatal("window", got, err)
	}

	f.waiter.Window = 0 // The Python bound: only the drain or the request ends it here.
	drain := make(chan struct{})
	close(drain)
	f.waiter.Drain = drain
	start := time.Now()
	got, err = f.waiter.Wait(t.Context(), f.call, []string{"bp_a"})
	if err != nil || len(got) != 0 || time.Since(start) > time.Second {
		t.Fatal("drain", got, err)
	}

	f.waiter.Drain = nil
	ctx, cancel := context.WithTimeout(t.Context(), 100*time.Millisecond)
	defer cancel()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: f.owner}})
	got, err = f.waiter.Wait(ctx, c, []string{"bp_a"})
	if err != nil || len(got) != 0 {
		t.Fatal("disconnect", got, err)
	}
}

func TestAnIncompleteWaiterIsUnavailableNotAPanic(t *testing.T) {
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	for _, w := range []syncreceipts.Waiter{{}, {Clock: clock.System{}}} {
		if _, err := w.Wait(t.Context(), c, []string{"bp_a"}); err == nil || errors.Is(err, api.ErrTransportDown) {
			t.Fatal(err)
		}
	}
}

func TestRedisDownIsTheTransportFallback(t *testing.T) {
	redis, err := redisx.New(redisx.Config{Addr: closedAddr(t)})
	if err != nil {
		t.Fatal(err)
	}
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	w := syncreceipts.Waiter{Redis: redis, Clock: clock.System{}}
	if _, err := w.Wait(t.Context(), c, []string{"bp_a"}); !errors.Is(err, api.ErrTransportDown) {
		t.Fatal(err)
	}
}

func TestAMissingSubscriptionConfirmationIsUnavailable(t *testing.T) {
	redis, err := redisx.New(redisx.Config{Addr: silentAddr(t)})
	if err != nil {
		t.Fatal(err)
	}
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	w := syncreceipts.Waiter{Redis: redis, Clock: clock.System{}}
	start := time.Now()
	_, err = w.Wait(t.Context(), c, []string{"bp_a"})
	if err == nil || errors.Is(err, api.ErrTransportDown) || time.Since(start) > syncreceipts.AckTimeout+time.Second {
		t.Fatal(err, time.Since(start))
	}
}

// silentAddr is a server that accepts a connection and never answers.
func silentAddr(t *testing.T) string {
	t.Helper()
	var lc net.ListenConfig
	l, err := lc.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	held := make(chan net.Conn, 1)
	go func() {
		if conn, acceptErr := l.Accept(); acceptErr == nil {
			held <- conn
		}
	}()
	t.Cleanup(func() {
		if closeErr := l.Close(); closeErr != nil {
			t.Error(closeErr)
		}
		select {
		case conn := <-held:
			if closeErr := conn.Close(); closeErr != nil {
				t.Error(closeErr)
			}
		default:
		}
	})
	return l.Addr().String()
}

// closedAddr is an address nothing listens on.
func closedAddr(t *testing.T) string {
	t.Helper()
	var lc net.ListenConfig
	l, err := lc.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	addr := l.Addr().String()
	if err := l.Close(); err != nil {
		t.Fatal(err)
	}
	return addr
}
