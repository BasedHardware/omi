package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	sessionAdmissionPath = "/internal/batch/session-admissions"
	sessionStatusPath    = "/internal/batch/session-status/"
	sessionPaidRelease   = "/internal/batch/session-paid-release"
	sessionUsagePath     = "/internal/batch/session-usage"
	sessionUploadLimit   = 160 << 20
)

type sessionHTTP struct {
	journalBucket  string
	intake         session.Intake
	store          *sessionstore.Store
	queue          *queue.Store
	secret         []byte
	clock          session.Clock
	vendor         map[session.Route]sessionVendor
	observeIntake  func(outcome string)
	observeInvalid func(detail string)
	observeCustody func(reason string)
	// observeRelease counts paid-release calls by the state ReleasePaid returned.
	observeRelease func(state string)
	admitUpload    func(context.Context, string, sessionprivacy.PrepareCaptures, float64, func() error) error
	// ownerPending asks the authority whether a refused owner's refusal can still lift.
	ownerPending func(context.Context, string) (bool, error)
	// byok admits uploads whose owner proof claims BYOK funding. When false
	// (the GO_BATCH_SESSION_BYOK=off kill switch) they are refused with 403.
	byok bool
	// nativeRecord admits the native_record and wal kinds (GO_BATCH_SESSION_NATIVE_RECORD).
	nativeRecord bool
}

// sessionOwnerProof is the signed edge claim. Funding is only present on an
// admission; every other route carries platform funding.
type sessionOwnerProof struct {
	uid     string
	funding session.Funding
	// expires is the proof's own expiry. An admission must be accepted by then
	// (SCA-9064): the caller anchors it to its send-time cohort check.
	expires time.Time
	// allowance is the edge's signed allowance decision for this upload or release. It
	// rides a header of its own, so an older workerd ignores it and an older
	// edge sends none; either way the plan is read here, as before.
	allowance *session.AllowanceClaim
}

func (s sessionHTTP) owner(r *http.Request) sessionOwnerProof {
	token := r.Header.Get("X-Omi-Session-Owner")
	encoded, signature, ok := strings.Cut(token, ".")
	if !ok || len(encoded) > 512 {
		return sessionOwnerProof{}
	}
	subject, expiry, ok := strings.Cut(encoded, ":")
	expiry, funding, hasFunding := strings.Cut(expiry, ":")
	admission := r.Method == http.MethodPost && r.URL.Path == sessionAdmissionPath
	if admission != hasFunding || admission && funding != "platform" && funding != "byok" {
		return sessionOwnerProof{}
	}
	expires, err := strconv.ParseInt(expiry, 10, 64)
	now := s.clock.Now().Unix()
	if !ok || err != nil || expires < now || expires > now+60 {
		return sessionOwnerProof{}
	}
	proof, err := base64.RawURLEncoding.DecodeString(signature)
	if err != nil {
		return sessionOwnerProof{}
	}
	expected := hmac.New(sha256.New, s.secret)
	expected.Write([]byte(r.Method + "\n" + r.URL.Path + "\n" + encoded))
	if !hmac.Equal(proof, expected.Sum(nil)) {
		return sessionOwnerProof{}
	}
	uid, err := base64.RawURLEncoding.DecodeString(subject)
	if err != nil || !batchOpaqueID(string(uid), 128) || string(uid) == "." || string(uid) == ".." {
		return sessionOwnerProof{}
	}
	proved := sessionOwnerProof{uid: string(uid), expires: time.Unix(expires, 0)}
	if funding == "byok" {
		proved.funding = session.BYOKFunded
	}
	if admission && funding == "platform" || r.Method == http.MethodPost && r.URL.Path == sessionPaidRelease {
		proved.allowance = s.allowanceClaim(r, encoded)
	}
	return proved
}

// mount registers every route that takes the session owner proof.
func (s sessionHTTP) mount(mux *http.ServeMux) {
	mux.Handle("POST "+sessionAdmissionPath, s.authFunded(s.admit))
	mux.Handle("POST /internal/batch/session-receipt", s.auth(s.receipt))
	mux.Handle("POST /internal/batch/session-seal", s.auth(s.seal))
	mux.Handle("GET /internal/batch/session-backfill/{content}", s.auth(s.backfill))
	mux.Handle("GET "+sessionStatusPath+"{handle}", s.auth(s.status))
	mux.Handle("POST "+sessionPaidRelease, s.authFunded(s.paidRelease))
	mux.Handle("POST "+sessionAudioPath, s.auth(s.audio))
	mux.Handle("POST "+sessionAudioSavedPath, s.auth(s.audioSaved))
	mux.Handle("POST "+sessionAudioOwnedPath, s.auth(s.audioOwned))
	mux.Handle("GET "+sessionUsagePath, s.auth(s.usage))
	// An ordinary session-ready response does not prove Record admission is enabled.
	mux.Handle("GET /internal/batch/session-native-ready", s.auth(func(w http.ResponseWriter, _ *http.Request, _ string) {
		writeBatchCompute(w, http.StatusOK, map[string]any{
			"version":               1,
			"native_record":         s.nativeRecord,
			"declared_server_batch": s.nativeRecord,
		})
	}))
	mux.Handle("GET /internal/batch/session-ready", s.auth(func(w http.ResponseWriter, _ *http.Request, _ string) {
		writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "ready": true})
	}))
}

func (s sessionHTTP) auth(next func(http.ResponseWriter, *http.Request, string)) http.HandlerFunc {
	return s.authFunded(func(w http.ResponseWriter, r *http.Request, proof sessionOwnerProof) { next(w, r, proof.uid) })
}

// Only constant tags cross the edge. Neither the decoder nor storage errors
// are safe to include in an admission response or log.
func (s sessionHTTP) rejectSession(w http.ResponseWriter, r *http.Request, status int, reason, detail string) {
	if r.URL.Path == sessionAdmissionPath {
		if status == http.StatusUnprocessableEntity {
			if detail == "" {
				detail = reason
			}
			w.Header().Set("X-Omi-Session-Rejection-Detail", detail)
			if s.observeInvalid != nil {
				s.observeInvalid(detail)
			}
		}
		slog.WarnContext(r.Context(), "go_session_admission", "status", status, "reason", reason, "detail", detail)
		w.Header().Set("X-Omi-Session-Rejection", reason)
	}
	batchComputeError(w, status)
}

func (s sessionHTTP) authFunded(next func(http.ResponseWriter, *http.Request, sessionOwnerProof)) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		proof := s.owner(r)
		if proof.uid == "" {
			s.rejectSession(w, r, http.StatusUnauthorized, "owner_proof", "")
			return
		}
		switch proof.funding {
		case session.PlatformFunded:
		case session.BYOKFunded:
			if !s.byok {
				s.rejectSession(w, r, http.StatusForbidden, "byok_disabled", "")
				return
			}
		default:
			s.rejectSession(w, r, http.StatusUnauthorized, "owner_proof", "")
			return
		}
		next(w, r, proof)
	}
}

func (s sessionHTTP) admit(w http.ResponseWriter, r *http.Request, proof sessionOwnerProof) {
	uid := proof.uid
	var wire sessionAdmissionWire
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, sessionUploadLimit))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&wire) != nil || !errors.Is(decoder.Decode(new(any)), io.EOF) {
		s.rejectSession(w, r, http.StatusUnprocessableEntity, "wire", "")
		return
	}
	if wire.Version != 1 || len(wire.Chunks) == 0 || len(wire.Chunks) > 128 || len(wire.Keys) > 128 || wire.Files < 1 ||
		(wire.Lane != "fresh" && wire.Lane != "backfill") || !s.validBackfill(wire) {
		s.rejectSession(w, r, http.StatusUnprocessableEntity, "envelope", "")
		return
	}
	if stampCapture(r, wire.Chunks) != nil {
		s.rejectSession(w, r, http.StatusUnprocessableEntity, "metadata", "")
		return
	}
	details, refusal, detail := wire.uploadDetails(s.nativeRecord)
	if refusal != 0 {
		s.rejectSession(w, r, refusal, "manifest", detail)
		return
	}
	details.AcceptBy = proof.expires
	details.Allowance = proof.allowance
	input, spans, reason, detail := s.admissionChunks(uid, details.Kind, wire.Chunks, proof.funding)
	if reason != "" {
		s.rejectSession(w, r, http.StatusUnprocessableEntity, reason, detail)
		return
	}
	limit, open := s.admissionLimit(proof)
	if !open {
		s.recordIntake(session.ErrExpired)
		s.rejectSession(w, r, http.StatusUnauthorized, "expired", "")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), limit)
	defer cancel()
	receipt, skipped, err := s.admitReplay(ctx, uid, wire, proof, details, input, spans)
	err = s.settleRefusal(ctx, uid, err)
	s.recordCustody(details.Kind, err)
	s.recordIntake(err)
	if err != nil {
		status, reason := admissionFailure(err)
		if reason == "invalid_input" {
			detail = session.AdmissionDetail(err)
		}
		s.rejectSession(w, r, status, reason, detail)
		return
	}
	disposition := "cache_hit"
	if len(receipt.Chunks) == 0 && !skipped {
		disposition = "staged"
	} else if receipt.Inserted {
		disposition = "accepted"
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "disposition": disposition, "upload_id": receipt.Handle})
}

func admissionFailure(err error) (int, string) {
	switch {
	case errors.Is(err, session.ErrPrivacyPending):
		return http.StatusServiceUnavailable, "privacy_pending"
	case errors.Is(err, session.ErrDeleted):
		return http.StatusGone, "deleted"
	case errors.Is(err, queue.ErrErased):
		return http.StatusGone, "privacy"
	case errors.Is(err, sessionstore.ErrReceiptConflict):
		return http.StatusUnprocessableEntity, "receipt_conflict"
	case errors.Is(err, session.ErrInvalid):
		return http.StatusUnprocessableEntity, "invalid_input"
	case errors.Is(err, session.ErrExpired):
		return http.StatusUnauthorized, "expired"
	case errors.Is(err, sessionstore.ErrEpochSealed):
		return http.StatusServiceUnavailable, "epoch_sealed"
	default:
		return http.StatusServiceUnavailable, "store"
	}
}

// admissionLimit bounds acceptance by the proof, not only the request's start:
// a body that arrives after the proof expires is refused, and admission stops by then.
func (s sessionHTTP) admissionLimit(proof sessionOwnerProof) (time.Duration, bool) {
	limit := 25 * time.Second
	if proof.expires.IsZero() {
		return limit, true
	}
	remaining := proof.expires.Sub(s.clock.Now())
	return min(limit, remaining), remaining > 0
}

func (s sessionHTTP) recordCustody(kind session.Kind, err error) {
	if s.observeCustody == nil || kind != session.ExternalUpload {
		return
	}
	switch {
	case errors.Is(err, sessionstore.ErrEpochSealed):
		s.observeCustody("epoch_sealed")
	case errors.Is(err, sessionstore.ErrReceiptConflict):
		s.observeCustody("receipt_conflict")
	}
}

func (s sessionHTTP) recordIntake(err error) {
	if s.observeIntake == nil {
		return
	}
	switch {
	case err == nil:
		s.observeIntake("ok")
	case errors.Is(err, session.ErrExpired):
		s.observeIntake("expired")
	case errors.Is(err, session.ErrDeleted), errors.Is(err, queue.ErrErased), errors.Is(err, session.ErrInvalid):
		// Policy refusals and bad input are neither successful work nor service failures.
	default:
		s.observeIntake("error")
	}
}

// admissionChunks stamps every chunk with the proof's funding. Funding in the
// unsigned body is refused, so a caller cannot widen an exemption it was not
// signed for. A retry of an admitted chunk keeps its first funding decision.
func (s sessionHTTP) admissionChunks(uid string, kind session.Kind, chunks []sessionAudioWire, funding session.Funding) ([]session.Audio, []sessionprivacy.Capture, string, string) {
	input := make([]session.Audio, len(chunks))
	spans := make([]sessionprivacy.Capture, len(chunks))
	for i, c := range chunks {
		duration, silent, err := inspectSessionWAV(c.Bytes)
		switch {
		case err != nil:
			return nil, nil, "wav", session.AdmissionDetail(err)
		case c.Meta.EngineEpoch <= 0 || c.Meta.EngineEpoch != chunks[0].Meta.EngineEpoch:
			return nil, nil, "epoch", ""
		case c.Meta.PrivacyGeneration < 0:
			return nil, nil, "generation", ""
		case c.Meta.Funding != session.PlatformFunded:
			return nil, nil, "funding", ""
		case c.Meta.StoreOnly():
			return nil, nil, "metadata", ""
		case c.Route != session.GPU && s.vendor[c.Route] == nil:
			return nil, nil, "route", ""
		case c.Capture <= -1e11 || c.Capture >= 1e11:
			return nil, nil, "capture", ""
		}
		c.Meta.Funding = funding
		if c.Route != session.GPU {
			measured, vadErr := session.SpeechLength(c.Meta.VendorSpans, duration)
			if vadErr != nil || !c.Meta.VendorSkip && measured <= 0 {
				return nil, nil, "vendor_spans", ""
			}
			silent = c.Meta.VendorSkip
		}
		meta, err := json.Marshal(c.Meta)
		if err != nil {
			return nil, nil, "metadata", ""
		}
		input[i] = session.Audio{Bytes: c.Bytes, CaptureStart: c.Capture, Duration: duration,
			Silent: silent, Route: c.Route, Metadata: meta}
		spans[i] = sessionprivacy.Capture{Start: c.Capture, End: c.Capture + duration}
		if !c.Meta.UntrustedCapture {
			spans[i].Target = c.Meta.ConversationID
		}
		// A named chunk can start a standalone or join one. Check both
		// identities before staging, including while the purge is pending.
		if kind == session.ExternalUpload && spans[i].Target != "" {
			key := session.Key(uid, c.Capture, sha256.Sum256(c.Bytes))
			spans = append(spans, sessionprivacy.Capture{Target: key.SessionID()},
				sessionprivacy.Capture{Target: key.ReplayFence(), ChunkKey: string(key)})
		}
	}
	return input, spans, "", ""
}

// inspectSessionWAV accepts the mono PCM16 format emitted by the sync decoder.
// For recall, the detector skips only clips with no sample above the noise floor.
func inspectSessionWAV(raw []byte) (duration float64, silent bool, err error) {
	if len(raw) < 12 || string(raw[:4]) != "RIFF" || string(raw[8:12]) != "WAVE" ||
		int(binary.LittleEndian.Uint32(raw[4:8]))+8 != len(raw) {
		return 0, false, session.ErrWAVHeader
	}
	var format, data []byte
	for offset := 12; offset+8 <= len(raw); {
		name := string(raw[offset : offset+4])
		size := int(binary.LittleEndian.Uint32(raw[offset+4 : offset+8]))
		start := offset + 8
		if size > len(raw)-start || size+size%2 > len(raw)-start {
			return 0, false, session.ErrWAVSize
		}
		switch name {
		case "fmt ":
			if format != nil {
				return 0, false, session.ErrWAVDuplicateFormat
			}
			format = raw[start : start+size]
		case "data":
			if data != nil {
				return 0, false, session.ErrWAVDuplicateData
			}
			data = raw[start : start+size]
		}
		offset = start + size + size%2
	}
	if len(format) < 16 || len(data) == 0 || len(data)%2 != 0 ||
		binary.LittleEndian.Uint16(format[0:2]) != 1 || binary.LittleEndian.Uint16(format[2:4]) != 1 ||
		binary.LittleEndian.Uint32(format[4:8]) != 16000 || binary.LittleEndian.Uint16(format[14:16]) != 16 {
		return 0, false, session.ErrWAVFormat
	}
	duration = float64(len(data)) / 32000
	for i := 0; i < len(data); i += 2 {
		// PCM16 stores negative values in two's complement. The unsigned
		// interval between +32 and -32 contains every sample above the floor.
		sample := binary.LittleEndian.Uint16(data[i : i+2])
		if sample > 32 && sample < 1<<16-32 {
			return duration, false, nil
		}
	}
	return duration, true, nil
}

func (s sessionHTTP) status(w http.ResponseWriter, r *http.Request, uid string) {
	handle := r.PathValue("handle")
	key, ok := strings.CutPrefix(handle, "bp_go_")
	if !ok || !sessionstore.ValidKey(session.IdempotencyKey(key)) {
		batchComputeError(w, http.StatusNotFound)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	var status struct {
		sessionstore.UploadStatus
		// Reopenable says a retry of this file at the owner's current epoch would be transcribed again.
		Reopenable bool `json:"reopenable,omitempty"`
	}
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		var err error
		if r.Header.Get("X-Omi-Session-Replay") == "1" {
			if err = s.store.CheckVendorDeletion(ctx, sc.Admitting(), "", handle); err != nil {
				return err
			}
		}
		status.UploadStatus, err = s.store.Status(ctx, sc.Admitting(), handle)
		if err == nil && status.Failed > 0 {
			status.Reopenable, err = s.store.ReopenableUpload(ctx, sc.Admitting(), handle)
		}
		return err
	})
	switch {
	case errors.Is(err, session.ErrDeleted):
		batchComputeError(w, http.StatusConflict)
	case errors.Is(err, session.ErrAbsent), errors.Is(err, queue.ErrErased):
		batchComputeError(w, http.StatusNotFound)
	case err != nil:
		batchComputeError(w, http.StatusServiceUnavailable)
	default:
		writeBatchCompute(w, http.StatusOK, status)
	}
}

// seal closes an epoch and pages its receipts once they are final. An early
// request does not wait for the epoch's work to settle; "drained" then says only
// that the receipts are final.
func (s sessionHTTP) seal(w http.ResponseWriter, r *http.Request, uid string) {
	var request struct {
		Epoch int64  `json:"epoch"`
		After string `json:"after"`
		Early bool   `json:"early"`
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&request) != nil || !errors.Is(decoder.Decode(new(any)), io.EOF) || request.Epoch <= 0 ||
		(request.After != "" && !sessionstore.ValidKey(session.IdempotencyKey(request.After))) {
		batchComputeError(w, http.StatusUnprocessableEntity)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()
	seal := s.store.SealEpoch
	if request.Early {
		seal = s.store.SealEpochEarly
	}
	drained, err := seal(ctx, uid, request.Epoch)
	if err != nil {
		if s.observeCustody != nil && !errors.Is(err, queue.ErrErased) && !errors.Is(err, session.ErrDeleted) {
			s.observeCustody("seal_error")
		}
		batchComputeError(w, http.StatusServiceUnavailable)
		return
	}
	receipts := []sessionstore.ExternalReceipt{}
	if drained {
		page, err := s.store.SealedReceipts(ctx, uid, request.Epoch, request.After)
		if err != nil {
			if s.observeCustody != nil {
				s.observeCustody("sealed_receipts_error")
			}
			batchComputeError(w, http.StatusServiceUnavailable)
			return
		}
		receipts = append(receipts, page...)
	}
	writeBatchCompute(w, http.StatusOK, map[string]any{
		"version": 1, "epoch": request.Epoch, "drained": drained, "receipts": receipts,
	})
}

// tenantHash stands for an owner in logs, in the form apix writes on its request
// lines: a salted hash that correlates one owner's lines and hides the uid.
func (s sessionHTTP) tenantHash(uid string) string {
	mac := hmac.New(sha256.New, s.secret)
	mac.Write([]byte("tenant-log:" + uid))
	return hex.EncodeToString(mac.Sum(nil))[:16]
}

// Keep the original manifest and proof. Only existing live chunks may
// be restaged after partial purge, under the usual capture privacy lock.
func (s sessionHTTP) admitReplay(ctx context.Context, uid string, wire sessionAdmissionWire, proof sessionOwnerProof, details session.UploadDetails, input []session.Audio, spans []sessionprivacy.Capture) (session.UploadReceipt, bool, error) {
	var receipt session.UploadReceipt
	prepare := func() ([]sessionprivacy.Capture, error) {
		if details.ContentID == "" || len(details.Keys) < 2 {
			return spans, nil
		}
		var keys []session.IdempotencyKey
		err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
			var e error
			keys, e = s.store.ReplayKeys(ctx, sc.Admitting(), details)
			return e
		})
		if err != nil || keys == nil {
			return spans, err
		}
		var kept []sessionAudioWire
		for _, chunk := range wire.Chunks {
			key := session.Key(uid, chunk.Capture, sha256.Sum256(chunk.Bytes))
			if !slices.Contains(details.Keys, key) {
				return nil, session.ErrPrepareManifestKey
			}
			if slices.Contains(keys, key) {
				kept = append(kept, chunk)
			}
		}
		var reason string
		input, spans, reason, _ = s.admissionChunks(uid, details.Kind, kept, proof.funding)
		if reason != "" {
			return nil, session.ErrInvalid
		}
		return spans, nil
	}
	upload := func() error {
		if err := s.checkClaim(ctx, wire, proof); err != nil {
			return err
		}
		if len(input) == 0 {
			receipt.Handle = session.UploadHandle(details.Keys)
			return s.confirmReplayPage(ctx, uid, details, receipt.Handle)
		}
		var err error
		receipt, err = s.intake.AdmitUpload(ctx, uid, input, details)
		return err
	}
	err := s.admitUpload(ctx, uid, prepare, session.CaptureGap.Seconds(), upload)
	return receipt, len(input) == 0, err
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
