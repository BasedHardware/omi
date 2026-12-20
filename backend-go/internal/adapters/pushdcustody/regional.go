package pushdcustody

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"maps"
	"math"
	"net/http"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// route mirrors database.raw_live_route_writes. Only a published regional
// reservation has pinned generations. Private reservations stay unpublished.
type route struct {
	ref                                 docstore.Ref
	bucket                              string
	mediaGeneration, manifestGeneration string
}

func (w Writer) reserve(ctx context.Context, uid, cid, path string) (route, error) {
	sum := sha256.Sum256([]byte(strings.TrimSuffix(path, ".enc")))
	ref, err := docstore.Doc("users", uid, "raw_live_routes", hex.EncodeToString(sum[:]))
	if err != nil {
		return route{}, err
	}
	var r route
	err = w.Fence.WithWriteFence(ctx, uid, cid, func(tx *docstore.Tx) error {
		r = route{ref: ref}
		var row map[string]any
		exists, getErr := tx.Get(ref, &row)
		if getErr != nil {
			return getErr
		}
		if exists {
			return r.load(row, path, cid, w.Bucket, w.RegionalBucket)
		}
		bucket, chooseErr := w.chooseBucket(ctx, uid, path)
		if chooseErr != nil {
			return chooseErr
		}
		r.bucket = bucket
		return tx.Create(ref, map[string]any{"conversation_id": cid, "bucket": bucket, "path": path})
	})
	return r, err
}

func (r *route) load(row map[string]any, path, cid, private, regional string) error {
	var ok bool
	r.bucket, ok = row["bucket"].(string)
	if !ok || row["path"] != path || row["conversation_id"] != cid || (r.bucket != private && r.bucket != regional) {
		return ErrCollision
	}
	if row["receipt"] != nil {
		prior, valid := row["receipt"].(map[string]any)
		media, mediaOK := prior["generation"].(string)
		manifest, manifestOK := prior["manifest_generation"].(string)
		if !valid || !mediaOK || !manifestOK || media == "" || manifest == "" {
			return ErrCollision
		}
		r.mediaGeneration, r.manifestGeneration = media, manifest
		if r.bucket != regional || row["published_for"] != cid {
			return ErrCollision
		}
	}
	return nil
}

// Python cohort_bucket(..., bits=64). A pack written before reservations
// stays private, even if the writer lost its ACK and the cohort has changed.
func (w Writer) chooseBucket(ctx context.Context, uid, path string) (string, error) {
	sum := sha256.Sum256([]byte("canonical-regional-raw-live:" + uid))
	if float64(binary.BigEndian.Uint64(sum[:8]))/(1<<64)*100 >= w.RegionalPercent {
		return w.Bucket, nil
	}
	call, cancel := context.WithTimeout(ctx, callTimeout)
	defer cancel()
	_, err := w.Objects.Get(w.Bucket, path).Fields("name").Context(call).Do()
	if status(err) == http.StatusNotFound {
		return w.RegionalBucket, nil
	}
	if err != nil {
		return "", storageError(err)
	}
	return w.Bucket, nil
}

func (w Writer) publish(ctx context.Context, uid string, r route, receipt pushd.Receipt) error {
	cid := receipt.ConversationID
	fields := map[string]any{
		"bucket": receipt.Bucket, "path": receipt.Path, "generation": receipt.Generation, "sha256": receipt.SHA256,
		"manifest_path": receipt.ManifestPath, "manifest_generation": receipt.ManifestGeneration,
		"manifest_sha256": receipt.ManifestSHA256, "pcm_sha256": receipt.PCMSHA256, "conversation_id": cid,
		"start": receipt.Start, "samples": receipt.Samples, "sample_rate": int64(receipt.SampleRate),
	}
	return w.Fence.WithWriteFence(ctx, uid, cid, func(tx *docstore.Tx) error {
		var row map[string]any
		exists, err := tx.Get(r.ref, &row)
		if err != nil {
			return err
		}
		if !exists || row["bucket"] != receipt.Bucket || row["path"] != receipt.Path || row["conversation_id"] != cid {
			return ErrCollision
		}
		if row["receipt"] != nil {
			prior, ok := row["receipt"].(map[string]any)
			if !ok || row["published_for"] != cid || !maps.Equal(prior, fields) {
				return ErrCollision
			}
			return nil
		}
		if r.mediaGeneration != "" {
			return ErrCollision
		}
		if err := clearToPublish(tx, uid, receipt); err != nil {
			return err
		}
		return tx.Update(r.ref, map[string]any{"published_for": cid, "receipt": fields})
	})
}

// Seal checked the frame structure. Regional discovery also requires
// audio_frame_table.validate_frames' overlap and gap checks.
func validTimeline(win pushd.Window) bool {
	for i, frame := range win.Frames[1:] {
		prev := win.Frames[i]
		delta := frame.Start - (prev.Start + float64(prev.Samples)/float64(win.SampleRate))
		if delta < -pushd.AudioTimelineTolerance || frame.GapBefore != (math.Abs(delta) > 0.002) {
			return false
		}
	}
	return true
}

// Read both exact generations in the same transaction as publication.
// StageErase reads this route before creating the pending record.
func clearToPublish(tx *docstore.Tx, uid string, r pushd.Receipt) error {
	for _, key := range []string{pushd.CustodyEraseKey(r.Bucket, r.Path, r.Generation), pushd.CustodyEraseKey(r.Bucket, r.ManifestPath, r.ManifestGeneration)} {
		ref, err := docstore.Doc("custody_erase_owners", uid, "pending_custody_erases", key)
		if err != nil {
			return err
		}
		var row pushd.CustodyErase
		exists, err := tx.Get(ref, &row)
		if err != nil {
			return err
		}
		if exists {
			return ErrCollision
		}
	}
	return nil
}
