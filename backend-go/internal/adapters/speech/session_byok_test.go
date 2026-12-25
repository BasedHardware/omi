package speech

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

const (
	byokManagedKey = "managed-session-key"
	byokOwnerKey   = "owner-secret-must-not-leak"
)

// TestReservedSendsRefuseOwnerKeysWithoutNetworkOrLeak pins the session BYOK
// contract: Python's batch route never sends audio with a customer key, so a
// reserved send that asks for one is refused before any request leaves the
// process, is reported as unbilled, and its error names a closed cause only.
func TestReservedSendsRefuseOwnerKeysWithoutNetworkOrLeak(t *testing.T) {
	t.Parallel()
	var requests atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		requests.Add(1)
		w.WriteHeader(http.StatusInternalServerError)
	}))
	defer server.Close()
	modulate := &Modulate{endpoint: server.URL + modulatePath, key: byokManagedKey, http: server.Client()}
	soniox := &ReservedSoniox{origin: server.URL, key: byokManagedKey, http: server.Client(), clock: clock.Fixed{}, staging: &memoryStaging{}}
	a := queuetest.Admitting(t, "owner")
	for _, owner := range []string{byokOwnerKey, "", "bad key\n"} {
		in := Request{Audio: []byte("RIFF synthetic audio"), UseOwnerKey: true, OwnerKey: owner}
		_, modulateErr := modulate.SendReserved(t.Context(), a, in)
		_, sonioxErr := soniox.SendReserved(t.Context(), a, in)
		for name, err := range map[string]error{"modulate": modulateErr, "soniox": sonioxErr} {
			if err == nil || ReservedSendMayBePaid(err) {
				t.Fatalf("%s owner-key send = %v, want an unbilled refusal", name, err)
			}
			// The whole message is a closed cause, so no key or vendor text can ride along.
			if msg := err.Error(); msg != string(CauseOwnerKey) && msg != string(CauseInput) {
				t.Fatalf("%s owner-key send error = %q, want a closed owner-key or input cause", name, msg)
			}
			for _, secret := range []string{byokOwnerKey, byokManagedKey} {
				if strings.Contains(err.Error(), secret) {
					t.Fatalf("%s error leaks a credential: %q", name, err)
				}
			}
		}
	}
	if got := requests.Load(); got != 0 {
		t.Fatalf("owner-key sends reached the vendor %d times", got)
	}
}

// TestReservedSendsUseTheManagedCredential proves a BYOK-funded session chunk,
// which the worker sends exactly like a platform one, authenticates with the
// managed key and never with any owner key.
func TestReservedSendsUseTheManagedCredential(t *testing.T) {
	t.Parallel()
	var seen, removed atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		seen.Add(1)
		got := r.Header.Get("X-API-Key") + r.Header.Get("Authorization")
		if got != byokManagedKey && got != "Bearer "+byokManagedKey {
			t.Errorf("%s %s authenticated with %q", r.Method, r.URL.Path, got)
		}
		w.Header().Set("Content-Type", "application/json")
		var body string
		switch r.Method + " " + r.URL.Path {
		case "POST " + modulatePath:
			body = `{"duration_ms":1000,"utterances":[{"text":"hi","start_ms":0,"duration_ms":500,"speaker":1}]}`
		case "POST /files":
			body = `{"id":"6d644ac2-4406-4c0c-9216-f42c460f3138"}`
		case "POST /transcriptions":
			body = `{"id":"0b8a1c1e-58c7-4d65-9d44-8f1b0f0e6d11","status":"completed"}`
		case "GET /transcriptions/0b8a1c1e-58c7-4d65-9d44-8f1b0f0e6d11/transcript":
			body = `{"text":"hi","tokens":[{"text":"hi","start_ms":0,"end_ms":500,"speaker":"1","is_final":true}]}`
		default:
			if r.Method == http.MethodDelete {
				removed.Add(1)
			}
			w.WriteHeader(http.StatusNoContent)
			return
		}
		if _, writeErr := w.Write([]byte(body)); writeErr != nil {
			t.Errorf("write %s %s: %v", r.Method, r.URL.Path, writeErr)
		}
	}))
	defer server.Close()
	a := queuetest.Admitting(t, "owner")
	in := Request{Audio: []byte("RIFF synthetic audio"), Language: "en", OwnerKey: byokOwnerKey}
	modulate := &Modulate{endpoint: server.URL + modulatePath, key: byokManagedKey, http: server.Client()}
	if got, err := modulate.SendReserved(t.Context(), a, in); err != nil || len(got.Utterances) != 1 {
		t.Fatalf("modulate managed send = %+v, %v", got, err)
	}
	staging := &memoryStaging{}
	soniox := &ReservedSoniox{origin: server.URL, key: byokManagedKey, http: server.Client(), clock: clock.Fixed{}, staging: staging}
	got, err := soniox.SendReserved(t.Context(), a, in)
	if err != nil || len(got.Utterances) != 1 {
		t.Fatalf("soniox managed send = %+v, %v", got, err)
	}
	if removed.Load() != 0 || got.Release == nil {
		t.Fatal("Soniox must leave cleanup to the receipt holder")
	}
	if held := staging.held(); len(held) != 2 {
		t.Fatalf("both remote paths must be durable before release: %v", held)
	}
	got.Release()
	if removed.Load() != 2 || len(staging.held()) != 0 {
		t.Fatalf("expected both transcription and file cleanup, still held %v", staging.held())
	}
	if seen.Load() < 2 {
		t.Fatalf("vendor saw %d requests", seen.Load())
	}
}
