// Package providertest is a fake OpenAI-compatible provider on loopback for tests. It
// answers from a script and records every call, so a test can count paid dispatches.
package providertest

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"
)

// Reply is one scripted response.
type Reply struct {
	Status int
	Body   string
	Header map[string]string
	// Delay is waited before answering, or until the caller gives up.
	Delay time.Duration
}

// Call is one request the fake received.
type Call struct {
	Path          string
	Authorization string
	Body          string
}

// Fake is the provider. The zero script answers every call with Default.
type Fake struct {
	URL string

	mu      sync.Mutex
	script  []Reply
	Default Reply
	calls   []Call
}

// Start runs the fake until the test ends.
func Start(tb testing.TB, fallback Reply, script ...Reply) *Fake {
	tb.Helper()
	fake := &Fake{script: script, Default: fallback}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fake.serve(tb, w, r)
	}))
	tb.Cleanup(server.Close)
	fake.URL = server.URL
	return fake
}

func (f *Fake) serve(tb testing.TB, w http.ResponseWriter, r *http.Request) {
	tb.Helper()
	body, err := io.ReadAll(r.Body)
	if err != nil {
		if r.Context().Err() == nil {
			tb.Error(err)
		}
		http.Error(w, "request body unavailable", http.StatusBadRequest)
		return
	}
	f.mu.Lock()
	f.calls = append(f.calls, Call{Path: r.URL.Path, Authorization: r.Header.Get("Authorization"), Body: string(body)})
	reply := f.Default
	if len(f.script) > 0 {
		reply, f.script = f.script[0], f.script[1:]
	}
	f.mu.Unlock()
	if reply.Delay > 0 {
		// Wait out the delay, or stop when the caller gives up.
		wait, cancel := context.WithTimeout(r.Context(), reply.Delay)
		<-wait.Done()
		cancel()
		if r.Context().Err() != nil {
			return
		}
	}
	for name, value := range reply.Header {
		w.Header().Set(name, value)
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(reply.Status)
	if _, writeErr := io.WriteString(w, reply.Body); writeErr != nil && r.Context().Err() == nil {
		tb.Error(writeErr)
	}
}

// Calls returns the requests received so far.
func (f *Fake) Calls() []Call {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]Call(nil), f.calls...)
}

// ChatCompletion is a well-formed chat completion body with usage.
const ChatCompletion = `{"id":"chatcmpl-fake","object":"chat.completion","created":1,"model":"provider-model",` +
	`"choices":[{"index":0,"message":{"role":"assistant","content":"synthetic answer"},"finish_reason":"stop"}],` +
	`"usage":{"prompt_tokens":11,"completion_tokens":7,"total_tokens":18}}`

// Embeddings is a well-formed embeddings body with usage.
const Embeddings = `{"object":"list","data":[{"object":"embedding","index":0,"embedding":[0.25,-0.5]}],` +
	`"model":"provider-embedding","usage":{"prompt_tokens":3,"total_tokens":3}}`
