package main

import (
	"bufio"
	"fmt"
	"net"
	"net/url"
	"os"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdprojection"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func TestSocketPeer(t *testing.T) {
	b := docstoretest.Open(t)
	project := strings.SplitN(b.Raw.Collection("users").Path, "/", 3)[1]
	redis := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(redis.Addr)
	if err != nil || host != "127.0.0.1" {
		t.Fatal("need loopback Redis")
	}
	cfg, err := readConfig(liveEnv(map[string]string{
		"REDIS_DB_HOST": host, "REDIS_DB_PORT": port, "REDIS_DB_PASSWORD": redis.Password,
		"FIRESTORE_PROJECT": project, "FIRESTORE_EMULATOR_HOST": os.Getenv(docstoretest.HostEnv),
	}))
	if err != nil {
		t.Fatal(err)
	}
	s, release, err := openSinks(t.Context(), cfg, newMetrics())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := release(); err != nil {
			t.Error(err)
		}
	})
	owner := pushdowner.Store{Docs: b.Store, Clock: clock.System{}}
	s.settings = fencedSettings{owner: owner, inner: s.settings}
	endpoint, err := url.Parse(os.Getenv("STORAGE_EMULATOR_HOST"))
	if err != nil || endpoint.Hostname() != "127.0.0.1" || endpoint.Scheme != "http" {
		t.Fatal("need local object emulator")
	}
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(endpoint.String()+"/storage/v1/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	objects := client.Objects
	s.custody = custodyPorts{
		writer:  newCustodian(objects, adapterConfig{privateBucket: project + "-go", encryptionSecret: "0123456789abcdef0123456789abcdef"}, owner),
		windows: newC1Windows,
		tokens:  recordStore{pushdrecord.Store{Docs: b.Store, Clock: clock.System{}, Producer: pushdrecord.Producer{Pod: "socket-test", StartedAt: 1}, Config: pushdrecord.Config{Stage: "dev", RefusedStamp: true, LedgerTTL: ledgerTTL(""), NativeWake: true}}},
		debt:    pushdprojection.Debt{Docs: b.Store, Clock: clock.System{}},
	}
	cfg.shutdownGrace = 0
	h := startHarness(t, cfg, s)
	fmt.Println("READY", h.http.URL, project)
	input := bufio.NewScanner(os.Stdin)
	for input.Scan() {
		if input.Text() == "restart" {
			h.srv.beginDrain()
			h.srv.restartSockets(t.Context(), func(c *connection) {
				c.closeFor(pushd.CloseServiceRestart, reasonShutdown)
			})
		}
		if input.Text() == "drain" {
			h.srv.beginDrain()
		}
		eventually(t, "session settled", func() bool { return h.srv.sessions() == 0 })
		ctx := t.Context()
		if input.Text() == "stop" {
			if err := h.srv.shutdown(ctx); err != nil {
				t.Fatal(err)
			}
			return
		}
		h.srv.drains.drainWork.Wait()
		fmt.Println("DONE")
	}
	if err := input.Err(); err != nil {
		t.Fatal(err)
	}
}
