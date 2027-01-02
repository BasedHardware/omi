package listenbatch

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"math"
	"net/http"
	"strconv"
	"strings"
	"time"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

const maxManifest = 4 << 20

// The work after an upload outlives its caller. At worst it adds 7.2 seconds to the
// 12 that flush allows for storage, which fits the 24-second seal budget.
const (
	checkBudget   = 2 * time.Second
	eraseBudget   = time.Second
	eraseAttempts = 3
	retryPause    = 100 * time.Millisecond
)

type route struct {
	ref                     docstore.Ref
	bucket, media, manifest string
	prior                   row
}

func (a *archive) fenced(ctx context.Context, fn func(*docstore.Tx, *snapshot, time.Time) error) error {
	return a.p.transaction(ctx, false, func(tx *docstore.Tx, s *snapshot, now time.Time) error {
		first := a.p.fresh() != nil && s.noBounds() && s.capture["server_batch_audio_received"] == true
		if (!s.hasAudio() && !first) || !a.p.owns(s, now) || !get[time.Time](s.producer, "boundary_at").After(now) {
			return listen.ErrBatchFenced
		}
		return fn(tx, s, now)
	})
}

// Raw live has its own 64-bit cohort, independent of the offline WAL router.
// Reserving even private destinations makes retries sticky after rollback.
func (a *archive) reserve(ctx context.Context, w pack) (route, error) {
	b := a.p.binding
	name := fmt.Sprintf("%s/%d/0/%s/%d", b.Conversation, int64(w.start/3600), a.root, w.frames[0].Sequence)
	sha := digest(w.raw)
	media := pushd.ArchivePath("raw-live", b.Owner, name, sha, b.proof.encrypted)
	manifest := pushd.ArchivePath("audio-outbox", b.Owner, name, sha, b.proof.encrypted)
	ref, err := docstore.Doc("users", b.Owner, "raw_live_routes", digest([]byte(strings.TrimSuffix(media, ".enc"))))
	if err != nil {
		return route{}, err
	}
	var r route
	err = a.fenced(ctx, func(tx *docstore.Tx, _ *snapshot, _ time.Time) error {
		r = route{ref: ref, media: media, manifest: manifest, bucket: a.svc.Bucket}
		var existing row
		ok, getErr := tx.Get(ref, &existing)
		if getErr != nil {
			return getErr
		}
		if ok {
			return r.restore(existing, b, a.svc)
		}
		if cohort(b.Owner, "canonical-regional-raw-live", a.svc.RegionalPercent) {
			_, checkErr := a.svc.Objects.Get(r.bucket, media).Fields("name").Context(ctx).Do()
			if status(checkErr) == http.StatusNotFound {
				r.bucket = a.svc.Regional
			} else if checkErr != nil {
				return errCustody
			}
		}
		created := row{"bucket": r.bucket, "path": media, "conversation_id": b.Conversation}
		if r.bucket != a.svc.Bucket {
			created["pending_for"] = b.Conversation // A manual merge must wait for regional publication.
		}
		return tx.Create(ref, created)
	})
	return r, err
}

func (r *route) restore(existing row, b Binding, svc *Service) error {
	r.bucket = get[string](existing, "bucket")
	if existing["path"] != r.media || existing["conversation_id"] != b.Conversation || r.bucket == "" ||
		(r.bucket != svc.Bucket && r.bucket != svc.Regional) {
		return errCustody
	}
	if existing["receipt"] != nil || existing["published_for"] != nil {
		r.prior = get[row](existing, "receipt")
		if r.bucket != svc.Regional || existing["published_for"] != b.Conversation || r.prior["path"] != r.media ||
			r.prior["manifest_path"] != r.manifest || get[string](r.prior, "generation") == "" || get[string](r.prior, "manifest_generation") == "" {
			return errCustody
		}
	}
	return nil
}

func (a *archive) commit(ctx context.Context, session listen.Session, w pack) (row, error) {
	r, err := a.reserve(ctx, w)
	if err != nil {
		return nil, err
	}
	capture := a.metadata(w, r.manifest)
	generation, err := a.store(ctx, session, r.bucket, r.media, get[string](r.prior, "generation"), w.raw, capture, false)
	if err != nil {
		return nil, err
	}
	media := row{"bucket": r.bucket, "path": r.media, "generation": generation, "sha256": capture["capture_sha256"]}
	payload, err := json.Marshal(row{"schema": "audio_custody_v1", "media": media, "capture": capture, "frames": w.frames, "capture_end_checkpoint": w.frames[len(w.frames)-1]})
	if err != nil || len(payload) > maxManifest {
		return nil, errCustody
	}
	if r.bucket == a.svc.Bucket && len(w.pcm) == 0 {
		r.manifest = strings.Replace(r.manifest, digest(w.raw)+".bin", digest(payload)+".bin", 1)
	}
	metadata := row{"format": "audio-custody-manifest-v1", "custody_schema": "audio_custody_v1", "conversation_id": a.p.binding.Conversation}
	pinned, err := a.store(ctx, session, r.bucket, r.manifest, get[string](r.prior, "manifest_generation"), payload, metadata, true)
	if err != nil {
		return nil, err
	}
	receipt := maps.Clone(media)
	maps.Copy(receipt, row{"manifest_path": r.manifest, "manifest_generation": pinned, "manifest_sha256": digest(payload),
		"pcm_sha256": capture["pcm_sha256"], "conversation_id": a.p.binding.Conversation, "start": w.start, "samples": int64(len(w.pcm) / 2), "sample_rate": int64(rate)})
	if err = a.publish(ctx, r, w, receipt); err != nil {
		return nil, err
	}
	return receipt, nil
}

// Only a successful, immutable generation read counts as custody. A published
// retry cannot recreate missing objects or switch to the latest generation.
func (a *archive) store(ctx context.Context, session listen.Session, bucket, path, pinned string, raw []byte, metadata row, manifest bool) (string, error) {
	b := a.p.binding
	if err := a.p.Check(ctx, session, false); err != nil {
		return "", err
	}
	sha := digest(raw)
	if pinned == "" {
		created, err := a.create(ctx, bucket, path, raw, metadata, manifest)
		if err != nil {
			return "", err
		}
		pinned = strconv.FormatInt(created, 10)
	}
	number, err := strconv.ParseInt(pinned, 10, 64)
	if err != nil || number <= 0 {
		return "", errCustody
	}
	obj, err := a.svc.Objects.Get(bucket, path).Generation(number).IfGenerationMatch(number).Context(ctx).Do()
	if err != nil || obj.Generation != number || obj.Metadata["sha256"] != sha || obj.Metadata["encrypted"] != strconv.FormatBool(b.proof.encrypted) ||
		obj.Size == 0 || manifest && obj.Size > maxManifest {
		return "", errCustody
	}
	return pinned, nil
}

func status(err error) int {
	if api, ok := errors.AsType[*googleapi.Error](err); ok {
		return api.Code
	}
	return 0
}

// Commit playback repair debt, audio bounds and regional discovery under
// the same producer and deletion fences. No watched lifecycle fields change.
func (a *archive) publish(ctx context.Context, r route, w pack, receipt row) error {
	b := a.p.binding
	key, err := json.Marshal([]string{b.Owner, b.Conversation})
	if err != nil {
		return err
	}
	debt, err := docstore.Doc("record_projection_rebuild_jobs", digest(key))
	if err != nil {
		return err
	}
	return a.fenced(ctx, func(tx *docstore.Tx, s *snapshot, now time.Time) error {
		var existing row
		ok, readErr := tx.Get(r.ref, &existing)
		if readErr != nil {
			return readErr
		}
		if !ok || existing["bucket"] != r.bucket || existing["conversation_id"] != b.Conversation || existing["path"] != r.media {
			return errCustody
		}
		if r.bucket == a.svc.Regional {
			if err := publishRoute(tx, r, existing, receipt, b.Conversation); err != nil {
				return err
			}
		}
		if err := tx.Set(debt, row{"kind": "record_projection_rebuild_due", "owner_id": b.Owner, "conversation_id": b.Conversation, "requested_at": now}); err != nil {
			return err
		}
		if len(w.pcm) == 0 {
			return nil
		}
		return tx.Update(s.conversation, a.bounds(s, w))
	})
}

func (a *archive) bounds(s *snapshot, w pack) row {
	first, last := w.start, w.end
	if s.hasAudio() {
		first = math.Min(first, get[float64](s.capture, "server_batch_audio_start"))
		last = math.Max(last, get[float64](s.capture, "server_batch_audio_end"))
	}
	start, end := frameTime(first), frameTime(last)
	patch := row{"server_batch_audio_start": first, "server_batch_audio_end": last,
		"started_at": start, "finished_at": end, "has_content": true, "server_batch_audio_received": true}
	// Replace the creation point only with committed frame evidence.
	// A later Go producer may extend that exact frame span. Never move
	// a separately stamped transcript or device clock on reconnect.
	if (a.p.fresh() != nil && s.noBounds()) || s.frameSpan() {
		patch["recorded_start"], patch["recorded_end"], patch["clock"] = start, end, "frame"
	}
	return patch
}

func frameTime(seconds float64) time.Time {
	return time.UnixMicro(int64(math.Round(seconds * 1e6))).UTC()
}

func (s *snapshot) frameSpan() bool {
	c := s.capture
	return c["clock"] == "frame" && s.hasAudio() &&
		get[time.Time](c, "recorded_start").Equal(frameTime(get[float64](c, "server_batch_audio_start"))) &&
		get[time.Time](c, "recorded_end").Equal(frameTime(get[float64](c, "server_batch_audio_end")))
}

func publishRoute(tx *docstore.Tx, r route, existing, receipt row, cid string) error {
	if existing["receipt"] != nil {
		if existing["published_for"] != cid || !maps.Equal(get[row](existing, "receipt"), receipt) {
			return errCustody
		}
		return nil
	}
	if r.prior != nil || existing["published_for"] != nil {
		return errCustody
	}
	return tx.Update(r.ref, row{"receipt": receipt, "published_for": cid, "pending_for": docstore.DeleteField})
}

func (a *archive) create(ctx context.Context, bucket, path string, raw []byte, metadata row, manifest bool) (int64, error) {
	b := a.p.binding
	payload := raw
	if b.proof.encrypted {
		var err error
		payload, err = a.svc.Codec.SealAudioChunk(b.Owner, raw)
		if err != nil {
			return 0, errCustody
		}
	}
	if manifest && len(payload) > maxManifest {
		return 0, errCustody
	}
	fields, err := provenance(raw, metadata, b.proof.encrypted)
	if err != nil {
		return 0, err
	}
	obj := &gcs.Object{Name: path, Metadata: fields, ContentType: "application/octet-stream"}
	result, err := a.svc.Objects.Insert(bucket, obj).IfGenerationMatch(0).Media(bytes.NewReader(payload), googleapi.ContentType(obj.ContentType), googleapi.ChunkSize(0)).Context(ctx).Do()
	created := err == nil
	if status(err) == http.StatusPreconditionFailed {
		result, err = a.svc.Objects.Get(bucket, path).Context(ctx).Do()
	}
	if err != nil || result.Generation <= 0 {
		return 0, errCustody
	}
	// A purge can pass the prefix while the upload is in flight. Only undo this
	// insertion on a positive tombstone, destructive gate or account deletion.
	deletion, err := a.raced(ctx, created)
	if err != nil {
		return 0, err
	}
	if deletion != nil {
		if created {
			if err := a.erase(ctx, bucket, path, result.Generation); err != nil {
				return 0, err
			}
		}
		return 0, deletion
	}
	return result.Generation, nil
}

// raced names the deletion that an upload crossed, or nil. The socket ends with a
// failed pack and no later one knows its path, so a new object gets a second read
// when the first one fails. err means that neither read could tell.
func (a *archive) raced(ctx context.Context, created bool) (deletion, err error) {
	b := a.p.binding
	read := func() (bool, error) {
		call, cancel := context.WithTimeout(context.WithoutCancel(ctx), checkBudget)
		defer cancel()
		return a.svc.CheckCommitted(call, b.Owner, b.Conversation)
	}
	deleted, err := read()
	if created && err != nil && !errors.Is(err, docstore.ErrOwnerDeleting) {
		<-a.svc.Clock.After(retryPause)
		deleted, err = read()
	}
	switch {
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return listen.ErrOwnerDeleting, nil
	case err != nil:
		return nil, err
	case deleted:
		return listen.ErrBatchFenced, nil
	}
	return nil, nil
}

// erase removes one exact generation on its own time, whatever the check spent.
// A purge that removed it first did the same.
func (a *archive) erase(ctx context.Context, bucket, path string, generation int64) error {
	remove := func() error {
		call, cancel := context.WithTimeout(context.WithoutCancel(ctx), eraseBudget)
		defer cancel()
		return a.svc.Objects.Delete(bucket, path).Generation(generation).IfGenerationMatch(generation).Context(call).Do()
	}
	for attempt := range eraseAttempts {
		if attempt > 0 {
			<-a.svc.Clock.After(retryPause)
		}
		if err := remove(); err == nil || status(err) == http.StatusNotFound {
			return nil
		}
	}
	return errCustody
}
