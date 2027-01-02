package main

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"net/http"
	"os/exec"
	"slices"
	"time"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/playbackworker"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/recordaudio"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

type recordSource struct {
	Digest   string           `json:"source_digest,omitempty"`
	Revision int64            `json:"revision"`
	Tail     recordaudio.Tail `json:"tail"`
	Meta     session.Metadata `json:"meta"`
	Prepare  bool             `json:"prepare"`
}

func (s *sessionConfig) recordReader(objects *gcs.ObjectsService, docs *docstore.Store, codec *crypt.Codec) recordaudio.Walk {
	c := playbackworker.Chunks{Objects: objects, Docs: docs, Codec: codec, Regional: s.regional}
	primary, derived := s.primary, s.derived
	if _, err := exec.LookPath("ffmpeg"); primary == "" || opusdec.Version() == "" || err != nil {
		return nil
	}
	buckets := []string{primary}
	if derived != "" && derived != primary && derived != c.Regional {
		buckets = append(buckets, derived)
	}
	if c.Regional == primary {
		c.Regional = ""
	}
	c.Buckets = func(string) []string { return buckets }
	c.RawEnabled = func(string) bool { return true }
	c.Opus = func(rate int) (playbackworker.Decoder, error) { return opusdec.NewOpus(rate) }
	return c.WalkRecord
}

func recordWAV(pcm []byte) []byte {
	b := make([]byte, len(pcm)+44)
	copy(b, "RIFF")
	copy(b[8:], "WAVEfmt ")
	copy(b[36:], "data")
	for i, v := range map[int]int{4: len(b) - 8, 16: 16, 20: 65537, 24: 16000, 28: 32000, 32: 16<<16 | 2, 40: len(pcm)} {
		binary.LittleEndian.PutUint32(b[i:], uint32(v&0xffffffff))
	}
	copy(b[44:], pcm)
	return b
}

type recordManifest struct {
	Digest string                   `json:"source_digest"`
	Keys   []session.IdempotencyKey `json:"chunk_keys"`
	Ranges []session.RecordRange    `json:"record_ranges"`
}

func (s sessionHTTP) readRecord(ctx context.Context, p sessionOwnerProof, src recordSource, stage func(session.Audio) error) (recordManifest, error) {
	var m recordManifest
	summary, err := recordaudio.Read(ctx, s.walkRecord, p.uid, src.Meta.ConversationID, src.Tail, func(at float64, pcm []byte) error {
		wav := recordWAV(pcm)
		input, _, reason, _ := s.admissionChunks(ctx, p.uid, session.NativeRecord, []sessionAudioWire{{Bytes: wav, Capture: at, Route: session.GPU, Meta: src.Meta}}, p.funding)
		if reason != "" {
			return session.ErrInvalid
		}
		key := session.Key(p.uid, at, sha256.Sum256(wav))
		if n := len(m.Ranges); n > 0 {
			m.Ranges[n-1].End = min(m.Ranges[n-1].End, at)
		}
		m.Keys = append(m.Keys, key)
		m.Ranges = append(m.Ranges, session.RecordRange{Start: at, End: at + input[0].Duration, Revision: src.Revision})
		if stage != nil {
			return stage(input[0])
		}
		return nil
	})
	if err != nil {
		return recordManifest{}, err
	}
	if summary.InventoryDigest() != src.Tail.Inventory {
		return recordManifest{}, session.ErrRecordManifestKey
	}
	m.Digest, err = summary.Digest()
	return m, err
}

func (s sessionHTTP) nativeReady(w http.ResponseWriter, _ *http.Request, _ string) {
	writeBatchCompute(w, http.StatusOK, map[string]any{
		"version":               1,
		"native_record":         s.nativeRecord,
		"declared_server_batch": s.nativeRecord,
		"retained_record":       s.nativeRecord && s.walkRecord != nil,
	})
}

// Preparation is read-only. The edge claims the resulting handle by revision
// before submission. Recompute under the privacy fence, never trust edge PCM.
func (s sessionHTTP) admitSource(w http.ResponseWriter, r *http.Request, p sessionOwnerProof, wire sessionAdmissionWire) {
	src := wire.Source
	if !s.nativeRecord || s.walkRecord == nil {
		batchComputeError(w, http.StatusForbidden)
		return
	}
	if wire.Version != 1 || wire.Kind != session.NativeRecord || wire.Lane != "fresh" || wire.ContentID != "" || len(wire.Chunks)+len(wire.Covered) != 0 || wire.Epoch != 0 || src.Revision <= 0 || src.Meta.ConversationID == "" || src.Meta.UntrustedCapture || !src.Meta.Fresh {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	wire.Chunks = []sessionAudioWire{{Meta: src.Meta}}
	if !s.validBackfill(wire) || stampCapture(r, wire.Chunks) != nil {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	src.Meta = wire.Chunks[0].Meta
	limit, open := s.admissionLimit(p)
	if !open {
		batchComputeError(w, http.StatusUnauthorized)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), limit)
	defer cancel()
	select {
	case s.recordSlots <- struct{}{}:
		defer func() { <-s.recordSlots }()
	default:
		s.refuseSource(w, r, "record_busy")
		return
	}
	if ctx.Err() != nil {
		s.refuseSource(w, r, "record_timeout")
		return
	}
	if src.Prepare {
		s.prepareSource(ctx, w, r, p, *src)
		return
	}
	d, status, _ := wire.uploadDetails(true)
	if len(src.Digest) != 64 || status != 0 || wire.Files != len(d.Keys) || !rules.CompleteRecord(d.RecordRanges, src.Revision, len(d.Keys)) {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	d.Allowance = p.allowance
	d.AcceptBy = p.expires
	receipt, err := s.commitSource(ctx, p, *src, d)
	if errors.Is(err, errRecordTimeout) {
		s.refuseSource(w, r, "record_timeout")
		return
	}
	err = s.settleRefusal(ctx, p.uid, err)
	s.recordIntake(err)
	if err != nil {
		code, reason := admissionFailure(err)
		s.rejectSession(w, r, code, reason, "")
		return
	}
	disposition := "cache_hit"
	if receipt.Inserted {
		disposition = "accepted"
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "upload_id": receipt.Handle, "disposition": disposition})
}

// Only refusals proven to precede publication can release Python's claim.
var errRecordTimeout = errors.New("record read timed out before admission")

// errPrivacyUnavailable is a privacy authority that did not answer. It says nothing about the recording.
var errPrivacyUnavailable = errors.New("record privacy authority unavailable")

// recordRecheck bounds how long a prepare keeps reading after its owner deletes the recording.
const recordRecheck = time.Second

// readPermitted reads a recording for a prepare, which holds no erasure lock. It opens no object
// until the privacy authority allows the read, asks again every recordRecheck, and cancels the read
// at the first refusal or missing answer.
func (s sessionHTTP) readPermitted(ctx context.Context, p sessionOwnerProof, src recordSource) (recordManifest, error) {
	if s.recordReadable == nil {
		return recordManifest{}, errPrivacyUnavailable
	}
	check := func(ctx context.Context) error {
		err := s.recordReadable(ctx, p.uid, src.Meta.ConversationID, src.Meta.PrivacyGeneration)
		if err != nil && !errors.Is(err, queue.ErrErased) {
			return errors.Join(errPrivacyUnavailable, err)
		}
		return err
	}
	if err := check(ctx); err != nil {
		return recordManifest{}, err
	}
	read, cancel := context.WithCancelCause(ctx)
	watched := make(chan struct{})
	go func() {
		defer close(watched)
		tick := time.NewTicker(recordRecheck)
		defer tick.Stop()
		for {
			select {
			case <-read.Done():
				return
			case <-tick.C:
				if err := check(read); err != nil {
					cancel(err)
					return
				}
			}
		}
	}()
	m, err := s.readRecord(read, p, src, nil)
	stopped := context.Cause(read)
	cancel(nil)
	<-watched
	if stopped != nil {
		return recordManifest{}, stopped
	}
	return m, err
}

func (s sessionHTTP) prepareSource(ctx context.Context, w http.ResponseWriter, r *http.Request, p sessionOwnerProof, src recordSource) {
	m, err := s.readPermitted(ctx, p, src)
	if ctx.Err() != nil {
		s.refuseSource(w, r, "record_timeout")
		return
	}
	if errors.Is(err, queue.ErrErased) {
		s.rejectSession(w, r, http.StatusGone, "privacy", "")
		return
	}
	if errors.Is(err, session.ErrRecordManifestKey) {
		s.refuseSource(w, r, "record_inventory")
		return
	}
	if errors.Is(err, errPrivacyUnavailable) {
		s.refuseSource(w, r, "privacy_unavailable")
		return
	}
	if err != nil || !rules.CompleteRecord(m.Ranges, src.Revision, len(m.Keys)) {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	writeBatchCompute(w, http.StatusOK, m)
}

func (s sessionHTTP) refuseSource(w http.ResponseWriter, r *http.Request, reason string) {
	if s.observeIntake != nil {
		s.observeIntake(reason)
	}
	s.rejectSession(w, r, http.StatusServiceUnavailable, reason, "")
}

func (s sessionHTTP) commitSource(ctx context.Context, p sessionOwnerProof, src recordSource, d session.UploadDetails) (session.UploadReceipt, error) {
	var receipt session.UploadReceipt
	readComplete := false
	err := s.admitUpload(ctx, p.uid, func() ([]sessionprivacy.Capture, error) {
		spans := make([]sessionprivacy.Capture, len(d.Keys))
		for i, v := range d.RecordRanges {
			spans[i] = sessionprivacy.Capture{Start: v.Start, End: v.End, Target: src.Meta.ConversationID}
		}
		return spans, nil
	}, session.CaptureGap.Seconds(), func() error {
		var e error
		receipt, e = s.intake.AdmitRecord(ctx, p.uid, d, func(yield func(session.Audio, error) bool) {
			stopped := false
			m, readErr := s.readRecord(ctx, p, src, func(audio session.Audio) error {
				if !yield(audio, nil) {
					stopped = true
					return context.Canceled
				}
				return nil
			})
			if stopped {
				return
			}
			if readErr == nil && (m.Digest != src.Digest || !slices.Equal(m.Ranges, d.RecordRanges) || !slices.Equal(m.Keys, d.Keys)) {
				readErr = session.ErrRecordManifestKey
			}
			if readErr != nil {
				yield(session.Audio{}, readErr)
				return
			}
			readComplete = true
		})
		return e
	})
	// A lost response after staging may hide a committed upload. Never tag it.
	if !readComplete && err != nil && (ctx.Err() != nil || errors.Is(err, context.DeadlineExceeded)) {
		return receipt, errRecordTimeout
	}
	return receipt, err
}
