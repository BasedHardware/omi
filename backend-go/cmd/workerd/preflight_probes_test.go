package main

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"google.golang.org/api/googleapi"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestClassifyProbeSeparatesTransientFromWiringFaults(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name   string
		err    error
		status checkStatus
		cause  checkCause
	}{
		{"nil", nil, statusOK, causeNone},
		{"deadline", context.DeadlineExceeded, statusUnverified, causeTimeout},
		{"canceled", context.Canceled, statusUnverified, causeTimeout},
		{"docstore deadline", &docstore.CallError{Kind: docstore.KindTransient, Code: "DeadlineExceeded"}, statusUnverified, causeUnavailable},
		{"http 429", &googleapi.Error{Code: 429}, statusUnverified, causeUnavailable},
		{"http 400", &googleapi.Error{Code: 400}, statusFailed, causeRejected},
		{"too many connections", &pgconn.PgError{Code: "53300"}, statusUnverified, causeUnavailable},
		{"admin shutdown", &pgconn.PgError{Code: "57P01"}, statusUnverified, causeUnavailable},
		{"crash shutdown", &pgconn.PgError{Code: "57P02"}, statusUnverified, causeUnavailable},
		{"connection reset", connectionReset(), statusUnverified, causeUnavailable},
		{"closed mid-read", io.ErrUnexpectedEOF, statusUnverified, causeUnavailable},
		{"postgres dial refused", &pgconn.ConnectError{}, statusFailed, causeConnect},
		{"credentials over a reset", errors.Join(errProbeCredentials, connectionReset()), statusFailed, causeMissingCredentials},
		{"no grant or no queue", errProbeNoGrant, statusFailed, causeNoGrant},
		{"undefined table", &pgconn.PgError{Code: "42P01"}, statusFailed, causeSchema},
		{"insufficient privilege", &pgconn.PgError{Code: "42501"}, statusFailed, causePermissionDenied},
		{"database missing", &pgconn.PgError{Code: "3D000"}, statusFailed, causeNotFound},
		{"credentials", errProbeCredentials, statusFailed, causeMissingCredentials},
		{"missing file", os.ErrNotExist, statusFailed, causeMissing},
		{"unreadable file", os.ErrPermission, statusFailed, causePermissionDenied},
		{"docstore rejected", &docstore.CallError{Kind: docstore.KindRejected, Code: "FailedPrecondition"}, statusFailed, causeRejected},
	} {
		status, cause := classifyProbe(tc.err)
		if status != tc.status || cause != tc.cause {
			t.Errorf("%s: %s/%s, want %s/%s", tc.name, status, cause, tc.status, tc.cause)
		}
	}
}

// connectionReset is the error a read returns when the server resets an open connection.
func connectionReset() error {
	return &net.OpError{Op: "read", Net: "tcp", Err: os.NewSyscallError("read", syscall.ECONNRESET)}
}

func TestSessionSchemaErrorKeepsConnectionAndPrivilegeCauses(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		err    error
		status checkStatus
		cause  checkCause
	}{
		{errors.New("session schema 0001.sql checksum mismatch"), statusFailed, causeSchema},
		{&pgconn.PgError{Code: "42P01"}, statusFailed, causeSchema},
		{&pgconn.PgError{Code: "42501"}, statusFailed, causePermissionDenied},
		{&pgconn.PgError{Code: "28P01"}, statusFailed, causeMissingCredentials},
		{fmt.Errorf("session ready: %w", connectionReset()), statusUnverified, causeUnavailable},
		{fmt.Errorf("session ready: %w", io.EOF), statusUnverified, causeUnavailable},
		{&pgconn.PgError{Code: "57P01"}, statusUnverified, causeUnavailable},
	} {
		wrapped := sessionSchemaError(tc.err)
		if errors.Is(wrapped, errProbeSchema) && tc.cause != causeSchema {
			t.Errorf("%v was marked as schema drift", tc.err)
		}
		if status, cause := classifyProbe(wrapped); status != tc.status || cause != tc.cause {
			t.Errorf("%v: %s/%s, want %s/%s", tc.err, status, cause, tc.status, tc.cause)
		}
	}
}

// The two session audio folders of the staging probe's namespace.
var probedRoots = [2]string{"batch-pipeline/ns/session-staging/owners/", "batch-pipeline/ns/session-waiting/owners/"}

// fakeGCS serves the read-only calls the staging probe makes and refuses anything else.
// listStatus has one answer per folder.
func fakeGCS(t *testing.T, listStatus [2]int, granted []string, lifecycle string) *httptest.Server {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("staging probe sent %s %s", r.Method, r.URL.Path)
			http.Error(w, "read only", http.StatusMethodNotAllowed)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/storage/v1/b/staging":
			if r.URL.Query().Get("fields") != "lifecycle,softDeletePolicy,retentionPolicy,defaultEventBasedHold" {
				t.Error("expected lifecycle and retention metadata")
			}
			if _, err := io.WriteString(w, lifecycle); err != nil {
				t.Error(err)
			}
		case "/storage/v1/b/staging/o":
			query := r.URL.Query()
			root := slices.Index(probedRoots[:], query.Get("prefix"))
			if root < 0 || query.Get("maxResults") != "1" || query.Get("fields") != "nextPageToken" {
				t.Errorf("unexpected list query %s", r.URL.RawQuery)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			w.WriteHeader(listStatus[root])
			if _, err := w.Write([]byte(`{}`)); err != nil {
				t.Error(err)
			}
		case "/storage/v1/b/staging/iam/testPermissions":
			if err := json.NewEncoder(w).Encode(map[string]any{"permissions": granted}); err != nil {
				t.Error(err)
			}
		default:
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(server.Close)
	return server
}

var bothListed = [2]int{http.StatusOK, http.StatusOK}

const stagingLifecycle = `{"lifecycle":{"rule":[{"action":{"type":"Delete"},"condition":{"age":7,"matchesPrefix":["batch-pipeline/ns/session-staging/"]}}]}}`

func TestStagingRetention(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, fields string
		valid        bool
	}{
		{"disabled", `"softDeletePolicy":{"retentionDurationSeconds":"0"},"retentionPolicy":{"retentionPeriod":"0","isLocked":false},"defaultEventBasedHold":false`, true},
		{"soft delete", `"softDeletePolicy":{"retentionDurationSeconds":"604800"}`, false},
		{"retention", `"retentionPolicy":{"retentionPeriod":"1"}`, false},
		{"locked", `"retentionPolicy":{"isLocked":true}`, false},
		{"hold", `"defaultEventBasedHold":true`, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			server := fakeGCS(t, bothListed, stagingPermissions, "{"+tc.fields+","+stagingLifecycle[1:])
			err := probeStaging(t.Context(), "staging", probedRoots,
				option.WithEndpoint(server.URL+"/storage/v1/"), option.WithoutAuthentication(), option.WithHTTPClient(server.Client()))
			if (tc.valid && err != nil) || (!tc.valid && !errors.Is(err, errProbeInvalid)) {
				t.Fatalf("valid=%v, got %v", tc.valid, err)
			}
		})
	}
}

func TestStagingRequiresSevenDayDeleteForAllVersions(t *testing.T) {
	t.Parallel()
	for name, policy := range map[string]string{
		"missing":         "{}",
		"wrong namespace": strings.ReplaceAll(stagingLifecycle, "/ns/", "/other/"),
		"partial prefix":  strings.ReplaceAll(stagingLifecycle, "staging/", "staging/owners/one/"),
		"wrong action":    strings.ReplaceAll(stagingLifecycle, "Delete", "SetStorageClass"),
		"too late":        strings.ReplaceAll(stagingLifecycle, "7", "8"),
		"too early":       strings.ReplaceAll(stagingLifecycle, "7", "1"),
		"live only":       strings.ReplaceAll(stagingLifecycle, "7", `7,"isLive":true`),
		"custom time":     strings.ReplaceAll(stagingLifecycle, "7", `7,"daysSinceCustomTime":0`),
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			server := fakeGCS(t, bothListed, stagingPermissions, policy)
			err := probeStaging(t.Context(), "staging", probedRoots,
				option.WithEndpoint(server.URL+"/storage/v1/"), option.WithoutAuthentication(), option.WithHTTPClient(server.Client()))
			if status, cause := classifyProbe(err); status != statusFailed || cause != causeInvalid {
				t.Fatalf("unexpected lifecycle result %s/%s (%v)", status, cause, err)
			}
		})
	}
}

func TestStagingProbeIsReadOnlyAndNeedsObjectPermissions(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name       string
		bucket     string
		listStatus [2]int
		granted    []string
		status     checkStatus
		cause      checkCause
	}{
		{"granted", "staging", bothListed, stagingPermissions, statusOK, causeNone},
		{"list forbidden", "staging", [2]int{http.StatusForbidden, http.StatusOK}, stagingPermissions, statusFailed, causePermissionDenied},
		{"second folder's list forbidden", "staging", [2]int{http.StatusOK, http.StatusForbidden}, stagingPermissions, statusFailed, causePermissionDenied},
		{"no credentials", "staging", [2]int{http.StatusUnauthorized, http.StatusOK}, stagingPermissions, statusFailed, causeMissingCredentials},
		{"cannot delete", "staging", bothListed, []string{"storage.objects.list"}, statusFailed, causePermissionDenied},
		{"bucket missing", "absent", bothListed, stagingPermissions, statusFailed, causeNotFound},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			server := fakeGCS(t, tc.listStatus, tc.granted, stagingLifecycle)
			err := probeStaging(t.Context(), tc.bucket, probedRoots,
				option.WithEndpoint(server.URL+"/storage/v1/"), option.WithoutAuthentication(), option.WithHTTPClient(server.Client()))
			if status, cause := classifyProbe(err); status != tc.status || cause != tc.cause {
				t.Fatalf("%s/%s, want %s/%s (%v)", status, cause, tc.status, tc.cause, err)
			}
		})
	}
}

func TestSummaryQueueProbeOnlyTestsPermissions(t *testing.T) {
	t.Parallel()
	const name = "projects/demo/locations/us-central1/queues/session-summary"
	for _, tc := range []struct {
		name   string
		code   int
		reply  string
		status checkStatus
		cause  checkCause
	}{
		{"granted", http.StatusOK, `{"permissions":["cloudtasks.tasks.create"]}`, statusOK, causeNone},
		// Cloud Tasks answers a missing grant and a queue that does not exist the same way:
		// 200 with no permissions, never 404.
		{"not granted or queue missing", http.StatusOK, `{}`, statusFailed, causeNoGrant},
		{"empty permission list", http.StatusOK, `{"permissions":[]}`, statusFailed, causeNoGrant},
		{"other permission only", http.StatusOK, `{"permissions":["cloudtasks.queues.get"]}`, statusFailed, causePermissionDenied},
		{"forbidden", http.StatusForbidden, `{}`, statusFailed, causePermissionDenied},
		{"unavailable", http.StatusServiceUnavailable, `{}`, statusUnverified, causeUnavailable},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != http.MethodPost || r.URL.Path != "/v2/"+name+":testIamPermissions" {
					t.Errorf("summary probe sent %s %s", r.Method, r.URL.Path)
				}
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(tc.code)
				if _, err := w.Write([]byte(tc.reply)); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			err := probeSummaryQueue(t.Context(), name,
				option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication(), option.WithHTTPClient(server.Client()))
			if status, cause := classifyProbe(err); status != tc.status || cause != tc.cause {
				t.Fatalf("%s/%s, want %s/%s (%v)", status, cause, tc.status, tc.cause, err)
			}
		})
	}
}

func writeKeyPair(t *testing.T, dir, name string, notBefore, notAfter time.Time) (string, string) {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	template := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "workerd.test"},
		NotBefore: notBefore, NotAfter: notAfter}
	der, err := x509.CreateCertificate(rand.Reader, template, template, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	keyDER, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	certPath, keyPath := filepath.Join(dir, name+".crt"), filepath.Join(dir, name+".key")
	for path, block := range map[string]*pem.Block{certPath: {Type: "CERTIFICATE", Bytes: der}, keyPath: {Type: "PRIVATE KEY", Bytes: keyDER}} {
		if err := os.WriteFile(path, pem.EncodeToMemory(block), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	return certPath, keyPath
}

func TestKeyPairProbe(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	now := time.Date(2026, 12, 9, 0, 0, 0, 0, time.UTC)
	cert, key := writeKeyPair(t, dir, "good", now.Add(-time.Hour), now.Add(24*time.Hour))
	expiredCert, expiredKey := writeKeyPair(t, dir, "expired", now.Add(-48*time.Hour), now.Add(-time.Hour))
	_, otherKey := writeKeyPair(t, dir, "other", now.Add(-time.Hour), now.Add(24*time.Hour))
	garbage := filepath.Join(dir, "garbage.crt")
	if err := os.WriteFile(garbage, []byte("not a certificate"), 0o600); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		name, cert, key string
		cause           checkCause
	}{
		{"valid", cert, key, causeNone},
		{"expired", expiredCert, expiredKey, causeExpired},
		{"mismatched key", cert, otherKey, causeInvalid},
		{"not PEM", garbage, key, causeInvalid},
		{"missing cert", filepath.Join(dir, "absent.crt"), key, causeMissing},
		{"missing key", cert, filepath.Join(dir, "absent.key"), causeMissing},
	} {
		if _, cause := classifyProbe(probeKeyPair(tc.cert, tc.key, now)); cause != tc.cause {
			t.Errorf("%s: cause %s, want %s", tc.name, cause, tc.cause)
		}
	}
}

func TestPreflightSchemaProbesFollowRealMigrations(t *testing.T) {
	t.Parallel()
	url := pgtest.New(t)
	cfg := config{databaseURL: url, policy: queuetest.Policy()}
	for name, err := range map[string]error{
		"queue":   probeQueueSchema(t.Context(), cfg),
		"session": probeSessionSchema(t.Context(), url),
	} {
		if _, cause := classifyProbe(err); cause != causeSchema {
			t.Fatalf("unmigrated %s schema cause %s (%v)", name, cause, err)
		}
	}
	store, err := queue.Open(t.Context(), url, cfg.policy, nil, nil, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()
	if err := migrateWorkerd(t.Context(), store, url, slog.New(slog.DiscardHandler)); err != nil {
		t.Fatal(err)
	}
	if err := probeQueueSchema(t.Context(), cfg); err != nil {
		t.Fatalf("migrated queue schema: %v", err)
	}
	if err := probeSessionSchema(t.Context(), url); err != nil {
		t.Fatalf("migrated session schema: %v", err)
	}
}

func TestPreflightMarkerReadWritesNothing(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	if err := readProbeMarker(t.Context(), bench.Store); err != nil {
		t.Fatalf("absent probe marker: %v", err)
	}
	if bench.Exists(t, docstore.MarkerCollection+"/"+preflightMarkerProbeID) {
		t.Fatal("marker probe created a document")
	}
}
