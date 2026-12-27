package apidreplay

import (
	"context"
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func TestAppSummaryPython(t *testing.T) {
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
