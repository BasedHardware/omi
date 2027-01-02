package speech

import (
	"context"
	"errors"
	"io"
	"net"
	"net/http"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

const (
	testSonioxFile = "6d644ac2-4406-4c0c-9216-f42c460f3138"
	testSonioxJob  = "8b0d327e-6d8d-4189-8077-156789123456"
)

func TestReservedSonioxUsesItsOwnHardenedTransport(t *testing.T) {
	t.Parallel()
	client := NewReservedSoniox("synthetic", clock.System{}, nil, &memoryStaging{}, nil).http
	transport, ok := client.Transport.(*http.Transport)
	if !ok {
		t.Fatalf("transport = %T, want its own *http.Transport", client.Transport)
	}
	if client.Timeout != 0 {
		t.Fatalf("whole-request timeout %v overrides the caller's deadline", client.Timeout)
	}
	// The shared default transport has an environment proxy and no header timeout.
	if transport.Proxy != nil || transport.DialContext == nil || transport.TLSHandshakeTimeout == 0 ||
		transport.ResponseHeaderTimeout == 0 || transport.IdleConnTimeout == 0 {
		t.Fatalf("transport stages are not bounded: %+v", transport)
	}
	if err := client.CheckRedirect(nil, nil); !errors.Is(err, http.ErrUseLastResponse) {
		t.Fatalf("redirects are followed: %v", err)
	}
}

// A 30 s upload outlives the old 20 s client limit, and then the caller's own deadline
// still ends a call that never answers.
func TestReservedSonioxUploadOutlivesTwentySeconds(t *testing.T) {
	t.Parallel()
	synctest.Test(t, func(t *testing.T) {
		client := sonioxOverPipes(t, func(w http.ResponseWriter, r *http.Request) {
			switch r.Method + " " + r.URL.Path {
			case "POST /files":
				select {
				case <-time.After(30 * time.Second):
				case <-r.Context().Done():
					return
				}
				writeReply(t, w, http.StatusOK, `{"id":"`+testSonioxFile+`"}`)
			case "POST /transcriptions":
				writeReply(t, w, http.StatusOK, `{"id":"`+testSonioxJob+`","status":"completed"}`)
			case "GET /transcriptions/" + testSonioxJob + "/transcript":
				writeReply(t, w, http.StatusOK, `{"text":"","tokens":[]}`)
			default:
				w.WriteHeader(http.StatusNoContent)
			}
		})
		in := Request{Audio: []byte("fixture")}
		began := time.Now()
		got, err := client.SendReserved(t.Context(), queuetest.Admitting(t, "owner"), in)
		if err != nil || time.Since(began) != 30*time.Second {
			t.Fatalf("slow upload: %v after %v", err, time.Since(began))
		}
		got.Release()

		ctx, cancel := context.WithTimeout(t.Context(), 25*time.Second)
		defer cancel()
		began = time.Now()
		_, err = client.SendReserved(ctx, queuetest.Admitting(t, "owner"), in)
		if !errors.Is(err, context.DeadlineExceeded) || ReservedSendMayBePaid(err) || time.Since(began) != 25*time.Second {
			t.Fatalf("caller deadline: %v after %v", err, time.Since(began))
		}
	})
}

func TestReservedSonioxHungPollIsAskedAgain(t *testing.T) {
	t.Parallel()
	synctest.Test(t, func(t *testing.T) {
		var polls atomic.Int32
		client := sonioxOverPipes(t, func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path == "/transcriptions/"+testSonioxJob && polls.Add(1) == 1 {
				<-r.Context().Done() // the client gave up on this poll
				return
			}
			writeReply(t, w, http.StatusOK, `{"status":"completed","text":"","tokens":[]}`)
		})
		began := time.Now()
		_, err := client.SendReserved(t.Context(), queuetest.Admitting(t, "owner"),
			Request{Audio: []byte("fixture"), Job: "/transcriptions/" + testSonioxJob})
		// 500 ms before the first poll, its limit, then a 1 s backoff.
		if want := sonioxStepTimeout + 1500*time.Millisecond; err != nil || polls.Load() != 2 || time.Since(began) != want {
			t.Fatalf("err=%v polls=%d after %v, want %v", err, polls.Load(), time.Since(began), want)
		}
	})
}

// sonioxOverPipes is the production client, its dials replaced by in-memory connections to
// handler so that it runs on a synctest clock.
func sonioxOverPipes(t *testing.T, handler http.HandlerFunc) *ReservedSoniox {
	t.Helper()
	client := NewReservedSoniox("synthetic", clock.System{}, nil, &memoryStaging{}, nil)
	client.origin = "http://soniox.test"
	transport, ok := client.http.Transport.(*http.Transport)
	if !ok {
		t.Fatalf("transport = %T", client.http.Transport)
	}
	ln := &pipeListener{conns: make(chan net.Conn), closed: make(chan struct{})}
	transport.DialContext = func(ctx context.Context, _, _ string) (net.Conn, error) {
		near, far := net.Pipe()
		select {
		case ln.conns <- far:
			return near, nil
		case <-ctx.Done():
			return nil, ctx.Err()
		}
	}
	server := &http.Server{ReadHeaderTimeout: time.Hour, Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if _, err := io.Copy(io.Discard, r.Body); err != nil {
			t.Error(err)
		}
		handler(w, r)
	})}
	ended := make(chan error, 1)
	go func() { ended <- server.Serve(ln) }()
	t.Cleanup(func() {
		transport.CloseIdleConnections()
		if err := server.Close(); err != nil {
			t.Error(err)
		}
		if err := <-ended; !errors.Is(err, http.ErrServerClosed) {
			t.Error(err)
		}
	})
	return client
}

type pipeListener struct {
	conns  chan net.Conn
	closed chan struct{}
}

func (l *pipeListener) Accept() (net.Conn, error) {
	select {
	case conn := <-l.conns:
		return conn, nil
	case <-l.closed:
		return nil, net.ErrClosed
	}
}

func (l *pipeListener) Close() error { close(l.closed); return nil }

func (*pipeListener) Addr() net.Addr { return &net.TCPAddr{} }
