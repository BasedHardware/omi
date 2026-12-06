package speech

import (
	"context"
	"crypto/tls"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestRequestNotSentIsDialDNSOrHandshake(t *testing.T) {
	t.Parallel()
	if !requestNotSent(&net.DNSError{Err: "no such host", Name: "modulate.example"}) {
		t.Fatal("dns should be pre-body")
	}
	if !requestNotSent(&net.OpError{Op: "dial", Net: "tcp", Err: errors.New("refused")}) {
		t.Fatal("dial should be pre-body")
	}
	if !requestNotSent(&tls.RecordHeaderError{Msg: "bad header"}) {
		t.Fatal("tls record header should be pre-body")
	}
	if requestNotSent(&net.OpError{Op: "write", Err: errors.New("reset")}) {
		t.Fatal("write is not pre-body")
	}
	if requestNotSent(&net.OpError{Op: "read", Err: errors.New("reset")}) {
		t.Fatal("read is not pre-body")
	}
}

func TestClassifyUploadTransportDoesNotFailAPostThatNeverStarted(t *testing.T) {
	t.Parallel()
	dial := &net.OpError{Op: "dial", Err: errors.New("connection refused")}
	retryable, err := classifyUploadTransport(context.Background(), dial)
	if !retryable || queue.FromError(err, "fallback") != queue.Retry(CauseNotSent, 0) {
		t.Fatalf("dial = retryable %v err %v", retryable, err)
	}
	writeErr := &net.OpError{Op: "write", Err: errors.New("reset")}
	retryable, err = classifyUploadTransport(context.Background(), writeErr)
	if retryable || queue.FromError(err, "fallback") != queue.Fail(CauseUnresolved) {
		t.Fatalf("write = retryable %v err %v", retryable, err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	retryable, err = classifyUploadTransport(ctx, context.Canceled)
	if retryable || !errors.Is(err, context.Canceled) || queue.FromError(err, "fallback") != queue.Abort() {
		t.Fatalf("cancel = retryable %v err %v", retryable, err)
	}
}

func TestModulateDialFailureIsRetryableAndPostsAgain(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	client := newClient(t, Config{
		Origin: "http://127.0.0.1:1", ManagedKey: "managed-test-key", Docs: b.Store,
		EncryptionSecret: "synthetic test secret to encrypt replies",
	})
	t.Cleanup(client.Close)
	g := queue.GuardedForTest(t, "owner", "dial-job")
	in := Request{Audio: []byte("RIFF synthetic audio")}
	_, err := client.Transcribe(t.Context(), g, "speech", in)
	if queue.FromError(err, "fallback") != queue.Retry(CauseNotSent, 0) {
		t.Fatalf("dial outcome = %v err %v", queue.FromError(err, "fallback"), err)
	}
	var posts atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		posts.Add(1)
		writeReply(t, w, http.StatusOK, partialReply)
	}))
	t.Cleanup(srv.Close)
	client.endpoint = srv.URL + modulatePath
	got, err := client.Transcribe(t.Context(), g, "speech", in)
	if err != nil || posts.Load() != 1 || len(got.Utterances) == 0 {
		t.Fatalf("retry err=%v posts=%d utterances=%d", err, posts.Load(), len(got.Utterances))
	}
}

func TestModulateCancelDuringDoDoesNotFailOrRepost(t *testing.T) {
	t.Parallel()
	started := make(chan struct{})
	release := make(chan struct{})
	var once sync.Once
	stop := func() { once.Do(func() { close(release) }) }
	var posts atomic.Int32
	// HTTP/1.1 does not cancel the server request context when the client
	// aborts, unless the handler returns. Waiting only on r.Context() deadlocks
	// httptest.Server.Close. release is closed from cleanup, which is registered
	// after fakeVendor so it runs before Server.Close.
	cfg := fakeVendor(t, func(_ http.ResponseWriter, r *http.Request) {
		if posts.Add(1) == 1 {
			close(started)
		}
		select {
		case <-r.Context().Done():
		case <-release:
		}
	})
	t.Cleanup(stop)
	client := newClient(t, cfg)
	t.Cleanup(client.Close)
	g := queue.GuardedForTest(t, "owner", "cancel-job")
	ctx, cancel := context.WithCancel(t.Context())
	done := make(chan error, 1)
	go func() {
		_, err := client.Transcribe(ctx, g, "speech", Request{Audio: []byte("RIFF synthetic audio")})
		done <- err
	}()
	select {
	case <-started:
	case <-time.After(5 * time.Second):
		t.Fatal("upload did not start")
	}
	cancel()
	select {
	case err := <-done:
		if !errors.Is(err, context.Canceled) || queue.FromError(err, "fallback") != queue.Abort() {
			t.Fatalf("cancel err=%v outcome=%v", err, queue.FromError(err, "fallback"))
		}
	case <-time.After(5 * time.Second):
		t.Fatal("cancel did not return from Transcribe")
	}
	second := make(chan error, 1)
	go func() {
		_, err := client.Transcribe(t.Context(), g, "speech", Request{Audio: []byte("RIFF synthetic audio")})
		second <- err
	}()
	select {
	case err := <-second:
		if posts.Load() != 1 {
			t.Fatalf("second transcribe posted again: posts=%d err=%v", posts.Load(), err)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("second transcribe did not return")
	}
}
