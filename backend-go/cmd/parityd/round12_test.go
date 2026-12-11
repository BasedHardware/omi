package main

import (
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/tools/parity/kit"
)

func TestRoundTwelveDraftMounts(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	k := &Kit{
		Docs: bench.Store, Redis: redistest.Open(t, os.Getenv), Clock: clock.Fixed{T: time.Unix(1, 0).UTC()}, IDs: kit.NewIDs(1),
		Faults: kit.NewFaults(nil), Background: &sync.WaitGroup{},
		Log: slog.New(slog.NewTextHandler(io.Discard, nil)),
	}
	for unit, count := range map[string]int{
		"authsession": 5, "developer-api": 17, "integrations": 13, "task-integrations": 8,
		"insights": 9, "support-admin": 12, "chat-sessions": 9, "screen-frames": 17,
	} {
		t.Run(unit, func(t *testing.T) {
			t.Parallel()
			factory, ok := registered[unit]
			if !ok {
				t.Fatal("unit is absent from the parityd registry")
			}
			mount, err := factory(k)
			if err != nil {
				t.Fatal(err)
			}
			if len(mount.Routes) != count {
				t.Fatalf("registered %d routes, want %d", len(mount.Routes), count)
			}
			reply := httptest.NewRecorder()
			mount.Handler.ServeHTTP(reply, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/__no_such_route", nil))
			if reply.Code != http.StatusNotFound {
				t.Fatalf("shell did not mount: HTTP %d, %s", reply.Code, reply.Body.String())
			}
		})
	}
}
