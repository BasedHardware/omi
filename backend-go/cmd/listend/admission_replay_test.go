package main

import (
	"context"
	"net"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestListenRefusalsThroughPython(t *testing.T) {
	runPythonRelay(t, "admission.py", 100)
}

func TestDefaultRelayThroughPython(t *testing.T) {
	runPythonRelay(t, "relay.py", 0)
}

func runPythonRelay(t *testing.T, script string, percent float64) {
	t.Helper()
	python := os.Getenv("LISTEND_TEST_PYTHON")
	if python == "" {
		t.Skip("set LISTEND_TEST_PYTHON to the backend interpreter")
	}
	store := docstoretest.Open(t)
	redistest.Open(t, os.Getenv)
	project := strings.Split(store.Raw.Doc("a/b").Path, "/")[1]
	listener, err := net.ListenTCP("tcp4", &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	defer closeQuietly(listener)
	fd, err := listener.File()
	if err != nil {
		t.Fatal(err)
	}
	defer closeQuietly(fd)
	upstream := url.URL{Scheme: "ws", Host: listener.Addr().String()}
	s, registry, err := newServer(config{upstream: upstream}, nil)
	if err != nil {
		t.Fatal(err)
	}
	s.percent = percent
	edge := httptest.NewServer(s.routes(registry))
	defer func() { s.startDrain(); edge.Close(); s.sessions.Wait() }()

	ctx, cancel := context.WithTimeout(t.Context(), 60*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, python, "testdata/"+script, project, wsURL(edge.URL))
	cmd.ExtraFiles = []*os.File{fd}
	cmd.Env = []string{"PATH=" + os.Getenv("PATH"), "FIRESTORE_EMULATOR_HOST=" + os.Getenv("FIRESTORE_EMULATOR_HOST"), "REDIS_TEST_ADDR=" + os.Getenv("REDIS_TEST_ADDR"), "REDIS_TEST_PASSWORD=" + os.Getenv("REDIS_TEST_PASSWORD"), "PYTHONDONTWRITEBYTECODE=1"}
	if out, runErr := cmd.CombinedOutput(); runErr != nil {
		t.Fatalf("Python %s: %v\n%s", script, runErr, out)
	}
}
