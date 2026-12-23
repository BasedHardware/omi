package batchobjects

import (
	"bytes"
	"context"
	"errors"
	"io"
	"net/http"
	"strings"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const maxSessionObject = 256 << 20

// SessionObjects stages and retrieves session audio and compute results.
type SessionObjects struct {
	Store
	Codec crypt.Codec
}

var _ session.ObjectStore = SessionObjects{}

func (s SessionObjects) prefix(uid string, key session.IdempotencyKey) string {
	return s.sessionOwnerRoot(uid) + string(key) + "/"
}

func (s SessionObjects) sessionOwnerRoot(uid string) string {
	return "batch-pipeline/" + s.Namespace + "/session-staging/owners/" + hashID(uid) + "/"
}

// Stage stores audio under its owner and chunk key.
func (s SessionObjects) Stage(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, audio []byte) (session.ObjectRef, error) {
	ref, _, err := s.StageCreated(ctx, a, key, audio)
	return ref, err
}

// StageCreated distinguishes generations this admission created from those
// recovered on retry. Only fresh generations are eligible for rollback.
func (s SessionObjects) StageCreated(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, audio []byte) (session.ObjectRef, bool, error) {
	if err := a.Err(); err != nil {
		return session.ObjectRef{}, false, err
	}
	if !validSessionKey(key) || s.Objects == nil || len(audio) == 0 || len(audio) > maxSessionObject/2 {
		return session.ObjectRef{}, false, ErrObjectRef
	}
	name := s.prefix(a.Tenant(), key) + "audio"
	plain := append([]byte("audio:"+string(key)+":"), audio...)
	sealed, err := s.Codec.Seal(a.Tenant(), plain)
	if err != nil {
		return session.ObjectRef{}, false, err
	}
	object := &gcs.Object{Name: name, ContentType: "application/octet-stream"}
	created, err := s.Objects.Insert(s.Bucket, object).IfGenerationMatch(0).
		Media(strings.NewReader(sealed), googleapi.ChunkSize(0)).Context(ctx).Do()
	fresh := err == nil
	if failure, ok := errors.AsType[*googleapi.Error](err); ok && failure.Code == http.StatusPreconditionFailed {
		created, err = s.Objects.Get(s.Bucket, name).Context(ctx).Do()
	}
	if err != nil || created == nil || created.Generation <= 0 {
		return session.ObjectRef{}, false, ErrStorageCall
	}
	return session.ObjectRef{URI: "gs://" + s.Bucket + "/" + name, Generation: created.Generation}, fresh, nil
}

// Refresh writes the same audio over ref's generation, so the object's age,
// which the staging lifecycle and a hold's deadline count, starts again. It
// replaces only that generation and never deletes it first; if another upload
// already replaced it, the current generation is returned.
func (s SessionObjects) Refresh(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef, audio []byte) (session.ObjectRef, error) {
	loc, err := s.reference(a, key, ref, false)
	if err != nil || len(audio) == 0 || len(audio) > maxSessionObject/2 {
		return session.ObjectRef{}, ErrObjectRef
	}
	sealed, err := s.Codec.Seal(a.Tenant(), append([]byte("audio:"+string(key)+":"), audio...))
	if err != nil {
		return session.ObjectRef{}, err
	}
	object := &gcs.Object{Name: loc.name, ContentType: "application/octet-stream"}
	written, err := s.Objects.Insert(s.Bucket, object).IfGenerationMatch(ref.Generation).
		Media(strings.NewReader(sealed), googleapi.ChunkSize(0)).Context(ctx).Do()
	if failure, ok := errors.AsType[*googleapi.Error](err); ok && failure.Code == http.StatusPreconditionFailed {
		written, err = s.Objects.Get(s.Bucket, loc.name).Context(ctx).Do()
	}
	if err != nil || written == nil || written.Generation <= 0 {
		return session.ObjectRef{}, ErrStorageCall
	}
	return session.ObjectRef{URI: ref.URI, Generation: written.Generation}, nil
}

func validSessionKey(key session.IdempotencyKey) bool {
	return len(key) == 64 && strings.Trim(string(key), "0123456789abcdef") == ""
}

// Open reads the staged audio for a chunk.
func (s SessionObjects) Open(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef) ([]byte, error) {
	return s.readSessionObject(ctx, a, key, ref, false)
}

// OpenResult reads the result object for a chunk.
func (s SessionObjects) OpenResult(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef) ([]byte, error) {
	return s.readSessionObject(ctx, a, key, ref, true)
}

func (s SessionObjects) reference(a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef, result bool) (address, error) {
	if err := a.Err(); err != nil {
		return address{}, err
	}
	loc, fragment, err := parseRef(ref.URI)
	if err != nil || fragment != "" || !validSessionKey(key) || ref.Generation <= 0 ||
		s.Objects == nil || loc.bucket != s.Bucket {
		return address{}, ErrObjectRef
	}
	name, ok := strings.CutPrefix(loc.name, s.prefix(a.Tenant(), key))
	if !ok || (!result && name != "audio") || (result && !validSessionResultName(name)) {
		return address{}, ErrObjectRef
	}
	return loc, nil
}

func validSessionResultName(name string) bool {
	id, ok := strings.CutPrefix(name, "results/")
	return ok && len(id) == 32 && strings.Trim(id, "0123456789abcdef") == ""
}

func (s SessionObjects) readSessionObject(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef, result bool) ([]byte, error) {
	loc, err := s.reference(a, key, ref, result)
	if err != nil {
		return nil, err
	}
	resp, err := s.Objects.Get(loc.bucket, loc.name).Generation(ref.Generation).Context(ctx).Download()
	if err != nil {
		return nil, ErrStorageCall
	}
	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxSessionObject+1))
	if closeErr := resp.Body.Close(); err != nil || closeErr != nil || len(raw) > maxSessionObject {
		return nil, ErrStorageCall
	}
	plain, err := s.Codec.Open(a.Tenant(), string(raw))
	kind := "audio:"
	if result {
		kind = "result:"
	}
	data, ok := bytes.CutPrefix(plain, []byte(kind+string(key)+":"))
	if err != nil || !ok {
		return nil, ErrObjectRef
	}
	return data, nil
}

// Delete removes the staged audio for a chunk.
func (s SessionObjects) Delete(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef) error {
	return s.deleteSessionObject(ctx, a, key, ref, false)
}

// DeleteResult removes the result object for a chunk.
func (s SessionObjects) DeleteResult(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef) error {
	return s.deleteSessionObject(ctx, a, key, ref, true)
}

func (s SessionObjects) deleteSessionObject(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef, result bool) error {
	loc, err := s.reference(a, key, ref, result)
	if err != nil {
		return err
	}
	return s.deleteGeneration(ctx, loc, ref.Generation, true)
}
