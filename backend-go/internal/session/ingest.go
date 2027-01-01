package session

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"math"
	"slices"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Audio contains one captured chunk and the information needed to admit it.
type Audio struct {
	Bytes        []byte
	CaptureStart float64
	Duration     float64
	Silent       bool
	Route        Route
	Metadata     json.RawMessage
}

// UploadStore atomically admits the chunks of an upload.
type UploadStore interface {
	Store
	AdmitUpload(context.Context, queue.Admitting, string, []Chunk, UploadDetails) ([]Chunk, bool, error)
}

// Intake validates chunks, stages audio, and records admission.
type Intake struct {
	Queue   *queue.Store
	Store   UploadStore
	Objects ObjectStore
}

// UploadDetails holds upload metadata used for status polling.
type UploadDetails struct {
	// EngineEpoch comes from the authenticated edge request, even on a
	// retry whose existing chunk still carries older metadata.
	EngineEpoch int64
	ContentID   string
	Files       int
	Lane        string
	// Kind defaults to ExternalUpload. Record kinds bind their chunks to the
	// sealed RecordRanges; only a native recording carries a Finish.
	Kind         Kind
	RecordRanges []RecordRange
	Finish       *Finish
	// Keys lists the complete upload, including single-request native records.
	Keys []IdempotencyKey
	// Covered lists keys of Keys that name chunks Go already holds: the edge
	// removed samples it proved identical to them (SCA-10803). The upload's
	// receipt follows those chunks; no audio for them is sent or staged again.
	Covered []IdempotencyKey
	// AcceptBy, when set, is the last instant the admission may commit
	// (SCA-9064): the store re-reads its clock inside the transaction, after
	// every write and just before commit, and rolls back with ErrExpired after it.
	AcceptBy time.Time
	// Plan, when set, is the owner's plan from the edge's fenced read after
	// every chunk was staged. The store then does not read the account again.
	Plan *PlanObservation
	// Allowance, when set, is the edge's signed decision for this upload: it
	// has already resolved the owner's plan, promo, credit and usage, so the
	// store obeys it instead of working the plan out again.
	Allowance *AllowanceClaim
}

// AllowanceClaim is the edge's one allowance decision for an upload. Funded
// means managed with no limit. Otherwise Seconds is what the owner may still
// have transcribed this month (UTC, "2006-01"), before any audio this engine
// admitted, because no Go sync session writes the usage the edge reads.
type AllowanceClaim struct {
	Funded  bool
	Seconds int64
	Period  string
}

// PlanObservation is a server-side read of the owner's plan, never a client field.
type PlanObservation struct {
	Plan      string
	PaidUntil int64
	NewFree   bool
	Now       time.Time
}

// ValidManifest keeps multipart receipts external-only. Staged parts carry
// no record evidence, so a later request cannot supply it on their behalf.
func (d UploadDetails) ValidManifest() bool {
	if d.ContentID == "" {
		return len(d.Covered) == 0
	}
	kind, _ := d.Kind.Normalize()
	return kind == ExternalUpload && len(d.RecordRanges) == 0 && d.Finish == nil
}

// UploadReceipt identifies an admitted upload and reports whether it inserted a chunk.
type UploadReceipt struct {
	Handle   string
	Chunks   []Chunk
	Inserted bool
}

// Admit admits the supplied audio and returns its chunks.
func (s Intake) Admit(ctx context.Context, uid string, in Audio) (Chunk, bool, error) {
	receipt, err := s.AdmitUpload(ctx, uid, []Audio{in}, UploadDetails{Files: 1, Lane: "fresh"})
	if err != nil {
		return Chunk{}, false, err
	}
	return receipt.Chunks[0], receipt.Inserted, nil
}

// AdmitUpload stages speech at deterministic keys and commits all resulting
// chunks in one transaction under the tenant's erasure barrier. Only a failed
// chunk's new attempt replaces a staged copy.
func (s Intake) AdmitUpload(ctx context.Context, uid string, input []Audio, details UploadDetails) (UploadReceipt, error) {
	return s.admit(ctx, uid, input, details, nil, nil)
}

// Ready is the caller's last authority check. It runs after every chunk is
// staged and immediately before SQL admission, and supplies the plan the
// admission reserves against.
type Ready func(context.Context, queue.Admitting) (*PlanObservation, error)

// AdmitScoped uses the caller's tenant erasure barrier and content lock.
// Scope.Subject permits a single lock per scope. SQL verifies the manifest
// and owns chunk deduplication across distinct uploads with overlapping audio.
func (s Intake) AdmitScoped(ctx context.Context, a queue.Admitting, input []Audio, details UploadDetails, ready Ready) (UploadReceipt, error) {
	if a.Err() != nil || details.ContentID == "" || ready == nil {
		return UploadReceipt{}, ErrAdmitScope
	}
	return s.admit(ctx, a.Tenant(), input, details, &a, ready)
}

func (s Intake) admit(ctx context.Context, uid string, input []Audio, details UploadDetails, scoped *queue.Admitting, ready Ready) (UploadReceipt, error) {
	if !details.ValidManifest() {
		return UploadReceipt{}, ErrIngestManifest
	}
	// An upload that repeats only audio Go holds sends no chunk of its own.
	var chunks []Chunk
	keys, err := details.Keys, error(nil)
	if len(input) > 0 || len(details.Covered) == 0 {
		chunks, keys, err = prepareUpload(uid, input, details.Keys)
	}
	if err != nil {
		return UploadReceipt{}, err
	}
	// Records must arrive in one request. A manifest cannot name missing chunks.
	if details.Kind != "" && details.Kind != ExternalUpload {
		for _, key := range details.Keys {
			if !slices.ContainsFunc(chunks, func(c Chunk) bool { return c.Key == key }) {
				return UploadReceipt{}, ErrRecordManifestKey
			}
		}
	}
	handle := UploadHandle(keys)
	receipt := UploadReceipt{Handle: handle}
	write := func(a queue.Admitting) error {
		if stageErr := s.stageAll(ctx, a, chunks, input); stageErr != nil {
			return stageErr
		}
		if ready != nil {
			plan, readyErr := ready(ctx, a)
			if readyErr != nil {
				return readyErr
			}
			details.Plan = plan
		}
		var admitErr error
		receipt.Chunks, receipt.Inserted, admitErr = s.Store.AdmitUpload(ctx, a, handle, chunks, details)
		return admitErr
	}
	if scoped != nil {
		err = write(*scoped)
	} else {
		err = s.Queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
			return sc.Subject(ctx, "session.upload", handle, func() error { return write(sc.Admitting()) })
		})
	}
	return receipt, err
}

func prepareUpload(uid string, input []Audio, manifest []IdempotencyKey) ([]Chunk, []IdempotencyKey, error) {
	if uid == "" || len(input) == 0 || len(input) > 128 {
		return nil, nil, ErrPrepareEnvelope
	}
	chunks := make([]Chunk, len(input))
	keys := make([]IdempotencyKey, len(input))
	for i, in := range input {
		if len(in.Bytes) == 0 || !(in.Duration > 0 && in.Duration <= 7200) ||
			math.Abs(in.CaptureStart) >= 1e11 || math.IsNaN(in.CaptureStart) ||
			(!in.Silent && in.Route != GPU && in.Route != Modulate && in.Route != Soniox && in.Route != Cohere) {
			return nil, nil, ErrPrepareAudio
		}
		key := Key(uid, in.CaptureStart, sha256.Sum256(in.Bytes))
		keys[i] = key
		chunks[i] = Chunk{UID: uid, Key: key, CaptureStart: in.CaptureStart, CaptureEnd: in.CaptureStart + in.Duration,
			Metadata: in.Metadata, State: Silent}
		if !in.Silent {
			chunks[i].State, chunks[i].Route = Pending, in.Route
		}
	}
	if len(manifest) > 0 {
		for _, key := range keys {
			if !slices.Contains(manifest, key) {
				return nil, nil, ErrPrepareManifestKey
			}
		}
		keys = manifest
	}
	return chunks, keys, nil
}

func (s Intake) stageAll(ctx context.Context, a queue.Admitting, chunks []Chunk, input []Audio) error {
	for i := range chunks {
		if err := s.stage(ctx, a, &chunks[i], input[i].Bytes); err != nil {
			return err
		}
	}
	return nil
}

func (s Intake) stage(ctx context.Context, a queue.Admitting, chunk *Chunk, audio []byte) error {
	prior, err := s.Store.Lookup(ctx, a, chunk.Key)
	if err == nil {
		offered := *chunk
		*chunk = prior
		if offered.State == Pending && prior.State == Failed {
			return s.restage(ctx, a, chunk, offered, audio)
		}
		return nil
	}
	if !errors.Is(err, ErrAbsent) {
		return err
	}
	if chunk.State == Silent {
		return nil
	}
	if s.Objects == nil {
		return ErrStageObjects
	}
	// A concurrent admission can reuse this generation. Leave abandoned
	// objects to the staging lifecycle even if our transaction fails.
	chunk.Object, err = s.Objects.Stage(ctx, a, chunk.Key, audio)
	return err
}

// restage gives a failed chunk the audio, route and metadata of its new upload,
// when the store will reopen it. Arriving pending at admission is what asks for that.
func (s Intake) restage(ctx context.Context, a queue.Admitting, chunk *Chunk, offered Chunk, audio []byte) error {
	store, ok := s.Store.(interface {
		Reopenable(context.Context, queue.Admitting, IdempotencyKey) (reopen, replace bool, err error)
		Replaced(ctx context.Context, a queue.Admitting, key IdempotencyKey, old, now ObjectRef) error
	})
	if !ok || s.Objects == nil {
		return nil
	}
	reopen, replace, err := store.Reopenable(ctx, a, chunk.Key)
	if err != nil || !reopen {
		return err
	}
	if replace {
		if offered.Object, offered.HeldCopy, err = s.Objects.Restage(ctx, a, chunk.Key, chunk.Object, audio); err == nil {
			err = store.Replaced(ctx, a, chunk.Key, chunk.Object, offered.Object)
		}
	} else {
		offered.Object, err = s.Objects.Stage(ctx, a, chunk.Key, audio)
	}
	*chunk = offered
	return err
}

// UploadHandle binds a session receipt to the complete set of decoded chunk keys.
func UploadHandle(keys []IdempotencyKey) string {
	keys = slices.Compact(slices.Sorted(slices.Values(keys)))
	if len(keys) == 1 {
		return keys[0].UploadID()
	}
	h := sha256.New()
	for _, key := range keys {
		h.Write([]byte(key))
	}
	return IdempotencyKey(hex.EncodeToString(h.Sum(nil))).UploadID()
}

// OriginalKey separates an encrypted original bundle from every decoded
// chunk, and from earlier admissions of the same content after handback.
func OriginalKey(content string, epoch int64) IdempotencyKey {
	digest := sha256.Sum256([]byte("sync-wal-v1:" + strconv.FormatInt(epoch, 10) + ":" + content))
	return IdempotencyKey(hex.EncodeToString(digest[:]))
}

// AdmitRecord streams the exact manifest under the upload lock. Staged objects
// are reusable on retry. Only the complete transaction can schedule compute.
func (s Intake) AdmitRecord(ctx context.Context, uid string, d UploadDetails, read func(func(Audio, error) bool)) (UploadReceipt, error) {
	if d.Kind != NativeRecord || !d.ValidManifest() || len(d.Keys) == 0 || len(d.Keys) > 128 || len(d.Keys) != len(d.RecordRanges) {
		return UploadReceipt{}, ErrIngestManifest
	}
	receipt := UploadReceipt{Handle: UploadHandle(d.Keys)}
	err := s.Queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		return sc.Subject(ctx, "session.upload", receipt.Handle, func() error {
			a := sc.Admitting()
			chunks, stageErr := s.stageRecord(ctx, a, d, read)
			if stageErr != nil {
				return stageErr
			}
			var admitErr error
			receipt.Chunks, receipt.Inserted, admitErr = s.Store.AdmitUpload(ctx, a, receipt.Handle, chunks, d)
			return admitErr
		})
	})
	return receipt, err
}

func (s Intake) stageRecordPart(ctx context.Context, a queue.Admitting, d UploadDetails, i int, audio Audio) (Chunk, error) {
	if i >= len(d.Keys) {
		return Chunk{}, ErrRecordManifestKey
	}
	var meta Metadata
	if json.Unmarshal(audio.Metadata, &meta) != nil {
		return Chunk{}, ErrInvalid
	}
	meta.RetainedRecord = true
	encoded, err := json.Marshal(meta)
	if err != nil {
		return Chunk{}, ErrInvalid
	}
	audio.Metadata = encoded
	part, _, err := prepareUpload(a.Tenant(), []Audio{audio}, nil)
	if err != nil {
		return Chunk{}, err
	}
	if part[0].Key != d.Keys[i] || part[0].CaptureStart != d.RecordRanges[i].Start {
		return Chunk{}, ErrRecordManifestKey
	}
	if err = s.stage(ctx, a, &part[0], audio.Bytes); err != nil {
		return Chunk{}, errors.Join(ErrInvalid, err)
	}
	return part[0], nil
}

func (s Intake) stageRecord(ctx context.Context, a queue.Admitting, d UploadDetails, read func(func(Audio, error) bool)) ([]Chunk, error) {
	var chunks []Chunk
	for audio, readErr := range read {
		if readErr != nil {
			return nil, errors.Join(ErrInvalid, readErr)
		}
		part, stageErr := s.stageRecordPart(ctx, a, d, len(chunks), audio)
		if stageErr != nil {
			return nil, stageErr
		}
		chunks = append(chunks, part)
	}
	if len(chunks) != len(d.Keys) {
		return nil, ErrRecordManifestKey
	}
	return chunks, nil
}
