package main

import (
	"bytes"
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"runtime"
	"runtime/debug"
	"strings"
	"sync"
	"syscall"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestUploadAuthBeforeRead(t *testing.T) {
	u := synchttp.UploadDeclaration(userstail.BYOKHeaders())
	for i := range u.Routes {
		u.Routes[i].Handle = apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil }, echoUpload, func(out apix.Output) apix.Output { return out })
	}
	handler := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity}).Handler()
	body := bytes.NewBufferString("must remain unread")
	req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/sync-local-files", body)
	out := httptest.NewRecorder()
	handler.ServeHTTP(out, req)
	if body.Len() == 0 || out.Code < 400 {
		t.Fatalf("unauthenticated upload: status %d, unread bytes %d", out.Code, body.Len())
	}
}

func echoUpload(_ context.Context, _ apix.Call, _ apix.Input) (apix.Output, error) {
	return apix.Output{}, nil
}

type zeroAudio struct{}

func (zeroAudio) Read(b []byte) (int, error) { clear(b); return len(b), nil }

// Generate the bytes on demand: the client never contributes a payload-sized allocation.
func TestUploadPeakRSS(t *testing.T) {
	old := debug.SetMemoryLimit(640 << 20)
	defer debug.SetMemoryLimit(old)
	f := openUpload(t)
	const prefix = "--wal\r\nContent-Disposition: form-data; name=\"files\"; filename=\"audio_pcm16_16000_1800000000.bin\"\r\n\r\n"
	const suffix = "\r\n--wal--\r\n"
	const size = 200 << 20
	start := make(chan struct{})
	var group sync.WaitGroup
	for range 3 {
		group.Go(func() {
			body := io.MultiReader(strings.NewReader(prefix), io.LimitReader(zeroAudio{}, size), strings.NewReader(suffix))
			req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/sync-local-files", body)
			req.ContentLength = int64(len(prefix) + size + len(suffix))
			req.Header.Set("Authorization", apitest.Bearer(uploadOwner))
			req.Header.Set("Content-Type", "multipart/form-data; boundary=wal")
			out := httptest.NewRecorder()
			<-start
			f.handler.ServeHTTP(out, req)
			if out.Code != 413 || !strings.Contains(out.Body.String(), "Historical sync") {
				t.Errorf("large backfill status %d", out.Code)
			}
		})
	}
	close(start)
	group.Wait()
	var usage syscall.Rusage
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &usage); err != nil {
		t.Fatal(err)
	}
	peak := usage.Maxrss
	if runtime.GOOS == "linux" {
		peak *= 1024
	}
	t.Logf("peak RSS for 3 concurrent 200 MiB uploads: %d MiB", peak>>20)
	if peak >= 1<<30 {
		t.Fatal("upload RSS exceeds pod limit")
	}
}
