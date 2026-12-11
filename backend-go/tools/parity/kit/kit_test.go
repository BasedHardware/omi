package kit

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

// The first two ids of seed 7, computed with the recorder's parity_id.
const (
	pythonID71 = "743d9cb7-e263-40cb-80c9-0716acc2c5bc"
	pythonID72 = "5e8764b0-c906-4bfd-90ea-71de9d0a8789"
)

func TestIDsMatchThePythonRecorder(t *testing.T) {
	t.Parallel()
	ids := NewIDs(7)
	first, second := ids.UUID(), ids.UUID()
	if first != pythonID71 || second != pythonID72 {
		t.Errorf("ids %s %s, want %s %s", first, second, pythonID71, pythonID72)
	}
	if again := NewIDs(7).UUID(); again != first {
		t.Errorf("the same seed gave %s then %s", first, again)
	}
	if other := NewIDs(8).UUID(); other == first {
		t.Error("another seed gave the same id")
	}
}

func TestFaultFiresOnceOnItsCallIndex(t *testing.T) {
	t.Parallel()
	faults := NewFaults([]Fault{{Port: "store.put", Nth: 2, Fault: "transient"}})
	if err := faults.At("store.put"); err != nil {
		t.Fatalf("call 1: %v", err)
	}
	if err := faults.At("store.get"); err != nil {
		t.Fatalf("another port: %v", err)
	}
	if err := faults.At("store.put"); !errors.Is(err, ErrTransient) {
		t.Fatalf("call 2: %v, want ErrTransient", err)
	}
	if err := faults.At("store.put"); err != nil {
		t.Fatalf("call 3: %v", err)
	}
	if calls := faults.Calls(); calls["store.put"] != 3 || calls["store.get"] != 1 {
		t.Errorf("calls = %v", calls)
	}
}

func TestCrashAbortsTheResponseAndOtherPanicsPassThrough(t *testing.T) {
	t.Parallel()
	faults := NewFaults([]Fault{{Port: "store.put", Nth: 1, Fault: "crash"}})
	reached := false
	handler := CrashGuard(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		if err := faults.At("store.put"); err != nil {
			t.Errorf("a crash returned %v", err)
		}
		reached = true
		w.WriteHeader(http.StatusOK)
	}))
	server := httptest.NewServer(handler)
	defer server.Close()
	request := func() (*http.Response, error) {
		req, err := http.NewRequestWithContext(t.Context(), http.MethodGet, server.URL, nil)
		if err != nil {
			t.Fatal(err)
		}
		return server.Client().Do(req)
	}
	if resp, err := request(); err == nil {
		t.Errorf("the crashed request answered %d", resp.StatusCode)
		if closeErr := resp.Body.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	}
	if reached {
		t.Error("code after the crash point ran")
	}
	resp, err := request()
	if err != nil {
		t.Fatalf("the redelivered request failed: %v", err)
	}
	if err := resp.Body.Close(); err != nil {
		t.Error(err)
	}
	if !reached || resp.StatusCode != http.StatusOK {
		t.Errorf("redelivery: reached=%v status=%d", reached, resp.StatusCode)
	}

	other := CrashGuard(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { panic("a bug") }))
	defer func() {
		if recovered := recover(); recovered != "a bug" {
			t.Errorf("recovered %v, want the handler's own panic", recovered)
		}
	}()
	other.ServeHTTP(httptest.NewRecorder(), httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/", nil))
}

func TestQuietWaitsForBackgroundWorkAndGivesUp(t *testing.T) {
	t.Parallel()
	var group sync.WaitGroup
	release := make(chan struct{})
	group.Go(func() { <-release })
	if Quiet(t.Context(), &group, 20*time.Millisecond) {
		t.Error("quiet while a task was running")
	}
	cancelled, cancel := context.WithCancel(t.Context())
	cancel()
	if Quiet(cancelled, &group, time.Minute) {
		t.Error("quiet after the request was cancelled")
	}
	close(release)
	if !Quiet(t.Context(), &group, 5*time.Second) {
		t.Error("not quiet after the task finished")
	}
}

func TestLoopbackRefusesNamesAndOtherHosts(t *testing.T) {
	t.Parallel()
	for endpoint, want := range map[string]bool{
		"127.0.0.1:8080": true, "[::1]:8080": true, "http://127.0.0.1:9/v1": true, "https://127.0.0.2:1": true,
		"localhost:8080": false, "10.0.0.5:8080": false, "127.0.0.1": false, "api.omi.me:443": false, "": false,
		"http://127.0.0.1.example.com:80": false,
	} {
		if got := Loopback(endpoint); got != want {
			t.Errorf("Loopback(%q) = %v, want %v", endpoint, got, want)
		}
	}
}

func TestTheKitRefusesToStartWithACredentialOrAnEndpointThatIsNotLoopback(t *testing.T) {
	t.Parallel()
	safe := func() map[string]string {
		return map[string]string{
			"-listen": "127.0.0.1:0", "-firestore-emulator": "127.0.0.1:8080", "-redis": "127.0.0.1:6379",
			"-provider llm.chat": "http://127.0.0.1:9000",
		}
	}
	none := func(string) string { return "" }
	if err := RefuseUnsafe(safe(), none); err != nil {
		t.Fatalf("a loopback-only configuration was refused: %v", err)
	}
	for _, name := range CredentialVariables() {
		getenv := func(asked string) string {
			if asked == name {
				return "/path/to/key.json"
			}
			return ""
		}
		if err := RefuseUnsafe(safe(), getenv); err == nil || !strings.Contains(err.Error(), name) {
			t.Errorf("%s set: %v", name, err)
		}
	}
	for flag, unsafe := range map[string]string{
		"-listen": "0.0.0.0:8080", "-firestore-emulator": "firestore.googleapis.com:443", "-redis": "localhost:6379",
		"-provider llm.chat": "https://api.openai.com", "-provider webhook": "https://api.omi.me",
	} {
		endpoints := safe()
		endpoints[flag] = unsafe
		if err := RefuseUnsafe(endpoints, none); err == nil || !strings.Contains(err.Error(), flag) {
			t.Errorf("%s=%s: %v", flag, unsafe, err)
		}
	}
}
