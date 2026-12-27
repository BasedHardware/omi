package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// receipt resolves a lost upload response without sealing the epoch or decoding again.
// Only an explicit miss permits fresh admission. Do not return conversation results.
func (s sessionHTTP) receipt(w http.ResponseWriter, r *http.Request, uid string) {
	var request struct {
		Epoch   int64  `json:"epoch"`
		Content string `json:"content_id"`
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&request) != nil || !errors.Is(decoder.Decode(new(any)), io.EOF) ||
		request.Epoch <= 0 || !sessionstore.ValidKey(session.IdempotencyKey(request.Content)) {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	var status *sessionstore.UploadStatus
	err := s.admitUpload(ctx, uid, nil, session.CaptureGap.Seconds(), func() error {
		return s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
			a := sc.Admitting()
			handle, err := s.store.ReplayUpload(ctx, a, request.Content, request.Epoch)
			if err != nil || handle == "" {
				return err
			}
			if err = s.store.CheckVendorDeletion(ctx, a, "", handle); err != nil {
				return err
			}
			// A miss sends the phone's retry to admission, which reopens it.
			if reopen, lookupErr := s.store.ReopenableUpload(ctx, a, handle); reopen || lookupErr != nil {
				return lookupErr
			}
			projection, err := s.store.Status(ctx, a, handle)
			if err != nil {
				return err
			}
			projection.Result = nil
			status = &projection
			return a.Err()
		})
	})
	if errors.Is(err, session.ErrDeleted) {
		batchComputeError(w, http.StatusConflict)
		return
	}
	if err != nil {
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "epoch": request.Epoch, "content_id": request.Content, "receipt": status})
}

// survivingChunks keeps the sent chunks whose keys survive. Every one must be on the manifest.
func survivingChunks(uid string, sent []sessionAudioWire, manifest, keys []session.IdempotencyKey) ([]sessionAudioWire, error) {
	var kept []sessionAudioWire
	for _, chunk := range sent {
		key := session.Key(uid, chunk.Capture, sha256.Sum256(chunk.Bytes))
		if !slices.Contains(manifest, key) {
			return nil, session.ErrPrepareManifestKey
		}
		if slices.Contains(keys, key) {
			kept = append(kept, chunk)
		}
	}
	return kept, nil
}

// uploadKeys names every chunk of an upload. A request without a manifest holds all of them.
func uploadKeys(uid string, wire sessionAdmissionWire) []session.IdempotencyKey {
	keys := slices.Clone(wire.Keys)
	if len(keys) == 0 {
		for _, chunk := range wire.Chunks {
			keys = append(keys, session.Key(uid, chunk.Capture, sha256.Sum256(chunk.Bytes)))
		}
	}
	return keys
}

// ownerDeleted reports whether the owner deleted this upload. Its audio must not be staged again.
// Audio that another deleted upload shared is refused until that upload's copies are erased.
func (s sessionHTTP) ownerDeleted(ctx context.Context, uid string, kind session.Kind, handle string, keys []session.IdempotencyKey) (deleted bool, err error) {
	if kind != session.ExternalUpload {
		return false, nil
	}
	var erasing bool
	err = s.queue.Tenant(ctx, uid, func(sc *queue.Scope) (e error) {
		deleted, erasing, e = s.store.UploadFence(ctx, sc.Admitting(), handle, keys)
		return e
	})
	if err == nil && erasing && !deleted {
		err = session.ErrPrivacyPending
	}
	return deleted, err
}

// Keep the original manifest and proof. Only existing live chunks may
// be restaged after partial purge, under the usual capture privacy lock.
func (s sessionHTTP) admitReplay(ctx context.Context, uid string, wire sessionAdmissionWire, proof sessionOwnerProof, details session.UploadDetails, input []session.Audio, spans []sessionprivacy.Capture) (session.UploadReceipt, bool, error) {
	var receipt session.UploadReceipt
	var narrowed, cancelled bool
	prepare := func() ([]sessionprivacy.Capture, error) {
		var err error
		all := uploadKeys(uid, wire)
		receipt.Handle = session.UploadHandle(all)
		if cancelled, err = s.ownerDeleted(ctx, uid, details.Kind, receipt.Handle, all); err != nil || cancelled {
			return nil, err
		}
		if details.ContentID == "" || len(details.Keys) < 2 {
			return spans, nil
		}
		var keys []session.IdempotencyKey
		err = s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
			var e error
			keys, e = s.store.ReplayKeys(ctx, sc.Admitting(), details)
			return e
		})
		if err != nil || keys == nil {
			return spans, err
		}
		narrowed = true
		kept, err := survivingChunks(uid, wire.Chunks, details.Keys, keys)
		if err != nil {
			return nil, err
		}
		var reason string
		input, spans, reason, _ = s.admissionChunks(uid, details.Kind, kept, proof.funding)
		if reason != "" {
			return nil, session.ErrInvalid
		}
		return spans, nil
	}
	upload := func() error {
		if cancelled {
			return nil // Its status says that the owner deleted it.
		}
		// An upload that only repeats held audio (SCA-10803) also sends nothing, and still needs its receipt.
		if narrowed && len(input) == 0 {
			receipt.Handle = session.UploadHandle(details.Keys)
			return s.confirmReplayPage(ctx, uid, details, receipt.Handle)
		}
		var err error
		receipt, err = s.intake.AdmitUpload(ctx, uid, input, details)
		return err
	}
	err := s.admitUpload(ctx, uid, prepare, session.CaptureGap.Seconds(), upload)
	return receipt, cancelled || narrowed && len(input) == 0, err
}

// A page containing only purged keys can be the final page. Acknowledge
// it as a cache hit only while the surviving upload still owns the epoch.
func (s sessionHTTP) confirmReplayPage(ctx context.Context, uid string, details session.UploadDetails, handle string) error {
	return s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		a := sc.Admitting()
		committed, err := s.store.ReplayUpload(ctx, a, details.ContentID, details.EngineEpoch)
		if err != nil {
			return err
		}
		if committed != handle {
			return session.ErrPrivacyPending
		}
		return s.store.CheckVendorDeletion(ctx, a, "", handle)
	})
}
