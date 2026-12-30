package batchobjects

import (
	"context"
	"errors"
	"net/http"
	"strings"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func heldPrefix(staging string) string {
	return strings.Replace(staging, "/session-staging/owners/", "/session-held/owners/", 1)
}

// CopyHeld never accepts a result, an upload original or another chunk. Use a
// deterministic destination so a lost reply leaves a discoverable purge target.
func (s SessionObjects) CopyHeld(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef) (session.ObjectRef, error) {
	loc, err := s.reference(a, key, ref, false)
	if err != nil || loc.name != s.audioName(a, key) {
		return session.ObjectRef{}, ErrObjectRef
	}
	src, err := s.Objects.Get(s.Bucket, loc.name).Generation(ref.Generation).Context(ctx).Do()
	if err != nil || src.Generation != ref.Generation || src.Size == 0 || src.Crc32c == "" || underHold(src) {
		return session.ObjectRef{}, ErrStorageCall
	}
	name := heldPrefix(loc.name)
	dst, err := s.Objects.Copy(s.Bucket, loc.name, s.Bucket, name, &gcs.Object{StorageClass: "COLDLINE"}).
		SourceGeneration(ref.Generation).IfSourceGenerationMatch(ref.Generation).IfGenerationMatch(0).Context(ctx).Do()
	if failure, ok := errors.AsType[*googleapi.Error](err); ok && failure.Code == http.StatusPreconditionFailed {
		dst, err = s.Objects.Get(s.Bucket, name).Context(ctx).Do()
	}
	if err != nil || dst.Generation <= 0 || dst.Name != name || dst.StorageClass != "COLDLINE" || dst.Crc32c != src.Crc32c || dst.Size != src.Size {
		return session.ObjectRef{}, ErrStorageCall
	}
	return s.stagedRef(dst), nil
}
