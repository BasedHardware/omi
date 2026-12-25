package objectlake

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/cloudkms/v1"
	"google.golang.org/api/option"
	"google.golang.org/api/storage/v1"
)

func TestBlockedStorageReturnsDeadlineExceeded(t *testing.T) {
	t.Parallel()
	server := httptest.NewServer(http.HandlerFunc(func(_ http.ResponseWriter, r *http.Request) {
		<-r.Context().Done()
	}))
	t.Cleanup(server.Close)
	objects, err := storage.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	reader := Reader{Storage: objects, ReadTimeout: 80 * time.Millisecond}
	ctx, cancel := reader.callCtx(t.Context())
	defer cancel()
	started := time.Now()
	_, err = reader.download(ctx, objectRef{bucket: "bucket", key: "object", size: 37})
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("blocked download returned %v, want context.DeadlineExceeded", err)
	}
	if time.Since(started) > time.Second {
		t.Fatalf("download waited %s; the package budget must fail a blackhole", time.Since(started))
	}
}

func TestReadTimeoutDefaultsTo30s(t *testing.T) {
	t.Parallel()
	if defaultReadTimeout != 30*time.Second {
		t.Fatalf("default read budget = %s", defaultReadTimeout)
	}
	ctx, cancel := (Reader{}).callCtx(context.Background())
	defer cancel()
	deadline, ok := ctx.Deadline()
	if !ok || time.Until(deadline) > 30*time.Second || time.Until(deadline) < 29*time.Second {
		t.Fatalf("Read did not install the 30s budget: %v %v", deadline, ok)
	}
}

func TestGoogleAPIStatusUnwrapsUnavailableWithoutBody(t *testing.T) {
	t.Parallel()
	const leaked = "secret-object-name"
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusTooManyRequests)
		if _, err := fmt.Fprintf(w, `{"error":{"code":429,"status":"RESOURCE_EXHAUSTED","message":%q}}`, leaked); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(server.Close)
	kmsClient, err := cloudkms.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	_, err = (Reader{KMS: kmsClient, KMSKey: kmsResource}).spaceKey(t.Context(), "wrapped")
	if !errors.Is(err, ErrUnavailable) {
		t.Fatalf("429 = %v, want ErrUnavailable", err)
	}
	var status *statusError
	if !errors.As(err, &status) || status.Status() != http.StatusTooManyRequests {
		t.Fatalf("status = %#v %v", status, err)
	}
	if strings.Contains(err.Error(), leaked) || strings.Contains(err.Error(), "RESOURCE_EXHAUSTED") {
		t.Fatalf("provider text leaked: %s", err.Error())
	}
}

func TestProviderContextErrorsRetainIdentityWithoutProviderText(t *testing.T) {
	t.Parallel()
	for _, cause := range []error{context.Canceled, context.DeadlineExceeded} {
		err := unavailable(fmt.Errorf("private provider details: %w", cause))
		if !errors.Is(err, ErrUnavailable) || !errors.Is(err, cause) || strings.Contains(err.Error(), "private") {
			t.Errorf("provider error = %v, want %v", err, cause)
		}
	}
}
