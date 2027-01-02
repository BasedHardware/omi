// Package pushdcustody commits a pusher's private-cloud PCM window to GCS as one immutable
// media object and one content-addressed manifest, the PCM path of Python's
// commit_pcm_window. A receipt is returned only after both objects commit and the owner
// fence allowed each one before and after its write.
package pushdcustody

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"net/http"
	"strconv"
	"strings"
	"time"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Errors a caller can match with errors.Is. A fence refusal is returned as the fence's own
// error, so the caller sees an owner being deleted as such.
var (
	// ErrStorage means a GCS call failed; nothing is acknowledged and the window may retry.
	ErrStorage = errors.New("pushdcustody: storage call failed")
	// ErrCollision means an object at the content-addressed path holds other bytes.
	ErrCollision = errors.New("pushdcustody: capture identity collision")
	// ErrDeleted means the conversation was tombstoned while the object uploaded; the exact
	// generation this writer created was erased.
	ErrDeleted = errors.New("pushdcustody: audio custody deleted during archive upload")
)

// callTimeout is the timeout=10 every Python storage call in this path carries.
const callTimeout = 10 * time.Second

// recheckTimeout bounds the tombstone check repeated after the caller's deadline.
const recheckTimeout = 5 * time.Second

// Fence is the owner's write fence, checked around every object.
type Fence interface {
	// WithWriteFence includes the same checks in each route transaction.
	WithWriteFence(ctx context.Context, uid, conversationID string, write func(*docstore.Tx) error) error
	// CheckWrite refuses a write for an owner being deleted, an account held by a running
	// destructive operation, or a tombstoned conversation. An unreadable authority refuses.
	CheckWrite(ctx context.Context, uid, conversationID string) error
	// CheckCommitted reports a tombstone that appeared during the write, or an error when
	// the owner may no longer receive a receipt.
	CheckCommitted(ctx context.Context, uid, conversationID string) (bool, error)
}

// Writer commits custody windows to private or reserved regional storage.
type Writer struct {
	PCM             *PCMStorage
	Objects         *gcs.ObjectsService
	Bucket          string
	RegionalBucket  string
	RegionalPercent float64
	Codec           crypt.Codec
	Fence           Fence
}

// CommitError describes the actual reserved destination, without exposing its name.
// A retry can fail verification after a previous attempt published a receipt.
type CommitError struct {
	Err                       error
	Regional, Stored, Overlap bool
}

func (e *CommitError) Error() string { return e.Err.Error() }
func (e *CommitError) Unwrap() error { return e.Err }

// Commit writes the window's media, then its manifest, and returns the receipt listen
// receives in opcode 203. encrypted is the owner's data protection level being 'enhanced'.
// A window that is not the one pushd.Seal checked, or an invalid owner id, is refused
// before the fence or any storage call.
func (w Writer) Commit(ctx context.Context, uid string, encrypted bool, sealed pushd.SealedWindow) (pushd.Receipt, error) {
	if err := sealed.Verify(); err != nil {
		return pushd.Receipt{}, err
	}
	if uid == "" || uid == "." || uid == ".." || strings.Contains(uid, "/") {
		return pushd.Receipt{}, pushd.ErrCustodyWindow
	}
	win := sealed.Window()
	raw := w.PCM.flac(ctx, win.PCM, win.SampleRate)
	return w.commitMedia(ctx, uid, encrypted, win, raw)
}

func (w Writer) commitMedia(ctx context.Context, uid string, encrypted bool, win pushd.Window, raw []byte) (result pushd.Receipt, commitErr error) {
	capture := win.EncodedCapture(raw != nil)
	if raw == nil {
		raw = win.PCM
	}
	name := win.ObjectName()
	hash := sha256.Sum256(raw)
	digest := hex.EncodeToString(hash[:])
	var r route
	var manifestIdentity string
	if w.RegionalBucket != "" && win.ConversationID != "" {
		path := pushd.ArchivePath(pushd.CustodyMediaPrefix, uid, name, digest, encrypted)
		var err error
		r, err = w.reserve(ctx, uid, win.ConversationID, path)
		if err != nil {
			return pushd.Receipt{}, err
		}
	}
	regional := r.bucket != "" && r.bucket == w.RegionalBucket
	var overlap bool
	defer func() {
		if commitErr != nil {
			commitErr = &CommitError{Err: commitErr, Regional: regional, Stored: r.manifestGeneration != "", Overlap: overlap}
		}
	}()
	if regional || win.Framed {
		var valid bool
		valid, overlap = validTimeline(win)
		if !valid {
			return pushd.Receipt{}, pushd.ErrCustodyWindow
		}
		manifestIdentity = digest
	}
	if regional {
		w.Bucket = r.bucket // Commit has its own copy of the writer.
	}
	if win.Framed {
		path := pushd.ArchivePath(pushd.CustodyManifestPrefix, uid, name, digest, encrypted)
		capture = append(capture, pushd.JSONMember{Key: "custody_manifest_path", Value: pushd.JStr(path)})
	}
	media, err := w.archive(ctx, object{
		uid: uid, prefix: pushd.CustodyMediaPrefix, name: name, raw: raw, supplied: capture, pinned: r.mediaGeneration,
		conversationID: win.ConversationID, encrypted: encrypted,
	})
	if err != nil {
		return pushd.Receipt{}, err
	}
	manifest, err := pushd.Manifest(pushd.MediaRef{
		Bucket: w.Bucket, Path: media.path, Generation: media.generation, SHA256: media.digest,
	}, capture, win.Frames)
	if err != nil {
		return pushd.Receipt{}, err
	}
	stored, err := w.archive(ctx, object{
		uid: uid, prefix: pushd.CustodyManifestPrefix, name: name, raw: manifest,
		identity: manifestIdentity, pinned: r.manifestGeneration,
		supplied: pushd.ManifestSupplied(win.ConversationID), conversationID: win.ConversationID, encrypted: encrypted,
	})
	if err != nil {
		return pushd.Receipt{}, err
	}
	receipt := pushd.Receipt{
		Bucket: w.Bucket, Path: media.path, Generation: media.generation, SHA256: media.digest,
		ManifestPath: stored.path, ManifestGeneration: stored.generation, ManifestSHA256: stored.digest,
		PCMSHA256: win.PCMSHA256(), ConversationID: win.ConversationID, Start: win.Start,
		Samples: win.Samples(), SampleRate: win.SampleRate,
	}
	if regional {
		if err := w.publish(ctx, uid, r, receipt); err != nil {
			return pushd.Receipt{}, err
		}
	}
	return receipt, nil
}

// object is one archive_capture_bytes call.
type object struct {
	uid, prefix, name string
	identity, pinned  string
	raw               []byte
	supplied          []pushd.JSONMember
	conversationID    string
	encrypted         bool
}

type committed struct{ path, generation, digest string }

// archive is archive_capture_bytes: provenance metadata over the plaintext, encryption for
// an enhanced owner, the fence before the write, a create-only upload, and the tombstone
// re-check after it.
func (w Writer) archive(ctx context.Context, o object) (committed, error) {
	sum := sha256.Sum256(o.raw)
	digest := hex.EncodeToString(sum[:])
	bounded := o.identity != "" && o.prefix == pushd.CustodyManifestPrefix
	if o.identity == "" {
		o.identity = digest
	}
	path := pushd.ArchivePath(o.prefix, o.uid, o.name, o.identity, o.encrypted)
	if o.pinned != "" {
		return w.verifyPinned(ctx, path, digest, o.pinned, o.prefix == pushd.CustodyManifestPrefix)
	}
	metadata, err := pushd.Provenance(o.raw, o.supplied, o.encrypted)
	if err != nil {
		return committed{}, err
	}
	payload := o.raw
	if o.encrypted {
		if payload, err = w.Codec.SealAudioChunk(o.uid, o.raw); err != nil {
			return committed{}, err
		}
	}
	if bounded && len(payload) > maxManifestBytes {
		return committed{}, ErrCollision
	}
	if fenceErr := w.Fence.CheckWrite(ctx, o.uid, o.conversationID); fenceErr != nil {
		return committed{}, fenceErr
	}
	generation, fresh, err := w.create(ctx, path, payload, metadata, digest, bounded)
	if err != nil {
		return committed{}, err
	}
	// A purge may list this prefix while the upload is in flight: re-check after the
	// commit and never issue custody for data deleted during the write.
	deleted, err := w.Fence.CheckCommitted(ctx, o.uid, o.conversationID)
	if err != nil && fresh && ctx.Err() != nil {
		// The caller's time ran out with this object just written. Ask once more, so that a
		// deletion already made still erases it. Any other answer leaves the outcome unknown.
		if gone, againErr := w.recheck(ctx, o); gone || errors.Is(againErr, docstore.ErrOwnerDeleting) {
			deleted, err = gone, againErr
		}
	}
	if fresh && errors.Is(err, docstore.ErrOwnerDeleting) {
		// The account purge may already have swept this prefix. Remove only what this call
		// wrote: a reused generation has a receipt, and a cancelled deletion keeps it.
		return committed{}, errors.Join(err, w.erase(context.WithoutCancel(ctx), path, generation))
	}
	if err != nil {
		return committed{}, err
	}
	if deleted {
		// The caller's deadline must not leave a deleted conversation's audio behind.
		return committed{}, errors.Join(ErrDeleted, w.erase(context.WithoutCancel(ctx), path, generation))
	}
	return committed{path: path, generation: strconv.FormatInt(generation, 10), digest: digest}, nil
}

func (w Writer) recheck(ctx context.Context, o object) (bool, error) {
	call, cancel := context.WithTimeout(context.WithoutCancel(ctx), recheckTimeout)
	defer cancel()
	return w.Fence.CheckCommitted(call, o.uid, o.conversationID)
}

const maxManifestBytes = 4 << 20

// Published retries must not recreate a missing generation.
func (w Writer) verifyPinned(ctx context.Context, path, digest, pinned string, manifest bool) (committed, error) {
	generation, err := strconv.ParseInt(pinned, 10, 64)
	if err != nil || generation <= 0 {
		return committed{}, ErrCollision
	}
	call, cancel := context.WithTimeout(ctx, callTimeout)
	defer cancel()
	obj, err := w.Objects.Get(w.Bucket, path).Generation(generation).IfGenerationMatch(generation).Context(call).Do()
	if err != nil {
		return committed{}, storageError(err)
	}
	if obj.Generation != generation || obj.Metadata["sha256"] != digest || (manifest && (obj.Size == 0 || obj.Size > maxManifestBytes)) {
		return committed{}, ErrCollision
	}
	return committed{path: path, generation: pinned, digest: digest}, nil
}

// create uploads with ifGenerationMatch=0. An object already at the path is reused only
// when its recorded digest matches: a retry never rotates ciphertext or adds a generation.
// fresh reports that this call wrote the object.
func (w Writer) create(ctx context.Context, path string, payload []byte, metadata map[string]string, digest string, manifest bool) (generation int64, fresh bool, err error) {
	call, cancel := context.WithTimeout(ctx, callTimeout)
	defer cancel()
	const contentType = "application/octet-stream"
	created, err := w.Objects.Insert(w.Bucket, &gcs.Object{Name: path, Metadata: metadata, ContentType: contentType}).
		IfGenerationMatch(0).Media(bytes.NewReader(payload), googleapi.ContentType(contentType)).Context(call).Do()
	fresh = err == nil
	if status(err) == http.StatusPreconditionFailed {
		existing, getErr := w.Objects.Get(w.Bucket, path).Context(call).Do()
		if getErr != nil {
			return 0, false, storageError(getErr)
		}
		created, err = existing, nil
	}
	if err != nil {
		return 0, false, storageError(err)
	}
	if created.Metadata["sha256"] != digest || (manifest && (created.Size == 0 || created.Size > maxManifestBytes)) {
		return 0, false, ErrCollision
	}
	if created.Generation <= 0 {
		return 0, false, fmt.Errorf("%w: no immutable generation", ErrStorage)
	}
	return created.Generation, fresh, nil
}

// erase deletes exactly the generation this writer saw; a concurrent purge that already
// removed it is success.
func (w Writer) erase(ctx context.Context, path string, generation int64) error {
	call, cancel := context.WithTimeout(ctx, callTimeout)
	defer cancel()
	err := w.Objects.Delete(w.Bucket, path).IfGenerationMatch(generation).Context(call).Do()
	if err == nil || status(err) == http.StatusNotFound {
		return nil
	}
	return storageError(err)
}

func status(err error) int {
	if api, ok := errors.AsType[*googleapi.Error](err); ok {
		return api.Code
	}
	return 0
}

// storageError keeps the HTTP status and drops the message, which can echo object names
// that contain the owner's id.
func storageError(err error) error {
	if code := status(err); code != 0 {
		return fmt.Errorf("%w: status %d", ErrStorage, code)
	}
	if errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
		return errors.Join(ErrStorage, err)
	}
	return ErrStorage
}
