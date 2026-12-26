package syncreceipts_test

import (
	"context"
	"errors"
	"fmt"
	"net"
	"os"
	"runtime"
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
	return openWith(t, redistest.Open(t, os.Getenv), stage)
}

// openWith runs a hub on redis until the test ends and waits for its subscription.
func openWith(t *testing.T, redis *redisx.Client, stage string) fixture {
	t.Helper()
	owner := redistest.Unique(t, "owner")
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: owner}})
	hub := runHub(t, redis, stage)
	return fixture{redis, owner, c, syncreceipts.Waiter{Redis: redis, Hub: hub, Clock: clock.System{}, Stage: stage, Window: 2 * time.Second}}
}

func runHub(t *testing.T, redis *redisx.Client, stage string) *syncreceipts.Hub {
	t.Helper()
	hub := syncreceipts.NewHub(redis, stage, clock.System{})
	ctx, cancel := context.WithCancel(t.Context())
	done := make(chan struct{})
	go func() { hub.Run(ctx); close(done) }()
	t.Cleanup(func() { cancel(); <-done })
	awaitSubscription(t, hub)
	return hub
}

func awaitSubscription(t *testing.T, hub *syncreceipts.Hub) {
	t.Helper()
	for deadline := time.Now().Add(5 * time.Second); !hub.Subscribed(); time.Sleep(10 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatal("hub never subscribed")
		}
	}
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

// Wait arms the timeout only after subscribing and reading the Redis notes.
type waitClock struct {
	clock.System
	armed chan struct{}
}

func (c waitClock) After(d time.Duration) <-chan time.Time {
	timeout := c.System.After(d)
	c.armed <- struct{}{}
	return timeout
}

func parked(t *testing.T, w *syncreceipts.Waiter, n int) func() {
	t.Helper()
	armed := make(chan struct{}, n)
	w.Clock = waitClock{armed: armed}
	return func() {
		t.Helper()
		deadline := time.After(5 * time.Second)
		for i := range n {
			select {
			case <-armed:
			case <-deadline:
				t.Fatalf("only %d of %d waits parked", i, n)
			}
		}
	}
}

func TestAPublishedCompletionWakesTheWait(t *testing.T) {
	f := open(t, "")
	ready := parked(t, &f.waiter, 1)
	done := make(chan []string, 1)
	go func() {
		got, err := f.waiter.Wait(t.Context(), f.call, []string{"bp_a", "bp_b"})
		if err != nil {
			t.Error(err)
		}
		done <- got
	}()
	ready()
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
	case <-time.After(5 * time.Second):
		t.Fatal("no wake")
	}
}

func TestNothingFinishedAnswersEmptyAtTheWindowDrainOrDisconnect(t *testing.T) {
	f := open(t, "")
	f.waiter.Clock = clock.Fixed{}
	got, err := f.waiter.Wait(t.Context(), f.call, []string{"bp_a"})
	if err != nil || got == nil || len(got) != 0 {
		t.Fatal("window", got, err)
	}

	f.waiter.Clock = clock.System{}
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
	for _, w := range []syncreceipts.Waiter{{}, {Clock: clock.System{}}, {Clock: clock.System{}, Redis: redistest.Open(t, os.Getenv)}} {
		if _, err := w.Wait(t.Context(), c, []string{"bp_a"}); err == nil || errors.Is(err, api.ErrTransportDown) {
			t.Fatal(err)
		}
	}
}

func TestRedisDownIsTheTransportFallback(t *testing.T) {
	for name, addr := range map[string]string{"closed": closedAddr(t), "silent": silentAddr(t)} {
		redis, err := redisx.New(redisx.Config{Addr: addr, CallTimeout: 200 * time.Millisecond})
		if err != nil {
			t.Fatal(err)
		}
		c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
		// The hub never subscribes, so no wait can be sure to see a wake.
		hub := syncreceipts.NewHub(redis, "", clock.System{})
		ctx, cancel := context.WithCancel(t.Context())
		done := make(chan struct{})
		go func() { hub.Run(ctx); close(done) }()
		w := syncreceipts.Waiter{Redis: redis, Hub: hub, Clock: clock.System{}}
		if _, err := w.Wait(t.Context(), c, []string{"bp_a"}); !errors.Is(err, api.ErrTransportDown) {
			t.Fatal(name, err)
		}
		cancel()
		<-done
	}
}

// A wait open when the hub loses its subscription goes to the status poll: a wake may
// have been published while nothing listened.
func TestALostHubSubscriptionSendsOpenWaitsToThePoll(t *testing.T) {
	redis := redistest.Open(t, os.Getenv)
	hub := syncreceipts.NewHub(redis, "", clock.System{})
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	done := make(chan struct{})
	go func() { hub.Run(ctx); close(done) }()
	awaitSubscription(t, hub)
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: redistest.Unique(t, "owner")}})
	w := syncreceipts.Waiter{Redis: redis, Hub: hub, Clock: clock.System{}, Window: 10 * time.Second}
	ready := parked(t, &w, 1)
	answered := make(chan error, 1)
	go func() {
		_, err := w.Wait(t.Context(), c, []string{"bp_a"})
		answered <- err
	}()
	ready()
	cancel()
	<-done
	select {
	case err := <-answered:
		if !errors.Is(err, api.ErrTransportDown) {
			t.Fatal(err)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("open wait outlived the lost subscription")
	}
	if hub.Subscribed() {
		t.Fatal("hub still reports a subscription")
	}
}

// Hundreds of open waits share the hub's one subscription connection. The client allows a
// single subscription and four call connections, so a wait that needed its own connection
// would fall back instead of waking; no owner channel is subscribed on the server either.
func TestOpenWaitsShareOneSubscriptionConnection(t *testing.T) {
	cfg := redistest.Config(t, os.Getenv)
	cfg.MaxSubscriptions, cfg.MaxActive = 1, 4
	redis, err := redisx.New(cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := redis.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	f := openWith(t, redis, "")
	f.waiter.Window = 30 * time.Second
	const waits = 300
	ready := parked(t, &f.waiter, waits)
	var before, after runtime.MemStats
	runtime.GC()
	runtime.ReadMemStats(&before)
	owners := make([]string, waits)
	answers := make(chan []string, waits)
	for i := range waits {
		owners[i] = fmt.Sprintf("%s-%d", f.owner, i)
		c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: owners[i]}})
		go func() {
			got, waitErr := f.waiter.Wait(t.Context(), c, []string{"bp_a", "bp_b"})
			if waitErr != nil {
				t.Error(waitErr)
			}
			answers <- got
		}()
	}
	ready()
	runtime.ReadMemStats(&after)
	t.Logf("%d open waits: %.1f KiB heap each", waits, float64(after.HeapAlloc-before.HeapAlloc)/waits/1024)
	numsub, err := redis.Do(t.Context(), "PUBSUB", "NUMSUB", "sync_receipt_ready:"+owners[0], "sync_receipt_ready:"+owners[waits-1])
	if err != nil || len(numsub.Items) != 4 || numsub.Items[1].Int != 0 || numsub.Items[3].Int != 0 {
		t.Fatalf("owner channels subscribed: %+v %v", numsub, err)
	}
	for _, owner := range owners {
		if _, err := redis.Do(t.Context(), "PUBLISH", "sync_receipt_ready:"+owner, "bp_b"); err != nil {
			t.Fatal(err)
		}
	}
	for range waits {
		select {
		case got := <-answers:
			if !slices.Equal(got, []string{"bp_b"}) {
				t.Fatal(got)
			}
		case <-time.After(10 * time.Second):
			t.Fatal("a wait missed its wake")
		}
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

func TestWorkerNoteAnswersALateProductionWait(t *testing.T) {
	f := open(t, "prod")
	id := "bp_go_" + fmt.Sprintf("%064x", 1)
	if err := syncreceipts.Publish(t.Context(), f.redis, "prod", f.owner, id); err != nil {
		t.Fatal(err)
	}
	got, err := f.waiter.Wait(t.Context(), f.call, []string{id})
	if err != nil || !slices.Equal(got, []string{id}) {
		t.Fatal(got, err)
	}
	if _, ok, err := f.redis.Get(t.Context(), "prod:sync_receipt_done:"+f.owner+":"+id); err != nil || ok {
		t.Fatal("production must not have a stage prefix")
	}
}
