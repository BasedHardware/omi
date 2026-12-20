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

// EraseJournal retains failed conditional deletes across sockets and restarts.
type EraseJournal interface {
	BeginErase(ctx context.Context, uid string, target pushd.CustodyErase) error
	CheckReusable(ctx context.Context, uid string, target pushd.CustodyErase) error
	StageErase(ctx context.Context, uid string, target pushd.CustodyErase, replay bool) error
	ResolveErase(ctx context.Context, uid string, target pushd.CustodyErase) error
}

// Fence is the owner's write fence, checked around every object.
type Fence interface {
	EraseJournal
	// WithWriteFence includes the same checks in each route transaction.
	WithWriteFence(ctx context.Context, uid, conversationID string, write func(*docstore.Tx) error) error
	// CheckMedia checks retention and the full pre-write fence together.
	CheckMedia(ctx context.Context, uid, conversationID string) error
	// CheckWrite refuses a write for an owner being deleted, an account held by a running
	// destructive operation, or a tombstoned conversation. An unreadable authority refuses.
	CheckWrite(ctx context.Context, uid, conversationID string) error
	// CheckCommitted runs CheckWrite after an upload, distinguishing erasure
	// from unavailable authority. A later manifest needs a fresh check.
	CheckCommitted(ctx context.Context, uid, conversationID string) (bool, error)
}

// Writer commits custody windows to private or reserved regional storage.
type Writer struct {
	Objects         *gcs.ObjectsService
	Bucket          string
	RegionalBucket  string
	RegionalPercent float64
	Codec           crypt.Codec
	Fence           Fence
}

// Commit writes the window's media, then its manifest, and returns the receipt listen
// receives in opcode 203. encrypted is the owner's data protection level being 'enhanced'.
// A window that is not the one pushd.Seal checked, or an invalid owner id, is refused
// before the fence or any storage call.
func (w Writer) Commit(ctx context.Context, uid string, encrypted bool, sealed pushd.SealedWindow) (pushd.Receipt, error) {
	return w.commit(ctx, uid, encrypted, sealed, pushd.Manifest)
}

type encodeManifest func(pushd.MediaRef, []pushd.JSONMember, []pushd.CustodyFrame) ([]byte, error)

func (w Writer) commit(ctx context.Context, uid string, encrypted bool, sealed pushd.SealedWindow, encode encodeManifest) (pushd.Receipt, error) {
	if err := sealed.Verify(); err != nil {
		return pushd.Receipt{}, err
	}
	if uid == "" || uid == "." || uid == ".." || strings.Contains(uid, "/") {
		return pushd.Receipt{}, pushd.ErrCustodyWindow
	}
	win := sealed.Window()
	name := win.ObjectName()
	digest := win.PCMSHA256()
	var r route
	var manifestIdentity string
	if w.RegionalBucket != "" && win.ConversationID != "" {
		path := pushd.ArchivePath(pushd.CustodyMediaPrefix, uid, name, digest, encrypted)
		var err error
		r, err = w.reserve(ctx, uid, win.ConversationID, path)
		if err != nil {
			return pushd.Receipt{}, err
		}
		if r.bucket == w.RegionalBucket {
			if !validTimeline(win) {
				return pushd.Receipt{}, pushd.ErrCustodyWindow
			}
			w.Bucket = r.bucket // Commit has its own copy of the writer.
			manifestIdentity = digest
		}
	}
	media, err := w.commitMedia(ctx, win.ConversationID, object{
		uid: uid, prefix: pushd.CustodyMediaPrefix, name: name, raw: win.PCM,
		supplied: win.Capture(), pinned: r.mediaGeneration, encrypted: encrypted,
	})
	if err != nil {
		return pushd.Receipt{}, err
	}
	stored, err := w.commitManifest(ctx, media, win, encode, object{
		uid: uid, prefix: pushd.CustodyManifestPrefix, name: name, identity: manifestIdentity,
		pinned: r.manifestGeneration, supplied: pushd.ManifestSupplied(win.ConversationID), encrypted: encrypted,
	})
	if err != nil {
		return pushd.Receipt{}, err
	}
	receipt := pushd.Receipt{
		Bucket: w.Bucket, Path: media.path, Generation: media.version(), SHA256: media.digest,
		ManifestPath: stored.path, ManifestGeneration: stored.version(), ManifestSHA256: stored.digest,
		PCMSHA256: digest, ConversationID: win.ConversationID, Start: win.Start,
		Samples: win.Samples(), SampleRate: win.SampleRate,
	}
	if manifestIdentity != "" {
		if err := w.publish(ctx, uid, r, receipt); err != nil {
			return pushd.Receipt{}, err
		}
	}
	return receipt, nil
}

func (w Writer) commitMedia(ctx context.Context, cid string, o object) (committed, error) {
	write, err := w.prepare(o)
	if err != nil {
		return committed{}, err
	}
	if o.pinned == "" {
		check := w.Fence.CheckWrite
		if cid != "" && w.RegionalBucket == "" {
			check = w.Fence.CheckMedia
		}
		if err = check(ctx, o.uid, cid); err != nil {
			return committed{}, err
		}
	}
	media, err := write(ctx)
	if err != nil || o.pinned != "" {
		return media, err
	}
	// A purge may have listed the prefix before storage acknowledged this
	// generation. Resolve that race before doing any manifest preparation.
	return media, w.checkCommitted(ctx, o.uid, cid, media.path, media)
}

func (w Writer) commitManifest(ctx context.Context, media committed, win pushd.Window, encode encodeManifest, o object) (committed, error) {
	manifest, err := encode(pushd.MediaRef{
		Bucket: w.Bucket, Path: media.path, Generation: media.version(), SHA256: media.digest,
	}, win.Capture(), win.Frames)
	var writeManifest upload
	if err == nil {
		o.raw = manifest
		writeManifest, err = w.prepare(o)
	}
	// Authority can change during encoding. Recheck immediately before the
	// manifest, including cleanup on an encoding failure. Pinned replays
	// only verify existing generations and never own their cleanup.
	if o.pinned == "" {
		if fenceErr := w.checkCommitted(ctx, o.uid, win.ConversationID, media.path, media); fenceErr != nil {
			return committed{}, errors.Join(fenceErr, err)
		}
	}
	if err != nil {
		return committed{}, err
	}
	stored, err := writeManifest(ctx)
	if err != nil || o.pinned != "" {
		return stored, err
	}
	return stored, w.checkCommitted(ctx, o.uid, win.ConversationID, media.path, stored)
}

// object is one archive_capture_bytes call.
type object struct {
	uid, prefix, name string
	identity, pinned  string
	raw               []byte
	supplied          []pushd.JSONMember
	encrypted         bool
}

type committed struct {
	path, digest string
	generation   int64
}

func (c committed) version() string { return strconv.FormatInt(c.generation, 10) }

type upload func(context.Context) (committed, error)

// prepare performs all local work before the write fence.
func (w Writer) prepare(o object) (upload, error) {
	sum := sha256.Sum256(o.raw)
	digest := hex.EncodeToString(sum[:])
	if o.identity == "" {
		o.identity = digest
	}
	path := pushd.ArchivePath(o.prefix, o.uid, o.name, o.identity, o.encrypted)
	manifest := o.prefix == pushd.CustodyManifestPrefix
	if o.pinned != "" {
		return func(ctx context.Context) (committed, error) {
			return w.verifyPinned(ctx, path, digest, o.pinned, manifest)
		}, nil
	}
	metadata, err := pushd.Provenance(o.raw, o.supplied, o.encrypted)
	if err != nil {
		return nil, err
	}
	payload := o.raw
	if o.encrypted {
		if payload, err = w.Codec.SealAudioChunk(o.uid, o.raw); err != nil {
			return nil, err
		}
	}
	if w.Bucket == w.RegionalBucket && manifest && len(payload) > maxManifestBytes {
		return nil, ErrCollision
	}
	return func(ctx context.Context) (committed, error) {
		generation, err := w.create(ctx, o.uid, path, payload, metadata, digest, manifest)
		if err != nil {
			return committed{}, err
		}
		return committed{path: path, generation: generation, digest: digest}, nil
	}, nil
}

func (w Writer) checkCommitted(ctx context.Context, uid, cid, mediaPath string, stored committed) error {
	// Cancellation must not strand a known generation after a purge. Only
	// the check and exact-generation erase may outlive the writer context.
	cleanup, cancel := context.WithTimeout(context.WithoutCancel(ctx), callTimeout)
	defer cancel()
	deleted, err := w.Fence.CheckCommitted(cleanup, uid, cid)
	if err != nil {
		return err
	}
	if deleted {
		target := pushd.CustodyErase{ConversationID: cid, Bucket: w.Bucket, MediaPath: mediaPath, Path: stored.path, Generation: stored.generation}
		if err := w.erasePending(cleanup, uid, target, false); err != nil {
			return err
		}
		return ErrDeleted
	}
	return ctx.Err()
}

// RetryErase accepts a persisted obligation, never an object listing.
// Authorization and the exact row are revalidated even after a restart.
func (w Writer) RetryErase(ctx context.Context, uid string, target pushd.CustodyErase) error {
	if target.Bucket == "" || target.Bucket != w.Bucket && target.Bucket != w.RegionalBucket ||
		target.Generation <= 0 || !strings.HasPrefix(target.MediaPath, pushd.CustodyMediaPrefix+"/"+uid+"/") ||
		target.Path != target.MediaPath && !strings.HasPrefix(target.Path, pushd.CustodyManifestPrefix+"/"+uid+"/") {
		return ErrCollision
	}
	w.Bucket = target.Bucket
	return w.erasePending(ctx, uid, target, true)
}

func (w Writer) erasePending(ctx context.Context, uid string, target pushd.CustodyErase, replay bool) error {
	if err := w.Fence.StageErase(ctx, uid, target, replay); err != nil {
		return errors.Join(ErrStorage, err)
	}
	if err := w.Fence.BeginErase(ctx, uid, target); err != nil {
		return errors.Join(ErrStorage, err)
	}
	if err := w.erase(ctx, target.Path, target.Generation); err != nil {
		return err
	}
	if err := w.Fence.ResolveErase(ctx, uid, target); err != nil {
		return errors.Join(ErrStorage, err)
	}
	return nil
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
	return committed{path: path, generation: generation, digest: digest}, nil
}

// create uploads with ifGenerationMatch=0. An object already at the path is reused only
// when its recorded digest matches: a retry never rotates ciphertext or adds a generation.
func (w Writer) create(ctx context.Context, uid, path string, payload []byte, metadata map[string]string, digest string, manifest bool) (int64, error) {
	call, cancel := context.WithTimeout(ctx, callTimeout)
	defer cancel()
	const contentType = "application/octet-stream"
	created, err := w.Objects.Insert(w.Bucket, &gcs.Object{Name: path, Metadata: metadata, ContentType: contentType}).
		IfGenerationMatch(0).Media(bytes.NewReader(payload), googleapi.ContentType(contentType)).Context(call).Do()
	if status(err) == http.StatusPreconditionFailed {
		existing, getErr := w.Objects.Get(w.Bucket, path).Context(call).Do()
		if getErr != nil {
			return 0, storageError(getErr)
		}
		target := pushd.CustodyErase{Bucket: w.Bucket, Path: path, Generation: existing.Generation}
		if pendingErr := w.Fence.CheckReusable(ctx, uid, target); pendingErr != nil {
			return 0, errors.Join(ErrStorage, pendingErr)
		}
		created, err = existing, nil
	}
	if err != nil {
		return 0, storageError(err)
	}
	if created.Metadata["sha256"] != digest || (manifest && w.Bucket == w.RegionalBucket && (created.Size == 0 || created.Size > maxManifestBytes)) {
		return 0, ErrCollision
	}
	if created.Generation <= 0 {
		return 0, fmt.Errorf("%w: no immutable generation", ErrStorage)
	}
	return created.Generation, nil
}

// erase deletes exactly the generation this writer saw; a concurrent purge that already
// removed it is success.
func (w Writer) erase(ctx context.Context, path string, generation int64) error {
	call, cancel := context.WithTimeout(ctx, callTimeout)
	defer cancel()
	err := w.Objects.Delete(w.Bucket, path).Generation(generation).IfGenerationMatch(generation).Context(call).Do()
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
