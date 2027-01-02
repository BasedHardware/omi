package apidreplay

import (
	"context"
	"net/http"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestAppSummaryPython(t *testing.T) {
	t.Parallel()
	admin, err := apix.NewAdminKey(apitest.TestAdminKey, false)
	if err != nil {
		t.Fatal(err)
	}
	replay(t, unpackCases(t, "app-summary"), func(_ *testing.T, e env) apix.Unit {
		return appscatalog.SummaryUnit(appsstore.New(e.Docs, e.Redis, e.Clock))
	}, func(d *apitest.Deps) {
		d.Auth = make(apix.Authenticators)
		d.Auth[apix.AuthAdminKey] = appsstore.AdminAuth{Admin: admin}
	})
}

// The app selection is global. Refuse a populated test Redis and only
// clean up the exact key after each serial replay.
func seedAppSummary(t *testing.T, db *redisx.Client, c parityCase) string {
	t.Helper()
	const key = "conversation_summary_app_ids"
	exists, err := db.Do(t.Context(), "EXISTS", key)
	if err != nil || exists.Int != 0 {
		t.Fatalf("need an unused app summary key: %v", err)
	}
	t.Cleanup(func() {
		if _, err := db.Do(context.WithoutCancel(t.Context()), "DEL", key); err != nil {
			t.Error(err)
		}
	})
	if members := c.Given.RedisSets[key]; len(members) != 0 {
		if _, err := db.Do(t.Context(), append([]string{"SADD", key}, members...)...); err != nil {
			t.Fatal(err)
		}
	}
	return key
}

// The shared replay checks each recorded header. Reject additions too.
func checkSummaryHeaders(t *testing.T, got http.Header, want map[string]string) {
	t.Helper()
	for name, values := range got {
		if name == "Content-Length" {
			continue
		}
		if _, ok := want[strings.ToLower(name)]; !ok || len(values) != 1 {
			t.Errorf("unexpected response header %s", name)
		}
	}
}

// Check actual set members before a JSON encoder can repair malformed bytes.
// Drop only this test's connection, never the other clients sharing Redis.
func TestAppSummaryAfterIdleDisconnect(t *testing.T) {
	ctx := t.Context()
	db := redistest.Open(t, os.Getenv)
	control := redistest.Open(t, os.Getenv)
	key := seedAppSummary(t, control, parityCase{})
	if _, err := control.Do(ctx, "SADD", key, "keep"); err != nil {
		t.Fatal(err)
	}
	store := appsstore.New(nil, db, clock.Fixed{})
	call := apitest.CallForTest(t, "admin")
	dropIdle := func() {
		t.Helper()
		client, err := db.Do(ctx, "CLIENT", "ID")
		if err != nil {
			t.Fatal(err)
		}
		killed, err := control.Do(ctx, "CLIENT", "KILL", "ID", redisx.Itoa(client.Int))
		if err != nil || killed.Int != 1 {
			t.Fatalf("drop idle connection: %v, killed %d", err, killed.Int)
		}
		time.Sleep(20 * time.Millisecond) // Let the peer's FIN reach the idle socket.
	}
	const raw, decoded = "a\xff\xffb\xe2\x82", "a\ufffd\ufffdb\ufffd"
	for _, add := range []bool{true, false} {
		dropIdle()
		id, changed, err := store.ChangeSummary(ctx, call, raw, add)
		if err != nil || !changed || id != decoded {
			t.Fatalf("add=%t: id=%q changed=%t err=%v", add, id, changed, err)
		}
		dropIdle()
		ids, err := store.SummaryApps(ctx, call)
		if err != nil || !slices.Contains(ids, "keep") || slices.Contains(ids, decoded) != add {
			t.Fatalf("add=%t: ids=%q err=%v", add, ids, err)
		}
	}
}
