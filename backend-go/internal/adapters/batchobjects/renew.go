package batchobjects

import (
	"context"
	"errors"
	"maps"
	"net/http"
	"strconv"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// renewedFrom is the metadata of a renewed copy that names the generation it replaced. Python's saver reads it
// too (utils/batch_pipeline/session_objects.py): a row may name the copy before while the renewal is recorded.
const renewedFrom = "renewed_from"

// ErrUnderHold means that the bucket keeps the copy whatever its age, so it needs no renewal and takes none.
var ErrUnderHold = errors.New("batch objects: copy under a hold")

// Renew writes a staged copy onto its own name, so that the bucket, which removes a copy by its age, keeps the
// same bytes for another term. copied is false when an earlier call wrote the copy and its caller did not record
// it. The caller holds the owner's shared privacy lock until the new generation is recorded.
func (s SessionObjects) Renew(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef) (fresh session.ObjectRef, copied bool, err error) {
	loc, err := s.reference(a, key, ref, false)
	if err != nil {
		return fresh, false, err
	}
	current, err := s.Objects.Get(loc.bucket, loc.name).Context(ctx).Do()
	if failure, ok := errors.AsType[*googleapi.Error](err); ok && failure.Code == http.StatusNotFound {
		return fresh, false, session.ErrCopyGone
	}
	if err != nil || current.Generation <= 0 {
		return fresh, false, ErrStorageCall
	}
	replaced := strconv.FormatInt(ref.Generation, 10)
	switch {
	case current.Generation != ref.Generation && current.Metadata[renewedFrom] == replaced:
		return session.ObjectRef{URI: ref.URI, Generation: current.Generation}, false, nil
	case current.Generation != ref.Generation:
		return fresh, false, session.ErrCopyGone // Another upload wrote this one.
	case underHold(current):
		return fresh, false, ErrUnderHold
	}
	// A rewrite with a body takes the metadata from it alone.
	body := &gcs.Object{ContentType: current.ContentType, StorageClass: current.StorageClass, Metadata: map[string]string{}}
	maps.Copy(body.Metadata, current.Metadata)
	body.Metadata[renewedFrom] = replaced
	generation, err := s.rewrite(ctx, loc, ref.Generation, body)
	if err != nil {
		return fresh, false, err
	}
	return session.ObjectRef{URI: ref.URI, Generation: generation}, true, nil
}

// rewrite copies one generation onto its own name, only while the name still holds it.
func (s SessionObjects) rewrite(ctx context.Context, loc address, generation int64, body *gcs.Object) (int64, error) {
	token := ""
	for {
		call := s.Objects.Rewrite(loc.bucket, loc.name, loc.bucket, loc.name, body).SourceGeneration(generation).
			IfSourceGenerationMatch(generation).IfGenerationMatch(generation).Context(ctx)
		if token != "" {
			call.RewriteToken(token)
		}
		step, err := call.Do()
		switch {
		case err != nil:
			return 0, ErrStorageCall
		case step.Done && step.Resource != nil && step.Resource.Generation > 0:
			return step.Resource.Generation, nil
		case step.Done || step.RewriteToken == "" || step.RewriteToken == token:
			return 0, ErrStorageCall
		}
		token = step.RewriteToken
	}
}
