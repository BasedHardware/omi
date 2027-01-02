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
	AllowRetry                       func(map[string]any, string, int) bool
	DiscardRetry                     func(context.Context, string, map[session.IdempotencyKey]session.ObjectRef, func(session.IdempotencyKey) error) error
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
	replay                           bool // answer or repair a committed upload, admit nothing
	// AdmitsV3 reports whether the owner's new recordings feed the v3 builder.
	AdmitsV3 func(context.Context, docstore.Live) bool
	Discard  func(context.Context, string, string, []session.IdempotencyKey, func(session.IdempotencyKey) error) error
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
		// A purged session that was closed is fenced from half a second after its start, where its first file begins.
		spans[i] = pg.SessionCapture{Start: f.Timestamp, End: f.Timestamp + 0.6, Target: b.Conversation}
	}
	uid := c.Tenant()
	objects, ok := s.Intake.Objects.(Originals)
	if !ok || c.Err() != nil {
		return status, api.ErrUnavailable
	}
	writes := &staging{Originals: objects, created: make(map[session.IdempotencyKey]session.ObjectRef)}
	local := *s
	local.Intake.Objects = writes
	commit := func() error {
		return s.Intake.Queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
			return sc.Subject(ctx, "sync.original", b.ContentID, func() error {
				var e error
				status, e = local.commit(ctx, sc.Admitting(), b, raw)
				return e
			})
		})
	}
	err := s.Fence(ctx, uid, spans, session.CaptureGap.Seconds(), commit)
	if errors.Is(err, queue.ErrErased) && !errors.Is(err, session.ErrPrivacyPending) && len(writes.created) == 0 {
		// A file can start in a purged part of an upload that has others.
		local.replay = true
		err = s.Fence(ctx, uid, nil, session.CaptureGap.Seconds(), commit)
	}
	if err != nil && len(writes.created) > 0 {
		// Do not race an upload that recovered one of our generations.
		cleanup, cancel := pg.Cleanup(ctx, 5*time.Second)
		defer cancel()
		remove := func(key session.IdempotencyKey) error {
			return s.Intake.Queue.Tenant(cleanup, uid, func(sc *queue.Scope) error {
				return objects.Delete(cleanup, sc.Admitting(), key, writes.created[key])
			})
		}
		var discardErr error
		if writes.retry {
			discardErr = s.DiscardRetry(cleanup, uid, writes.created, remove)
		} else {
			discardErr = s.Discard(cleanup, uid, b.ContentID, slices.Collect(maps.Keys(writes.created)), remove)
		}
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
	case errors.Is(err, session.ErrPrivacyPending):
		return api.Status{}, api.ErrUnavailable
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
	handle, err := s.receipt(ctx, a, b.ContentID, auth.epoch)
	if err != nil {
		return api.Status{}, err
	}
	if handle != "" {
		// The claim read held these barriers before this lookup.
		status, e := s.Receipts.Projection(ctx, a, handle)
		if e != nil || status.JobID != handle {
			return api.Status{}, api.ErrUnavailable
		}
		return s.retryMissing(ctx, a, b, raw, auth, status)
	}
	input, deadline, err := s.stageOriginal(ctx, a, b, raw, auth, decoded)
	if err != nil {
		return api.Status{}, err
	}
	details := session.UploadDetails{EngineEpoch: auth.epoch, ContentID: b.ContentID, Files: len(raw), Lane: b.Lane, AcceptBy: deadline}
	from := source(b.Files)
	meta, err := json.Marshal(session.Metadata{EngineEpoch: auth.epoch, PrivacyGeneration: auth.generation, Language: auth.language,
		Source: from, ClientDeviceID: b.Device, ClientPlatform: b.Platform, ConversationID: auth.target, Locked: b.Locked, Fresh: b.Lane == "fresh",
		V3: (from == "omi" || from == "phone") && s.AdmitsV3 != nil && s.AdmitsV3(ctx, a)})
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

// receipt finds the committed upload of this content. A purge of one part
// cancels it for new work, but the parts that are left still answer for it.
func (s *Store) receipt(ctx context.Context, a queue.Admitting, content string, epoch int64) (string, error) {
	if !s.replay {
		handle, err := s.Receipts.ExternalUpload(ctx, a, content, epoch)
		if !errors.Is(err, session.ErrDeleted) {
			return handle, err
		}
	}
	handle, err := s.Receipts.SurvivingUpload(ctx, a, content, epoch)
	if err == nil && handle == "" {
		return "", session.ErrDeleted
	}
	return handle, err
}

// claim runs the pre-staging fence under both SQL privacy and erasure
// barriers, so no original is staged against an earlier read. A first upload
// also decodes and enrolls here, and reads again before its epoch stages.
func (s *Store) claim(ctx context.Context, a queue.Admitting, b api.Batch, raw [][]byte) (authority, []session.Audio, error) {
	auth, err := s.admit(ctx, a, b)
	// The capture fence has refused this audio. Without Go's receipt it stays
	// refused: Python does not check purged times, so it must never get it.
	if s.replay && (err != nil || auth.epoch <= 0) {
		return authority{}, nil, session.ErrDeleted
	}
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
	SurvivingUpload(context.Context, queue.Admitting, string, int64) (string, error)
	Projection(context.Context, queue.Admitting, string) (api.Status, error)
}

// Originals records ownership of each newly created immutable generation.
type Originals interface {
	session.ObjectStore
	StageCreated(context.Context, queue.Admitting, session.IdempotencyKey, []byte) (session.ObjectRef, bool, error)
	// RetryReusable reports whether an already staged generation is at most maxAge
	// old at now, or under a hold, so that the bucket will not soon delete it.
	RetryReusable(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef, now time.Time, maxAge time.Duration) (bool, error)
}

type staging struct {
	retry bool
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
		id, err := s.receipt(ctx, a, content, auth.epoch)
		if err != nil || id == "" {
			return err
		}
		status, err = s.Receipts.Projection(ctx, a, id)
		if err != nil || status.JobID != id {
			return api.ErrUnavailable
		}
		_, err = s.recheck(ctx, a, b, auth)
		return err
	})
	if errors.Is(err, session.ErrPrivacyPending) {
		return api.Status{}, api.ErrUnavailable
	}
	if errors.Is(err, api.ErrPrivacyBlocked) || errors.Is(err, queue.ErrErased) || errors.Is(err, session.ErrDeleted) {
		return api.Status{}, api.ErrPrivacyBlocked
	}
	if err != nil {
		return api.Status{}, api.ErrUnavailable
	}
	return status, nil
}
