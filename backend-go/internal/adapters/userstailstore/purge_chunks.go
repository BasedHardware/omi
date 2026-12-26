package userstailstore

import (
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"net"
	"strings"
	"time"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (r *purgeRun) chunks(ctx context.Context, prefix string) error {
	if r.DeleteChunks != nil {
		return r.DeleteChunks(ctx, prefix)
	}
	bucket := r.Archives[0]
	versions, err := r.chunkVersions(ctx, bucket, prefix)
	if err != nil {
		return err
	}
	for _, item := range versions {
		if err = r.deleteChunk(ctx, bucket, item); err != nil {
			return err
		}
	}
	remaining, err := r.chunkVersions(ctx, bucket, prefix)
	if err != nil {
		return err
	}
	if len(remaining) > 0 {
		return errPending
	}
	return nil
}

func (r *purgeRun) chunkVersions(ctx context.Context, bucket, prefix string) ([]*gcs.Object, error) {
	var chunks []*gcs.Object
	err := r.Objects.List(bucket).Prefix(prefix).Versions(true).Pages(ctx, func(page *gcs.Objects) error {
		for _, item := range page.Items {
			if !strings.HasPrefix(item.Name, prefix) || item.Generation <= 0 || item.Metageneration <= 0 {
				return errUnsupported
			}
			chunks = append(chunks, item)
		}
		return nil
	})
	return chunks, err
}

func (r *purgeRun) deleteChunk(ctx context.Context, bucket string, item *gcs.Object) error {
	target := fmt.Sprintf("[%s, %s, %d, %d]", captureString(bucket), captureString(item.Name), item.Generation, item.Metageneration)
	if err := r.erase(ctx, r.token, func(tx *docstore.Tx) error {
		return tx.Update(r.gate, doc{"remote_inflight": true, "remote_inflight_at": r.Clock.Now(), "remote_target": target, "audio_recover_at": r.Clock.Now().Add(90 * time.Second)})
	}); err != nil {
		return err
	}
	settled, err := r.removeVersion(ctx, bucket, item)
	if !settled {
		return err
	}
	clearErr := r.fenced(ctx, func(tx *docstore.Tx) error {
		gate, e := r.gateOwner(tx, r.token)
		if e != nil {
			return e
		}
		if gate["remote_target"] != target {
			return errSuperseded
		}
		return tx.Update(r.gate, doc{"remote_inflight": false, "remote_inflight_at": nil, "remote_target": nil, "audio_recover_at": r.Clock.Now().Add(90 * time.Second)})
	})
	return errors.Join(err, clearErr)
}

// All retries under one gate share a 30-second allowance. A later rejection
// cannot settle an unanswered attempt unless the version has gone or changed.
func (r *purgeRun) removeVersion(ctx context.Context, bucket string, item *gcs.Object) (bool, error) {
	started := r.Clock.Now()
	var slept time.Duration
	defer func() {
		if slept > 0 {
			r.audioRetries += max(slept, r.Clock.Now().Sub(started))
		}
	}()
	uncertain := false
	for backoff := time.Second; ; backoff = min(time.Minute, backoff*2) {
		call, cancel := context.WithTimeout(ctx, 10*time.Second)
		err := r.Objects.Delete(bucket, item.Name).Generation(item.Generation).IfGenerationMatch(item.Generation).IfMetagenerationMatch(item.Metageneration).Context(call).Do()
		cancel()
		if err == nil {
			return true, nil
		}
		status, known := errors.AsType[*googleapi.Error](err)
		rejected := known && status.Code >= 400 && status.Code < 500
		if !retryChunk(err, status) {
			return chunkResult(err, status, rejected, uncertain)
		}
		var jitter [1]byte
		rand.Read(jitter[:])
		d := backoff * time.Duration(int(jitter[0])+1) / 256
		if d+max(slept, r.Clock.Now().Sub(started))+r.audioRetries > 30*time.Second {
			return chunkResult(err, status, rejected, uncertain)
		}
		if !rejected {
			uncertain = true
		}
		if err = r.wait(ctx, d); err != nil {
			return false, err
		}
		slept += d
	}
}

func retryChunk(err error, status *googleapi.Error) bool {
	if status == nil {
		_, transport := errors.AsType[net.Error](err)
		return transport
	}
	switch status.Code {
	case 408, 429, 500, 502, 503, 504:
		return true
	}
	return false
}

func chunkResult(err error, status *googleapi.Error, rejected, uncertain bool) (bool, error) {
	if !rejected || uncertain && status.Code != 404 && status.Code != 412 {
		return false, err
	}
	if uncertain && status.Code == 404 || chunkRace(status) {
		return true, nil
	}
	return true, err
}

func chunkRace(err *googleapi.Error) bool {
	if len(err.Errors) == 0 {
		return false
	}
	reason := err.Errors[0].Reason
	switch err.Code {
	case 404:
		return reason == "notFound" || reason == "noSuchObject" || reason == "NotFound"
	case 412:
		return reason == "conditionNotMet"
	case 403:
		return reason == "objectUnderActiveHold" || reason == "retentionPolicyNotMet"
	}
	return false
}
