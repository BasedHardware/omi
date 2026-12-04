package batchfollow

import (
	"context"
	"errors"
	"net/http"
	"strconv"
	"strings"

	"google.golang.org/api/googleapi"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/objectlake"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// AudioRenditions provides the existing Python-compatible waveform rendition
// and complete playback manifest codecs. It performs no conversation writes.
type AudioRenditions interface {
	Stage(ctx context.Context, g queue.Guarded, plan AudioPlan) ([]batch.ObjectRef, error)
	Manifest(ctx context.Context, g queue.Guarded, target string) ([]map[string]any, error)
}

// ObjectAudio performs generation-matched private object copies. The current
// objectlake API reads transcripts only; the JSON storage client supplies the
// generation preconditions at this boundary.
type ObjectAudio struct {
	AudioRenditions
	Storage       *storage.Service
	StageBucket   string
	PrivateBucket string
}

func objectName(ref batch.ObjectRef) (bucket, key string, err error) {
	uri, matched := strings.CutPrefix(ref.URI, "gs://")
	name, generation, pinned := strings.Cut(uri, "#")
	if pinned && generation != strconv.FormatInt(ref.Generation, 10) {
		return "", "", objectlake.ErrCorrupt
	}
	bucket, key, found := strings.Cut(name, "/")
	if !matched || !found || !component(bucket) || key == "" || ref.Generation <= 0 {
		return "", "", objectlake.ErrCorrupt
	}
	for part := range strings.SplitSeq(key, "/") {
		if !component(part) {
			return "", "", objectlake.ErrCorrupt
		}
	}
	return bucket, key, nil
}

func component(s string) bool {
	return s != "" && s != "." && s != ".." && !strings.ContainsAny(s, "/\\") &&
		strings.IndexFunc(s, func(c rune) bool { return c < 32 }) < 0
}

func objectError(err error) error {
	if err == nil || errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) ||
		errors.Is(err, queue.ErrLease) || errors.Is(err, objectlake.ErrAbsent) || errors.Is(err, objectlake.ErrChanged) {
		return err
	}
	api, ok := errors.AsType[*googleapi.Error](err)
	if ok {
		switch api.Code {
		case http.StatusNotFound:
			return objectlake.ErrAbsent
		case http.StatusPreconditionFailed:
			return objectlake.ErrChanged
		}
	}
	return objectlake.ErrUnavailable
}

// Current checks the live object, including when object versioning retains the
// older generation. A replaced generation can never be read as the pinned one.
func (a ObjectAudio) Current(ctx context.Context, g queue.Guarded, ref batch.ObjectRef) error {
	if err := g.Err(); err != nil {
		return err
	}
	bucket, key, err := objectName(ref)
	if err != nil {
		return err
	}
	if a.Storage == nil || bucket != a.PrivateBucket && bucket != a.StageBucket {
		return ErrConfiguration
	}
	_, err = a.Storage.Objects.Get(bucket, key).IfGenerationMatch(ref.Generation).Context(ctx).Do()
	return objectError(err)
}

// Copy reads the donor's live generation and creates only in the same owner's
// private prefix. A lost response is recovered by verifying the destination
// against the same immutable source identity.
func (a ObjectAudio) Copy(ctx context.Context, g queue.Guarded, from batch.ObjectRef, target string) (batch.ObjectRef, error) {
	if err := g.Err(); err != nil {
		return batch.ObjectRef{}, err
	}
	bucket, sourceKey, err := objectName(from)
	if err != nil {
		return batch.ObjectRef{}, err
	}
	parts := strings.Split(sourceKey, "/")
	if a.Storage == nil || bucket != a.PrivateBucket || len(parts) != 4 ||
		parts[0] != "chunks" || parts[1] != g.Tenant() || !component(target) {
		return batch.ObjectRef{}, objectlake.ErrRestricted
	}
	if parts[2] == target {
		return from, a.Current(ctx, g, from)
	}
	parts[2] = target
	destKey := strings.Join(parts, "/")
	source, err := a.Storage.Objects.Get(bucket, sourceKey).IfGenerationMatch(from.Generation).Context(ctx).Do()
	if err != nil {
		return batch.ObjectRef{}, objectError(err)
	}
	dest, err := a.Storage.Objects.Copy(bucket, sourceKey, bucket, destKey, &storage.Object{}).
		IfSourceGenerationMatch(from.Generation).IfGenerationMatch(0).Context(ctx).Do()
	if api, ok := errors.AsType[*googleapi.Error](err); ok && api.Code == http.StatusPreconditionFailed {
		dest, err = a.recoverCopy(ctx, bucket, sourceKey, from.Generation, source, destKey)
	}
	if err != nil {
		if errors.Is(err, objectlake.ErrChanged) {
			return batch.ObjectRef{}, err
		}
		return batch.ObjectRef{}, objectError(err)
	}
	if dest == nil || dest.Generation <= 0 {
		return batch.ObjectRef{}, objectlake.ErrUnavailable
	}
	return batch.ObjectRef{URI: "gs://" + bucket + "/" + destKey, Generation: dest.Generation}, g.Err()
}

func (a ObjectAudio) recoverCopy(ctx context.Context, bucket, sourceKey string, generation int64, source *storage.Object, destKey string) (*storage.Object, error) {
	if source == nil {
		return nil, objectlake.ErrChanged
	}
	if _, err := a.Storage.Objects.Get(bucket, sourceKey).IfGenerationMatch(generation).Context(ctx).Do(); err != nil {
		return nil, err
	}
	dest, err := a.Storage.Objects.Get(bucket, destKey).Context(ctx).Do()
	if err != nil {
		return nil, err
	}
	if dest.Size != source.Size || source.Crc32c == "" || dest.Crc32c != source.Crc32c ||
		source.Md5Hash != "" && source.Md5Hash != dest.Md5Hash {
		return nil, objectlake.ErrChanged
	}
	return dest, nil
}
