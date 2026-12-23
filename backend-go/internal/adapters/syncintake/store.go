package syncintake

import (
	"bytes"
	"cmp"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"errors"
	"maps"
	"slices"
	"strings"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Store composes workerd's stores without introducing a second admission ledger.
type Store struct {
	OrdinaryOnly, RetryDecodeFailure bool
	Artifacts                        RecordArtifacts
	Waits                            WaitPolicy
	Docs                             *docstore.Store
	Clock                            clock.Clock
	Stage, ProtectedUID              string
	Enabled                          bool
	CheckRamp                        func(map[string]any, string, bool) error
	IntakeOpen                       func(map[string]any) bool
	Enroll                           func(context.Context, docstore.Live, api.Batch) (int64, error)
	Handback                         func(context.Context, docstore.Live, int64) (bool, error)
	Standby, BackfillPaused, FairUse bool
	BackfillLimit, DailyLimit        time.Duration
	Exempt                           map[string]bool
	Metered, Unlimited               Speech
	Usage                            func(context.Context, docstore.Live, time.Time) (Speech, error)
	Opus                             func() (PacketDecoder, error)
	Intake                           session.Intake
	Fence                            func(context.Context, string, []pg.SessionCapture, float64, func() error) error
	Receipts                         Receipts
	Discard                          func(context.Context, string, string, []session.IdempotencyKey, func(session.IdempotencyKey) error) error
}

var _ api.UploadIntake = (*Store)(nil)

// pack binds names and exact bytes in a single create-only, encrypted
// generation. Multipart boundaries and file order have no effect on custody.
func pack(files []api.File, raw [][]byte) []byte {
	order := make([]int, len(files))
	size := 4
	for i, f := range files {
		order[i] = i
		size += 8 + len(f.Name) + len(raw[i])
	}
	slices.SortFunc(order, func(i, j int) int { return cmp.Compare(files[i].Name, files[j].Name) })
	out := make([]byte, 0, size)
	out = append(out, "WAL1"...)
	for _, i := range order {
		out = binary.AppendUvarint(out, uint64(len(files[i].Name)))
		out = append(out, files[i].Name...)
		out = binary.AppendUvarint(out, uint64(len(raw[i])))
		out = append(out, raw[i]...)
	}
	return out
}

func source(files []api.File) string {
	for _, f := range files {
		name := strings.ToLower(f.Name)
		if strings.Contains(name, "limitless") {
			return "limitless"
		}
		if strings.Contains(name, "omibatchphone") || strings.Contains(name, "phonemic") {
			return "phone"
		}
	}
	return "omi"
}

// Submit holds the account and capture fences around original staging,
// worker admission and replay. Under them it reads authority and policy
// before staging any byte, and again after every decoded chunk is staged,
// immediately before SQL admission. The SQL manifest checks the decoded spans
// again in the commit transaction and rejects an epoch sealed mid-flight.
func (s *Store) Submit(ctx context.Context, c apix.Call, b api.Batch, raw [][]byte) (api.Status, error) {
	var status api.Status
	spans := make([]pg.SessionCapture, len(b.Files))
	for i, f := range b.Files {
		spans[i] = pg.SessionCapture{Start: f.Timestamp, End: f.Timestamp, Target: b.Conversation}
	}
	uid := c.Tenant()
	objects, ok := s.Intake.Objects.(Originals)
	if !ok || c.Err() != nil {
		return status, api.ErrUnavailable
	}
	writes := &staging{Originals: objects, created: make(map[session.IdempotencyKey]session.ObjectRef)}
	local := *s
	local.Intake.Objects = writes
	err := s.Fence(ctx, uid, spans, session.CaptureGap.Seconds(), func() error {
		return s.Intake.Queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
			return sc.Subject(ctx, "sync.original", b.ContentID, func() error {
				var e error
				status, e = local.commit(ctx, sc.Admitting(), b, raw)
				return e
			})
		})
	})
	if err != nil && len(writes.created) > 0 {
		// Do not race an upload that recovered one of our generations.
		cleanup, cancel := pg.Cleanup(ctx, 5*time.Second)
		defer cancel()
		discardErr := s.Discard(cleanup, uid, b.ContentID, slices.Collect(maps.Keys(writes.created)), func(key session.IdempotencyKey) error {
			return s.Intake.Queue.Tenant(cleanup, uid, func(sc *queue.Scope) error {
				return objects.Delete(cleanup, sc.Admitting(), key, writes.created[key])
			})
		})
		if discardErr != nil {
			return api.Status{}, api.ErrUnavailable
		}
	}
	var h handback
	var refused *api.RefusedError
	switch {
	case errors.Is(err, api.ErrIncumbent):
		return api.Status{}, api.ErrIncumbent
	case errors.As(err, &h):
		return api.Status{}, s.resume(ctx, c, h)
	case errors.As(err, &refused):
		return api.Status{}, refused
	case errors.Is(err, session.ErrDeleted), errors.Is(err, queue.ErrErased), errors.Is(err, api.ErrPrivacyBlocked):
		return api.Status{}, api.ErrPrivacyBlocked
	case errors.Is(err, api.ErrDecodeFailed):
		if s.RetryDecodeFailure {
			return api.Status{}, api.ErrUnavailable
		}
		return api.Status{}, api.ErrDecodeFailed
	case err != nil:
		return api.Status{}, api.ErrUnavailable
	}
	return status, nil
}

// commit reads Firestore twice for a new upload and once for a replay. A
// read after the SQL commit would gate only the reply, never custody: a
// revocation then is handled by the owner notices and purge that wait on the
// shared privacy lock held here, exactly as one landing after the reply.
func (s *Store) commit(ctx context.Context, a queue.Admitting, b api.Batch, raw [][]byte) (api.Status, error) {
	auth, decoded, err := s.claim(ctx, a, b, raw)
	if err != nil {
		return api.Status{}, err
	}
	handle, err := s.Receipts.ExternalUpload(ctx, a, b.ContentID, auth.epoch)
	if err != nil {
		return api.Status{}, err
	}
	if replay, done, e := s.replay(ctx, a, handle); done || e != nil {
		return replay, e
	}
	input, deadline, err := s.stageOriginal(ctx, a, b, raw, auth, decoded)
	if err != nil {
		return api.Status{}, err
	}
	details := session.UploadDetails{EngineEpoch: auth.epoch, ContentID: b.ContentID, Files: len(raw), Lane: b.Lane, AcceptBy: deadline}
	meta, err := json.Marshal(session.Metadata{EngineEpoch: auth.epoch, PrivacyGeneration: auth.generation, Language: auth.language,
		Source: source(b.Files), ClientDeviceID: b.Device, ConversationID: auth.target, Locked: b.Locked, Fresh: b.Lane == "fresh"})
	if err != nil {
		return api.Status{}, err
	}
	for i, chunk := range input {
		input[i].Metadata = meta
		details.Keys = append(details.Keys, session.Key(a.Tenant(), chunk.CaptureStart, sha256.Sum256(chunk.Bytes)))
	}
	// The final fence: after every decoded chunk is staged and immediately
	// before SQL admission, which reserves against this read's plan.
	ready := func(ctx context.Context, a queue.Admitting) (*session.PlanObservation, error) {
		next, e := s.recheck(ctx, a, b, auth)
		if e != nil {
			return nil, e
		}
		if !next.planOK {
			return nil, api.ErrUnavailable
		}
		return &next.plan, nil
	}
	receipt, err := s.Intake.AdmitScoped(ctx, a, input, details, ready)
	if err != nil {
		return api.Status{}, err
	}
	if len(receipt.Chunks) == 0 || !api.SessionHandle(receipt.Handle) {
		return api.Status{}, api.ErrUnavailable
	}
	committed, err := s.Receipts.ExternalUpload(ctx, a, b.ContentID, auth.epoch)
	if err != nil || committed != receipt.Handle || a.Err() != nil {
		return api.Status{}, api.ErrUnavailable
	}
	return api.Status{JobID: committed, State: "queued", Poll: new(3000), Segments: len(input), Files: len(raw), Lane: b.Lane}, nil
}

// replay answers an upload whose content is already committed from its
// projection. A failed chunk a new upload may reopen sends it to admission.
func (s *Store) replay(ctx context.Context, a queue.Admitting, handle string) (api.Status, bool, error) {
	if handle == "" {
		return api.Status{}, false, nil
	}
	reopen, err := s.Receipts.ReopenableUpload(ctx, a, handle)
	if err != nil {
		return api.Status{}, false, api.ErrUnavailable
	}
	if reopen {
		return api.Status{}, false, nil
	}
	// The claim read held these barriers before this lookup.
	status, err := s.Receipts.Projection(ctx, a, handle)
	if err != nil || status.JobID != handle {
		return api.Status{}, false, api.ErrUnavailable
	}
	return status, true, a.Err()
}

// claim runs the pre-staging fence under both SQL privacy and erasure
// barriers, so no original is staged against an earlier read. A first upload
// also decodes and enrolls here, and reads again before its epoch stages.
func (s *Store) claim(ctx context.Context, a queue.Admitting, b api.Batch, raw [][]byte) (authority, []session.Audio, error) {
	auth, err := s.admit(ctx, a, b)
	// The only handoff point under the barriers. No SQL admission, owner
	// transition, decode or object creation has run, even on an uncertain read.
	if s.OrdinaryOnly && !errors.Is(err, api.ErrPrivacyBlocked) && (err != nil || auth.epoch <= 0) {
		return authority{}, nil, api.ErrIncumbent
	}
	if err != nil || auth.epoch > 0 {
		return auth, nil, err
	}
	// A malformed first WAL must not change the owner's engine. Established
	// owners still replay an existing receipt without decoding it again.
	decoded, err := s.decode(ctx, b.Files, raw)
	if err != nil {
		return authority{}, nil, err
	}
	auth.epoch, err = s.Enroll(ctx, a, b)
	if err != nil || auth.epoch <= 0 {
		return authority{}, nil, api.ErrUnavailable
	}
	_, err = s.recheck(ctx, a, b, auth)
	return auth, decoded, err
}

// recheck rereads the authority under the caller's barriers and returns that
// snapshot, whose plan the admission then reserves against.
func (s *Store) recheck(ctx context.Context, a queue.Admitting, b api.Batch, auth authority) (authority, error) {
	// Only an ordinary POST carries its routing snapshot to the final
	// check. Receipt probes have no files and enrollment runs off-wave.
	var ramp row
	if s.OrdinaryOnly && len(b.Files) > 0 {
		ramp = auth.uploadRamp
	}
	next, err := s.authorize(ctx, a, b, nil, ramp)
	if err != nil {
		return authority{}, err
	}
	if !next.same(auth) || a.Err() != nil {
		return authority{}, api.ErrUnavailable
	}
	return next, nil
}

func (s *Store) stageOriginal(ctx context.Context, a queue.Admitting, b api.Batch, raw [][]byte, auth authority, input []session.Audio) ([]session.Audio, time.Time, error) {
	key := session.OriginalKey(b.ContentID, auth.epoch)
	bundle := pack(b.Files, raw)
	ref, err := s.Intake.Objects.Stage(ctx, a, key, bundle)
	if err != nil || ref.Generation <= 0 || ref.URI == "" {
		return nil, time.Time{}, api.ErrUnavailable
	}
	// A 412 is not evidence that an existing generation contains this WAL.
	stored, err := s.Intake.Objects.Open(ctx, a, key, ref)
	if err != nil || !bytes.Equal(stored, bundle) {
		return nil, time.Time{}, api.ErrUnavailable
	}
	if input == nil {
		if input, err = s.decode(ctx, b.Files, raw); err != nil {
			return nil, time.Time{}, err
		}
	}
	// Capture time is part of session.Key. Python preserves the decoded
	// timestamp even when the recording ends after receipt.
	deadline := s.Clock.Now().Add(25 * time.Second)
	if requestEnd, ok := ctx.Deadline(); ok && requestEnd.Before(deadline) {
		deadline = requestEnd
	}
	return input, deadline, nil
}

// Receipts reads the worker's current owner-bound projection.
type Receipts interface {
	ExternalUpload(context.Context, queue.Admitting, string, int64) (string, error)
	Projection(context.Context, queue.Admitting, string) (api.Status, error)
	// ReopenableUpload reports whether a new upload may reopen a failed chunk of this one.
	ReopenableUpload(context.Context, queue.Admitting, string) (bool, error)
}

// Originals records ownership of each newly created immutable generation.
type Originals interface {
	session.ObjectStore
	StageCreated(context.Context, queue.Admitting, session.IdempotencyKey, []byte) (session.ObjectRef, bool, error)
}

type staging struct {
	Originals
	created map[session.IdempotencyKey]session.ObjectRef
}

func (s *staging) Stage(ctx context.Context, a queue.Admitting, k session.IdempotencyKey, data []byte) (session.ObjectRef, error) {
	ref, fresh, err := s.StageCreated(ctx, a, k, data)
	if err == nil && fresh {
		s.created[k] = ref
	}
	return ref, err
}

// Refresh replaces an existing generation, so it is never this admission's to
// roll back.
func (s *staging) Refresh(ctx context.Context, a queue.Admitting, k session.IdempotencyKey, ref session.ObjectRef, data []byte) (session.ObjectRef, error) {
	refresher, ok := s.Originals.(session.Refresher)
	if !ok {
		return ref, nil
	}
	return refresher.Refresh(ctx, a, k, ref, data)
}

// LookupUpload never claims an owner. Resolve only a live owner's exact
// committed content ID and recheck the same pin before releasing the handle.
func (s *Store) LookupUpload(ctx context.Context, c apix.Call, content string) (api.Status, error) {
	var status api.Status
	b := api.Batch{ContentID: content}
	err := s.Intake.Queue.Tenant(ctx, c.Tenant(), func(sc *queue.Scope) error {
		a := sc.Admitting()
		auth, err := s.authorize(ctx, a, b, nil, nil)
		if err != nil || auth.epoch == 0 {
			return err
		}
		id, err := s.Receipts.ExternalUpload(ctx, a, content, auth.epoch)
		if err != nil || id == "" {
			return err
		}
		// A miss sends the phone's retry to admission, which reopens it.
		if reopen, reopenErr := s.Receipts.ReopenableUpload(ctx, a, id); reopen || reopenErr != nil {
			return reopenErr
		}
		status, err = s.Receipts.Projection(ctx, a, id)
		if err != nil || status.JobID != id {
			return api.ErrUnavailable
		}
		_, err = s.recheck(ctx, a, b, auth)
		return err
	})
	if errors.Is(err, api.ErrPrivacyBlocked) || errors.Is(err, queue.ErrErased) || errors.Is(err, session.ErrDeleted) {
		return api.Status{}, api.ErrPrivacyBlocked
	}
	if err != nil {
		return api.Status{}, api.ErrUnavailable
	}
	return status, nil
}
