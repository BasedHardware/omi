package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"net"
	"net/http"
	"net/url"
	"slices"
	"strings"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/googleapi"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"
	"google.golang.org/api/transport"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// classifyProbe maps a probe error to a closed status and cause. A transient fault or a
// timeout is unverified rather than failed: it says nothing about the wiring.
func classifyProbe(err error) (checkStatus, checkCause) {
	if err == nil {
		return statusOK, causeNone
	}
	if cause, transient := classifyTransient(err); transient {
		return statusUnverified, cause
	}
	return statusFailed, classifyFailure(err)
}

func classifyTransient(err error) (checkCause, bool) {
	if errors.Is(err, context.DeadlineExceeded) || errors.Is(err, context.Canceled) {
		return causeTimeout, true
	}
	if fault, ok := errors.AsType[*docstore.CallError](err); ok && fault.Kind == docstore.KindTransient {
		return causeUnavailable, true
	}
	if api, ok := errors.AsType[*googleapi.Error](err); ok && transientHTTP(api.Code) {
		return causeUnavailable, true
	}
	if pg, ok := errors.AsType[*pgconn.PgError](err); ok && transientSQLState(pg.Code) {
		return causeUnavailable, true
	}
	if network, ok := errors.AsType[net.Error](err); ok && network.Timeout() {
		return causeTimeout, true
	}
	if droppedConnection(err) {
		return causeUnavailable, true
	}
	return causeNone, false
}

// droppedConnection reports a connection that was reset or closed under the probe. That
// says nothing about the wiring. A Postgres dial that fails is a ConnectError and a
// credentials fault keeps its own cause: both are wiring.
func droppedConnection(err error) bool {
	if _, connecting := errors.AsType[*pgconn.ConnectError](err); connecting || errors.Is(err, errProbeCredentials) {
		return false
	}
	if errors.Is(err, io.EOF) || errors.Is(err, io.ErrUnexpectedEOF) {
		return true
	}
	_, network := errors.AsType[*net.OpError](err)
	return network
}

func classifyFailure(err error) checkCause {
	switch {
	case errors.Is(err, errProbePermission), errors.Is(err, fs.ErrPermission):
		return causePermissionDenied
	case errors.Is(err, errProbeNoGrant):
		return causeNoGrant
	case errors.Is(err, errProbeMissing), errors.Is(err, fs.ErrNotExist):
		return causeMissing
	case errors.Is(err, errProbeInvalid):
		return causeInvalid
	case errors.Is(err, errProbeExpired):
		return causeExpired
	case errors.Is(err, errProbeSchema), errors.Is(err, queue.ErrSchema):
		return causeSchema
	}
	if fault, ok := errors.AsType[*docstore.CallError](err); ok {
		return docstoreCause(fault.Code)
	}
	if api, ok := errors.AsType[*googleapi.Error](err); ok {
		return httpCause(api.Code)
	}
	if pg, ok := errors.AsType[*pgconn.PgError](err); ok {
		return sqlStateCause(pg.Code)
	}
	if errors.Is(err, errProbeCredentials) {
		return causeMissingCredentials
	}
	if _, ok := errors.AsType[*pgconn.ConnectError](err); ok {
		return causeConnect
	}
	return causeUnknown
}

func transientHTTP(code int) bool {
	return code == 408 || code == 429 || code >= 500
}

// transientSQLState is a connection exception, too many connections, or a server that is
// shutting down, restarting or still starting (57P01 admin, 57P02 crash, 57P03 cannot
// connect now).
func transientSQLState(code string) bool {
	switch code {
	case "53300", "57P01", "57P02", "57P03":
		return true
	}
	return strings.HasPrefix(code, "08")
}

func docstoreCause(code string) checkCause {
	switch code {
	case "PermissionDenied":
		return causePermissionDenied
	case "Unauthenticated":
		return causeMissingCredentials
	case "NotFound":
		return causeNotFound
	}
	return causeRejected
}

func httpCause(code int) checkCause {
	switch code {
	case 401:
		return causeMissingCredentials
	case 403:
		return causePermissionDenied
	case 404:
		return causeNotFound
	}
	return causeRejected
}

func sqlStateCause(code string) checkCause {
	switch code {
	case "28000", "28P01":
		return causeMissingCredentials
	case "42501":
		return causePermissionDenied
	case "3D000":
		return causeNotFound
	}
	if strings.HasPrefix(code, "42") {
		return causeSchema
	}
	return causeRejected
}

func probeQueueSchema(ctx context.Context, cfg config) error {
	store, err := queue.Open(ctx, cfg.databaseURL, cfg.policy, nil, nil, clock.System{})
	if err != nil {
		return err
	}
	defer store.Close()
	return store.Ready(ctx)
}

func probeSessionSchema(ctx context.Context, databaseURL string) error {
	pool, err := pgxpool.New(ctx, databaseURL)
	if err != nil {
		return err
	}
	defer pool.Close()
	if err := sessionstore.New(pool, nil).Ready(ctx); err != nil {
		return sessionSchemaError(err)
	}
	if err := sessionprivacy.New(pool).Ready(ctx); err != nil {
		return sessionSchemaError(err)
	}
	return nil
}

// sessionSchemaError marks a missing or changed session table as drift. A transient fault
// (timeout, dropped connection, server restart) and a connection, credential or privilege
// fault keep their own cause.
func sessionSchemaError(err error) error {
	_, connecting := errors.AsType[*pgconn.ConnectError](err)
	if _, transient := classifyTransient(err); transient || connecting {
		return err
	}
	if pg, ok := errors.AsType[*pgconn.PgError](err); ok && (pg.Code == "42501" || !strings.HasPrefix(pg.Code, "42")) {
		return err
	}
	return errors.Join(errProbeSchema, err)
}

// probeCredentials mints one access token through Application Default Credentials, which
// is the Workload Identity binding on GKE. The token is discarded unread.
func probeCredentials(ctx context.Context) error {
	creds, err := transport.Creds(ctx, option.WithScopes(cloudPlatformScope))
	if err != nil {
		return errors.Join(errProbeCredentials, err)
	}
	if creds.TokenSource == nil {
		return errProbeCredentials
	}
	token, err := creds.TokenSource.Token()
	if err != nil {
		return errors.Join(errProbeCredentials, err)
	}
	if !token.Valid() {
		return errProbeCredentials
	}
	return nil
}

func probeMarker(ctx context.Context, project, database string) error {
	docs, err := docstore.Open(ctx, docstore.Config{Project: project, Database: database})
	if err != nil {
		return errors.Join(errProbeCredentials, err)
	}
	return errors.Join(readProbeMarker(ctx, docs), docs.Close())
}

// readProbeMarker reads a deletion marker no account owns. Absence is success: it proves
// the identity may read account_deletions in that database.
func readProbeMarker(ctx context.Context, markers deletionMarkerReader) error {
	_, err := markers.ReadDeletionMarker(ctx, preflightMarkerProbeID)
	return err
}

// probeStaging lists at most one staging object name (not returned: only the page token
// field is requested), checks object permissions and verifies abandoned upload cleanup.
func probeStaging(ctx context.Context, bucket, prefix string, opts ...option.ClientOption) error {
	service, err := gcs.NewService(ctx, opts...)
	if err != nil {
		return errors.Join(errProbeCredentials, err)
	}
	if _, listErr := service.Objects.List(bucket).Prefix(prefix).MaxResults(1).Fields("nextPageToken").Context(ctx).Do(); listErr != nil {
		return listErr
	}
	granted, err := service.Buckets.TestIamPermissions(bucket, stagingPermissions).Context(ctx).Do()
	if err != nil {
		return err
	}
	if grantErr := requireGranted(stagingPermissions, granted.Permissions); grantErr != nil {
		return grantErr
	}
	client, _, err := transport.NewHTTPClient(ctx, append([]option.ClientOption{option.WithScopes(gcs.DevstorageReadOnlyScope)}, opts...)...)
	if err != nil {
		return errors.Join(errProbeCredentials, err)
	}
	return checkStagingLifecycle(ctx, client, service.BasePath+"b/"+url.PathEscape(bucket)+"?fields=lifecycle,softDeletePolicy,retentionPolicy,defaultEventBasedHold", strings.TrimSuffix(prefix, "owners/"))
}

// The generated GCS condition type loses the distinction between absent
// filters and zero-valued ones such as daysSinceCustomTime: 0. Keep the
// original fields so even those restrictions disqualify a rule.
func checkStagingLifecycle(ctx context.Context, client *http.Client, endpoint, prefix string) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint, nil)
	if err != nil {
		return err
	}
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	return errors.Join(validateStagingLifecycle(resp, prefix), resp.Body.Close())
}

func validateStagingLifecycle(resp *http.Response, prefix string) error {
	if err := googleapi.CheckResponse(resp); err != nil {
		return err
	}
	var bucket struct {
		SoftDeletePolicy struct {
			Duration json.Number `json:"retentionDurationSeconds"`
		} `json:"softDeletePolicy"`
		RetentionPolicy struct {
			Period json.Number `json:"retentionPeriod"`
			Locked bool        `json:"isLocked"`
		} `json:"retentionPolicy"`
		DefaultEventBasedHold bool `json:"defaultEventBasedHold"`
		Lifecycle             struct {
			Rules []struct {
				Action    gcs.BucketLifecycleRuleAction `json:"action"`
				Condition map[string]json.RawMessage    `json:"condition"`
			} `json:"rule"`
		} `json:"lifecycle"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&bucket); err != nil {
		return err
	}
	// GCS encodes durations as decimal strings. Only absent or zero is safe.
	for _, duration := range []json.Number{bucket.SoftDeletePolicy.Duration, bucket.RetentionPolicy.Period} {
		if duration != "" && duration != "0" {
			return errProbeInvalid
		}
	}
	if bucket.RetentionPolicy.Locked || bucket.DefaultEventBasedHold {
		return errProbeInvalid
	}
	for _, rule := range bucket.Lifecycle.Rules {
		var prefixes []string
		if rule.Action.Type == "Delete" && len(rule.Condition) == 2 &&
			string(rule.Condition["age"]) == "7" &&
			json.Unmarshal(rule.Condition["matchesPrefix"], &prefixes) == nil && slices.Contains(prefixes, prefix) {
			return nil
		}
	}
	return errProbeInvalid
}

func probeSummaryQueue(ctx context.Context, name string, opts ...option.ClientOption) error {
	service, err := cloudtasks.NewService(ctx, opts...)
	if err != nil {
		return errors.Join(errProbeCredentials, err)
	}
	request := &cloudtasks.TestIamPermissionsRequest{Permissions: summaryQueuePermissions}
	granted, err := service.Projects.Locations.Queues.TestIamPermissions(name, request).Context(ctx).Do()
	if err != nil {
		return err
	}
	if len(granted.Permissions) == 0 {
		// Cloud Tasks answers testIamPermissions on a queue that does not exist with 200 and
		// no permissions, never 404. Telling that from a missing grant takes queues.get, which
		// the enqueue-only identity does not hold, so the cause names both.
		return errProbeNoGrant
	}
	return requireGranted(summaryQueuePermissions, granted.Permissions)
}

func requireGranted(wanted, granted []string) error {
	for _, permission := range wanted {
		if !slices.Contains(granted, permission) {
			return errProbePermission
		}
	}
	return nil
}

func probeKeyPair(certFile, keyFile string, now time.Time) error {
	pair, err := tls.LoadX509KeyPair(certFile, keyFile)
	if err != nil {
		if errors.Is(err, fs.ErrNotExist) || errors.Is(err, fs.ErrPermission) {
			return err
		}
		return errProbeInvalid
	}
	leaf := pair.Leaf
	if leaf == nil {
		if leaf, err = x509.ParseCertificate(pair.Certificate[0]); err != nil {
			return errProbeInvalid
		}
	}
	if now.Before(leaf.NotBefore) || now.After(leaf.NotAfter) {
		return errProbeExpired
	}
	return nil
}
