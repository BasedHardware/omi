package batchobjects

import (
	"bytes"
	"context"
	"errors"
	"io"
	"net/http"
	"strings"

	"golang.org/x/sync/errgroup"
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
	object, fresh, err := s.stage(ctx, a, key, audio, 0)
	return s.stagedRef(object), fresh, err
}

func (s SessionObjects) stagedRef(object *gcs.Object) session.ObjectRef {
	if object == nil {
		return session.ObjectRef{}
	}
	return session.ObjectRef{URI: "gs://" + s.Bucket + "/" + object.Name, Generation: object.Generation}
}

// Restage puts a new attempt's audio in place of the copy an ended attempt left.
// The bucket deletes a copy by its age, so reusing that one would leave the new
// attempt less time than a first upload has. A copy under a hold is not deleted by
// age and cannot be replaced, so it is reused without a write. Any other copy belongs
// to another upload of the same audio and is reused too.
func (s SessionObjects) Restage(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ended session.ObjectRef, audio []byte) (session.ObjectRef, bool, error) {
	if a.Err() != nil || !validSessionKey(key) || s.Objects == nil {
		return session.ObjectRef{}, false, ErrObjectRef
	}
	var replace int64
	current, err := s.Objects.Get(s.Bucket, s.audioName(a, key)).Context(ctx).Do()
	if failure, ok := errors.AsType[*googleapi.Error](err); err != nil && (!ok || failure.Code != http.StatusNotFound) {
		return session.ObjectRef{}, false, ErrStorageCall
	}
	if err == nil && underHold(current) && current.Generation > 0 {
		current.Name = s.audioName(a, key)
		return s.stagedRef(current), true, nil
	}
	if err == nil && current.Generation == ended.Generation {
		replace = ended.Generation
	}
	object, fresh, err := s.stage(ctx, a, key, audio, replace)
	return s.stagedRef(object), err == nil && !fresh && underHold(object), err
}

func underHold(object *gcs.Object) bool {
	return object.TemporaryHold || object.EventBasedHold
}

func (s SessionObjects) audioName(a queue.Admitting, key session.IdempotencyKey) string {
	return s.prefix(a.Tenant(), key) + "audio"
}

// duplicateCalls bounds the copies that one Duplicate call makes at once: a publication has four seconds.
const duplicateCalls = 8

// Duplicate copies the audio of chunks under other keys, and answers in their order. A copy that is there already is
// kept: its name says whose it is. Audio that is gone, or that nobody can read any more, has an empty reference.
func (s SessionObjects) Duplicate(ctx context.Context, a queue.Admitting, chunks []session.Chunk, key func(session.Chunk) session.IdempotencyKey) ([]session.ObjectRef, error) {
	if s.Objects == nil {
		return nil, ErrObjectRef
	}
	copies, uid := make([]session.ObjectRef, len(chunks)), a.Tenant()
	group, work := errgroup.WithContext(ctx)
	group.SetLimit(duplicateCalls)
	for i, c := range chunks {
		if c.Object == (session.ObjectRef{}) {
			continue
		}
		loc, err := s.reference(a, c.Key, c.Object, false)
		if a.Err() == nil && errors.Is(err, ErrObjectRef) {
			continue
		}
		if err != nil {
			return nil, errors.Join(err, group.Wait())
		}
		group.Go(func() (err error) {
			copies[i], err = s.duplicate(work, uid, loc, c, key(c))
			return err
		})
	}
	return copies, errors.Join(group.Wait(), a.Err())
}

func (s SessionObjects) duplicate(ctx context.Context, uid string, from address, c session.Chunk, to session.IdempotencyKey) (session.ObjectRef, error) {
	if !validSessionKey(to) {
		return session.ObjectRef{}, ErrObjectRef
	}
	made, err := s.current(ctx, address{bucket: s.Bucket, name: s.prefix(uid, to) + "audio"}, false)
	if err != nil || made.Generation > 0 {
		return made, err
	}
	sound, err := s.read(ctx, uid, c.Key, from, c.Object.Generation, false)
	if errors.Is(err, session.ErrCopyGone) || errors.Is(err, ErrObjectRef) {
		return session.ObjectRef{}, nil
	}
	if err != nil {
		return session.ObjectRef{}, err
	}
	object, _, err := s.write(ctx, uid, to, sound, 0)
	return s.stagedRef(object), err
}

// Renew copies a chunk's audio onto its own name, which gives it a new age. The bucket has no versions, so
// nothing is left of the old copy. A copy that is not at that generation was renewed or replaced before, and the
// one that is there now is returned. No copy is an empty reference. A copy under a hold cannot be replaced and does
// not end with its age: it is returned as it is.
func (s SessionObjects) Renew(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, old session.ObjectRef) (session.ObjectRef, error) {
	loc, err := s.reference(a, key, old, false)
	if err != nil {
		return session.ObjectRef{}, err
	}
	call := s.Objects.Rewrite(loc.bucket, loc.name, loc.bucket, loc.name, &gcs.Object{}).
		SourceGeneration(old.Generation).IfGenerationMatch(old.Generation).Context(ctx)
	for {
		moved, moveErr := call.Do()
		if failure, ok := errors.AsType[*googleapi.Error](moveErr); ok &&
			(failure.Code == http.StatusNotFound || failure.Code == http.StatusPreconditionFailed || failure.Code == http.StatusForbidden) {
			return s.current(ctx, loc, failure.Code == http.StatusForbidden)
		}
		if moveErr != nil {
			return session.ObjectRef{}, ErrStorageCall
		}
		if moved.Done {
			if moved.Resource == nil || moved.Resource.Generation <= 0 {
				return session.ObjectRef{}, ErrStorageCall
			}
			return session.ObjectRef{URI: old.URI, Generation: moved.Resource.Generation}, nil
		}
		call.RewriteToken(moved.RewriteToken)
	}
}

// current is the copy under a chunk's name, or an empty reference. After a refusal only a hold explains why the copy
// could not be replaced.
func (s SessionObjects) current(ctx context.Context, loc address, refused bool) (session.ObjectRef, error) {
	found, err := s.Objects.Get(loc.bucket, loc.name).Fields("generation", "temporaryHold", "eventBasedHold").Context(ctx).Do()
	if failure, ok := errors.AsType[*googleapi.Error](err); ok && failure.Code == http.StatusNotFound && !refused {
		return session.ObjectRef{}, nil
	}
	if err != nil || found.Generation <= 0 || refused && !underHold(found) {
		return session.ObjectRef{}, ErrStorageCall
	}
	return session.ObjectRef{URI: "gs://" + loc.bucket + "/" + loc.name, Generation: found.Generation}, nil
}

// stage writes the audio only while the name still holds generation replace, zero
// for no copy, and otherwise returns the copy that is there. The bucket may also
// refuse the write because that copy is under a hold. A refusal for any other
// reason stays a failure.
func (s SessionObjects) stage(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, audio []byte, replace int64) (*gcs.Object, bool, error) {
	if err := a.Err(); err != nil {
		return nil, false, err
	}
	return s.write(ctx, a.Tenant(), key, audio, replace)
}

func (s SessionObjects) write(ctx context.Context, uid string, key session.IdempotencyKey, audio []byte, replace int64) (*gcs.Object, bool, error) {
	if !validSessionKey(key) || s.Objects == nil || len(audio) == 0 || len(audio) > maxSessionObject/2 {
		return nil, false, ErrObjectRef
	}
	name := s.prefix(uid, key) + "audio"
	plain := append([]byte("audio:"+string(key)+":"), audio...)
	sealed, err := s.Codec.Seal(uid, plain)
	if err != nil {
		return nil, false, err
	}
	object := &gcs.Object{Name: name, ContentType: "application/octet-stream"}
	created, err := s.Objects.Insert(s.Bucket, object).IfGenerationMatch(replace).
		Media(strings.NewReader(sealed), googleapi.ChunkSize(0)).Context(ctx).Do()
	fresh := err == nil
	if failure, ok := errors.AsType[*googleapi.Error](err); ok && (failure.Code == http.StatusPreconditionFailed || failure.Code == http.StatusForbidden) {
		created, err = s.Objects.Get(s.Bucket, name).Context(ctx).Do()
		if err == nil && failure.Code == http.StatusForbidden && !underHold(created) {
			return nil, false, ErrStorageCall
		}
	}
	if err != nil || created == nil || created.Generation <= 0 {
		return nil, false, ErrStorageCall
	}
	created.Name = name
	return created, fresh, nil
}

func validSessionKey(key session.IdempotencyKey) bool {
	return len(key) == 64 && strings.Trim(string(key), "0123456789abcdef") == ""
}

// Open reads the staged audio for a chunk.
func (s SessionObjects) Open(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef) ([]byte, error) {
	return s.readSessionObject(ctx, a, key, ref, false)
}

// storedLookups bounds the parallel metadata reads of one Stored call.
const storedLookups = 64

// Stored reports, for each chunk, whether its staged audio still exists at exactly
// the generation it names. Any failure but the bucket's own "not found" is an
// error for the whole call, not an absence.
func (s SessionObjects) Stored(ctx context.Context, a queue.Admitting, chunks []session.Chunk) ([]bool, error) {
	stored := make([]bool, len(chunks))
	group, lookup := errgroup.WithContext(ctx)
	group.SetLimit(storedLookups)
	for i, c := range chunks {
		loc, err := s.reference(a, c.Key, c.Object, false)
		if err != nil {
			return nil, errors.Join(err, group.Wait())
		}
		group.Go(func() (err error) {
			stored[i], err = s.exists(lookup, loc, c.Object.Generation)
			return err
		})
	}
	return stored, group.Wait()
}

func (s SessionObjects) exists(ctx context.Context, loc address, generation int64) (bool, error) {
	_, err := s.Objects.Get(loc.bucket, loc.name).Generation(generation).Fields("generation").Context(ctx).Do()
	if failure, ok := errors.AsType[*googleapi.Error](err); ok && failure.Code == http.StatusNotFound {
		return false, nil
	}
	if err != nil {
		return false, ErrStorageCall
	}
	return true, nil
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
	return s.read(ctx, a.Tenant(), key, loc, ref.Generation, result)
}

func (s SessionObjects) read(ctx context.Context, uid string, key session.IdempotencyKey, loc address, generation int64, result bool) ([]byte, error) {
	resp, err := s.Objects.Get(loc.bucket, loc.name).Generation(generation).Context(ctx).Download()
	if failure, ok := errors.AsType[*googleapi.Error](err); ok && failure.Code == http.StatusNotFound && !result {
		return nil, session.ErrCopyGone
	}
	if err != nil {
		return nil, ErrStorageCall
	}
	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxSessionObject+1))
	if closeErr := resp.Body.Close(); err != nil || closeErr != nil || len(raw) > maxSessionObject {
		return nil, ErrStorageCall
	}
	plain, err := s.Codec.Open(uid, string(raw))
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
