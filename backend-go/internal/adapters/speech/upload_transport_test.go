package speech

import (
	"context"
	"crypto/tls"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/http/httptrace"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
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
	retryable, err := classifyUploadTransport(context.Background(), dial, false)
	if !retryable || queue.FromError(err, "fallback") != queue.Retry(CauseNotSent, 0) {
		t.Fatalf("dial = retryable %v err %v", retryable, err)
	}
	// A TLS handshake peer close surfaces as EOF or Op="read" before GotConn.
	retryable, err = classifyUploadTransport(context.Background(), io.EOF, true)
	if !retryable || queue.FromError(err, "fallback") != queue.Retry(CauseNotSent, 0) {
		t.Fatalf("pre-conn EOF = retryable %v err %v", retryable, err)
	}
	readErr := &net.OpError{Op: "read", Err: errors.New("connection reset by peer")}
	retryable, err = classifyUploadTransport(context.Background(), readErr, true)
	if !retryable || queue.FromError(err, "fallback") != queue.Retry(CauseNotSent, 0) {
		t.Fatalf("pre-conn read reset = retryable %v err %v", retryable, err)
	}
	// Once GotConn has fired (preConn=false), read/write/EOF stay unresolved.
	retryable, err = classifyUploadTransport(context.Background(), readErr, false)
	if retryable || queue.FromError(err, "fallback") != queue.Fail(CauseUnresolved) {
		t.Fatalf("post-conn read reset = retryable %v err %v", retryable, err)
	}
	writeErr := &net.OpError{Op: "write", Err: errors.New("reset")}
	retryable, err = classifyUploadTransport(context.Background(), writeErr, false)
	if retryable || queue.FromError(err, "fallback") != queue.Fail(CauseUnresolved) {
		t.Fatalf("write = retryable %v err %v", retryable, err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	retryable, err = classifyUploadTransport(ctx, context.Canceled, true)
	if retryable || !errors.Is(err, context.Canceled) || queue.FromError(err, "fallback") != queue.Abort() {
		t.Fatalf("cancel = retryable %v err %v", retryable, err)
	}
}

func TestTLSHandshakePeerEOFHappensBeforeGotConn(t *testing.T) {
	t.Parallel()
	ln, err := (&net.ListenConfig{}).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := ln.Close(); closeErr != nil {
			t.Errorf("close listener: %v", closeErr)
		}
	}()
	go func() {
		conn, acceptErr := ln.Accept()
		if acceptErr != nil {
			return
		}
		if closeErr := conn.Close(); closeErr != nil {
			t.Errorf("close accepted conn: %v", closeErr)
		}
	}()
	transport := modulateTransport()
	t.Cleanup(transport.CloseIdleConnections)
	httpClient := &http.Client{Timeout: 5 * time.Second, Transport: transport}
	var getConn, gotConn atomic.Bool
	trace := &httptrace.ClientTrace{
		GetConn: func(string) { getConn.Store(true) },
		GotConn: func(httptrace.GotConnInfo) { gotConn.Store(true) },
	}
	req, err := http.NewRequestWithContext(httptrace.WithClientTrace(t.Context(), trace), http.MethodPost, "https://"+ln.Addr().String()+modulatePath, nil)
	if err != nil {
		t.Fatal(err)
	}
	resp, doErr := httpClient.Do(req)
	if resp != nil {
		if closeErr := resp.Body.Close(); closeErr != nil {
			t.Errorf("close response body: %v", closeErr)
		}
	}
	if doErr == nil {
		t.Fatal("expected TLS handshake failure when peer closes immediately")
	}
	preConn := getConn.Load() && !gotConn.Load()
	if !preConn {
		t.Fatalf("expected preConn=true on TLS handshake EOF (getConn=%v gotConn=%v err=%v)", getConn.Load(), gotConn.Load(), doErr)
	}
	retryable, out := classifyUploadTransport(t.Context(), doErr, preConn)
	if !retryable || queue.FromError(out, "fallback") != queue.Retry(CauseNotSent, 0) {
		t.Fatalf("TLS handshake EOF = retryable %v out %v (raw %v)", retryable, out, doErr)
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
	g := queuetest.Guarded(t, "owner", "dial-job")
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
	g := queuetest.Guarded(t, "owner", "cancel-job")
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

type closeFailure struct {
	io.Reader
	closed bool
}

func (b *closeFailure) Close() error {
	b.closed = true
	return errors.New("late close error")
}

func TestCompleteSpeechReplySurvivesCloseFailure(t *testing.T) {
	t.Parallel()
	const reply = "{\"utterances\":[{\"text\":\"hello\"}]}"
	body := &closeFailure{Reader: strings.NewReader(reply)}
	got, large, err := readReply(&http.Response{StatusCode: http.StatusOK, Body: body})
	if err != nil || large || string(got) != reply || !body.closed {
		t.Fatalf("closed=%v large=%v err=%v", body.closed, large, err)
	}
}

func TestSpeechContextFailure(t *testing.T) {
	t.Parallel()
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if retry, err := classifyUploadTransport(ctx, io.EOF, true); retry || !errors.Is(err, context.Canceled) {
		t.Errorf("canceled dial = %v", err)
	}
	if err := storeFailure(context.DeadlineExceeded); !errors.Is(err, context.DeadlineExceeded) || queue.FromError(err, "fallback") != queue.Retry(CauseStoreUnavailable, 0) {
		t.Errorf("store deadline = %v", err)
	}
	for _, call := range []context.Context{ctx, expiredContext(t)} {
		a := queuetest.Admitting(t, "owner")
		in := Request{Audio: []byte("audio")}
		_, modErr := NewReservedModulate("key", nil).SendReserved(call, a, in)
		_, sonErr := NewReservedSoniox("key", clock.System{}, nil, &memoryStaging{}, nil).SendReserved(call, a, in)
		for _, err := range []error{modErr, sonErr} {
			if !errors.Is(err, call.Err()) || ReservedSendMayBePaid(err) {
				t.Errorf("pre-dispatch %v: %v", call.Err(), err)
			}
		}
	}
}

func expiredContext(t *testing.T) context.Context {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 0)
	t.Cleanup(cancel)
	return ctx
}

func TestReservedCancellationAfterDispatchMayBePaid(t *testing.T) {
	t.Parallel()
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if _, err := io.Copy(io.Discard, r.Body); err != nil {
			t.Error(err)
		}
		w.WriteHeader(http.StatusOK)
		if err := http.NewResponseController(w).Flush(); err != nil {
			t.Error(err)
		}
		cancel()
		<-r.Context().Done()
	}))
	defer server.Close()
	m := &Modulate{endpoint: server.URL, key: "key", http: server.Client()}
	_, err := m.SendReserved(ctx, queuetest.Admitting(t, "owner"), Request{Audio: []byte("audio")})
	if !errors.Is(err, context.Canceled) || !ReservedSendMayBePaid(err) {
		t.Fatalf("canceled upload = %v", err)
	}
}
