package syncstore

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"
	"time"
	"unicode/utf8"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Artifacts reads the existing Python worker's rendition and failure objects.
type Artifacts struct {
	Docs            *docstore.Store
	RegionalStage   string
	Objects         *gcs.ObjectsService
	Redis           *redisx.Client
	Bucket, Derived string
	RegionalPercent float64
	Recovery        bool
	Clock           clock.Clock
	Sign            func(context.Context, apix.Call, string, string) (string, error)
}

// ForOwner fixes a single storage destination for all probes and retries in this request.
func (a Artifacts) ForOwner(ctx context.Context, c apix.Call) synchttp.PlaybackArtifacts {
	uid := c.Tenant()
	if a.Derived == "" || a.RegionalStage == "" || !(a.RegionalPercent >= 0 && a.RegionalPercent <= 100) {
		return a
	}
	h := sha256.Sum256([]byte("audio-archive:" + uid))
	if float64(binary.BigEndian.Uint64(h[:8]))/18446744073709551616*100 < a.RegionalPercent || a.regionalMember(ctx, c) {
		a.Bucket = a.Derived
	}
	return a
}

func (a Artifacts) regionalMember(ctx context.Context, c apix.Call) bool {
	uid := c.Tenant()
	if len(uid) > 256 || strings.TrimSpace(uid) != uid || strings.HasPrefix(uid, "_ramp") || strings.Contains(uid, "/") {
		return false
	}
	var doc struct {
		Cohorts map[string]map[string]bool `firestore:"cohorts"`
	}
	err := a.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		doc.Cohorts = nil
		_, err := tx.RolloutCohorts(&doc)
		return err
	})
	return err == nil && doc.Cohorts[a.RegionalStage]["audio-archive"]
}

func rendition(uid, id, name string, legacy bool) string {
	if legacy {
		return "merged/" + uid + "/" + id + "/" + name + ".wav"
	}
	return "playback/" + uid + "/" + id + "/" + name + ".mp3"
}

func gcsCode(err error, code int) bool {
	response, ok := errors.AsType[*googleapi.Error](err)
	return ok && response.Code == code
}

func (a Artifacts) metadata(ctx context.Context, bucket, path string, exists bool) (*gcs.Object, bool, error) {
	req := a.Objects.Get(bucket, path)
	if exists {
		req = req.Fields("name")
	}
	obj, err := req.Context(ctx).Do()
	if gcsCode(err, http.StatusNotFound) {
		return nil, false, nil
	}
	return obj, err == nil, err
}

// Signed checks existence even on a Redis hit. Legacy WAVs also expire by metadata.
func (a Artifacts) Signed(ctx context.Context, c apix.Call, id, name string, legacy bool) (string, error) {
	if err := c.Err(); err != nil {
		return "", err
	}
	bucket, path := a.Bucket, rendition(c.Tenant(), id, name, legacy)
	_, found, err := a.metadata(ctx, bucket, path, true)
	if !found {
		return "", err
	}
	if legacy {
		obj, found, e := a.metadata(ctx, bucket, path, false)
		if !found {
			return "", e
		}
		if expiry, e := time.Parse(time.RFC3339Nano, obj.Metadata["expires_at"]); e == nil && !a.Clock.Now().Before(expiry) {
			return "", nil
		}
	}
	key := "urls:" + path
	if bucket == a.Derived {
		key = "urls:" + bucket + "/" + path
	}
	value, _, err := a.Redis.Get(ctx, key)
	if err != nil || value != "" {
		return value, err
	}
	value, err = a.Sign(ctx, c, bucket, path)
	if err != nil {
		return "", err
	}
	a.cacheURL(ctx, key, value)
	return value, nil
}

func (a Artifacts) marker(ctx context.Context, bucket, path string, generation int64) (string, error) {
	req := a.Objects.Get(bucket, path)
	if generation != 0 {
		req = req.IfGenerationMatch(generation)
	}
	response, err := req.Context(ctx).Download()
	if gcsCode(err, http.StatusNotFound) || generation != 0 && gcsCode(err, http.StatusPreconditionFailed) {
		return "", nil
	}
	if err != nil {
		return "", err
	}
	raw, err := io.ReadAll(io.LimitReader(response.Body, 65537))
	if err = errors.Join(err, response.Body.Close()); err != nil {
		return "", err
	}
	if len(raw) > 65536 || !utf8.Valid(raw) {
		return "", nil
	}
	return string(raw), nil
}

// Failure returns a retry epoch only after the failed generation's cooldown.
func (a Artifacts) Failure(ctx context.Context, c apix.Call, id, name, fingerprint string) (bool, string, error) {
	if err := c.Err(); err != nil {
		return false, "", err
	}
	bucket := a.Bucket
	path := "playback/" + c.Tenant() + "/" + id + "/" + name + ".unavailable"
	if fingerprint != "" {
		content, err := a.marker(ctx, bucket, path, 0)
		prefix, _, _ := strings.Cut(content, ":")
		if err != nil || prefix != fingerprint {
			return false, "", err
		}
	} else {
		_, found, err := a.metadata(ctx, bucket, path, true)
		if !found {
			return false, "", err
		}
	}
	if !a.Recovery {
		return true, "", nil
	}
	obj, found, err := a.metadata(ctx, bucket, path, false)
	if !found || obj.Generation == 0 {
		return true, "", err
	}
	if !retryDue(obj.Updated, a.Clock.Now()) {
		return true, "", nil
	}
	value, err := a.marker(ctx, bucket, path, obj.Generation)
	if err != nil {
		return true, "", err
	}
	if fingerprint == "" && value == "merge_failed" || fingerprint != "" && (value == fingerprint+":merge_failed" || value == fingerprint+":piece_readiness_expired") {
		return true, fmt.Sprintf("mf%d", obj.Generation), nil
	}
	return true, "", nil
}

func retryDue(raw string, now time.Time) bool {
	t, err := time.Parse(time.RFC3339Nano, raw)
	return err == nil && now.Sub(t) >= 15*time.Minute
}

// Python returns the signed URL even if the cache write fails.
func (a Artifacts) cacheURL(ctx context.Context, key, value string) {
	if err := a.Redis.SetEX(ctx, key, value, 3599*time.Second); err != nil {
		return
	}
}

// Download bounds in-process rendition buffering to the platform's fixed response size.
// Larger bodies stay on the existing streaming service.
func (a Artifacts) Download(ctx context.Context, c apix.Call, id, name string, legacy bool) (body []byte, large bool, err error) {
	if err = c.Err(); err != nil {
		return nil, false, err
	}
	response, err := a.Objects.Get(a.Bucket, rendition(c.Tenant(), id, name, legacy)).Context(ctx).Download()
	if gcsCode(err, http.StatusNotFound) {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, err
	}
	defer func() { err = errors.Join(err, response.Body.Close()) }()
	const bound = 32 << 20
	if response.ContentLength > bound {
		return nil, true, nil
	}
	body, err = io.ReadAll(io.LimitReader(response.Body, bound+1))
	return body, len(body) > bound, err
}
