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
	Artifacts                        RecordArtifacts
	Waits                            WaitPolicy
	Docs                             *docstore.Store
	Clock                            clock.Clock
	Stage, ProtectedUID              string
	Enabled                          bool
	CheckRamp                        func(map[string]any, string, bool) error
	Enroll                           func(context.Context, docstore.Live, api.Batch) (int64, error)
	Handback                         func(context.Context, docstore.Live, int64) (bool, error)
	Standby, BackfillPaused, FairUse bool
	BackfillLimit, DailyLimit        time.Duration
	Exempt                           map[string]bool
	Metered, Unlimited               Speech
	Usage                            func(context.Context, apix.Call, time.Time) (Speech, error)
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
// worker admission and replay. The SQL manifest checks the decoded spans
// again in the commit transaction and rejects an epoch sealed mid-flight.
func (s *Store) Submit(ctx context.Context, c apix.Call, b api.Batch, p api.Admission, raw [][]byte) (api.Status, error) {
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
				status, e = local.commit(ctx, sc.Admitting(), b, p.Grant, raw)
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
	switch {
	case errors.Is(err, session.ErrDeleted), errors.Is(err, queue.ErrErased), errors.Is(err, api.ErrPrivacyBlocked):
		return api.Status{}, api.ErrPrivacyBlocked
	case errors.Is(err, api.ErrDecodeFailed):
		return api.Status{}, api.ErrDecodeFailed
	case err != nil:
		return api.Status{}, api.ErrUnavailable
	}
	return status, nil
}

func (s *Store) commit(ctx context.Context, a queue.Admitting, b api.Batch, g api.Grant, raw [][]byte) (api.Status, error) {
	auth, decoded, err := s.claim(ctx, a, b, g, raw)
	if err != nil {
		return api.Status{}, err
	}
	handle, err := s.Receipts.ExternalUpload(ctx, a, b.ContentID, auth.epoch)
	if err != nil {
		return api.Status{}, err
	}
	if handle != "" {
		status, e := s.Receipts.Projection(ctx, a, handle)
		if e != nil || status.JobID != handle {
			return api.Status{}, api.ErrUnavailable
		}
		if _, err = s.recheck(ctx, a, b, auth); err != nil {
			return api.Status{}, err
		}
		return status, nil
	}
	input, deadline, plan, err := s.stageOriginal(ctx, a, b, raw, auth, decoded)
	if err != nil {
		return api.Status{}, err
	}
	details := session.UploadDetails{EngineEpoch: auth.epoch, ContentID: b.ContentID, Files: len(raw), Lane: b.Lane, AcceptBy: deadline, Plan: plan}
	meta, err := json.Marshal(session.Metadata{EngineEpoch: auth.epoch, PrivacyGeneration: auth.generation, Language: auth.language,
		Source: source(b.Files), ClientDeviceID: b.Device, ConversationID: auth.target, Locked: b.Locked, Fresh: b.Lane == "fresh"})
	if err != nil {
		return api.Status{}, err
	}
	for i, chunk := range input {
		input[i].Metadata = meta
		details.Keys = append(details.Keys, session.Key(a.Tenant(), chunk.CaptureStart, sha256.Sum256(chunk.Bytes)))
	}
	receipt, err := s.Intake.AdmitScoped(ctx, a, input, details)
	if err != nil {
		return api.Status{}, err
	}
	if len(receipt.Chunks) == 0 || !api.SessionHandle(receipt.Handle) {
		return api.Status{}, api.ErrUnavailable
	}
	committed, err := s.Receipts.ExternalUpload(ctx, a, b.ContentID, auth.epoch)
	if err != nil || committed != receipt.Handle {
		return api.Status{}, api.ErrUnavailable
	}
	if _, err = s.recheck(ctx, a, b, auth); err != nil {
		return api.Status{}, err
	}
	return api.Status{JobID: committed, State: "queued", Poll: new(3000), Segments: len(input), Files: len(raw), Lane: b.Lane}, nil
}

// claim runs under both SQL privacy and erasure barriers. An established
// owner stages against its Preflight grant: the post-staging read under these
// barriers must then return the same epoch, generation and target before
// admission, or the new generation is discarded. A first upload still reads
// and enrolls here, so no original is staged before its epoch is visible.
func (s *Store) claim(ctx context.Context, a queue.Admitting, b api.Batch, g api.Grant, raw [][]byte) (authority, []session.Audio, error) {
	if auth, ok := granted(g, b); ok {
		return auth, nil, a.Err()
	}
	auth, err := s.authorize(ctx, a, b, nil)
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
	next, err := s.authorize(ctx, a, b, nil)
	if err != nil {
		return authority{}, err
	}
	if !next.same(auth) || a.Err() != nil {
		return authority{}, api.ErrUnavailable
	}
	return next, nil
}

func (s *Store) stageOriginal(ctx context.Context, a queue.Admitting, b api.Batch, raw [][]byte, auth authority, input []session.Audio) ([]session.Audio, time.Time, *session.PlanObservation, error) {
	key := session.OriginalKey(b.ContentID, auth.epoch)
	bundle := pack(b.Files, raw)
	ref, err := s.Intake.Objects.Stage(ctx, a, key, bundle)
	if err != nil || ref.Generation <= 0 || ref.URI == "" {
		return nil, time.Time{}, nil, api.ErrUnavailable
	}
	// A 412 is not evidence that an existing generation contains this WAL.
	stored, err := s.Intake.Objects.Open(ctx, a, key, ref)
	if err != nil || !bytes.Equal(stored, bundle) {
		return nil, time.Time{}, nil, api.ErrUnavailable
	}
	if input == nil {
		input, err = s.decode(ctx, b.Files, raw)
	}
	// Shift the whole decoded batch together so clock skew cannot stretch
	// an interval or change ordering. The content HMAC covers the raw names.
	var latest float64
	for _, chunk := range input {
		latest = max(latest, chunk.CaptureStart+chunk.Duration)
	}
	if skew := latest - float64(b.Received.UnixMicro())/1e6; skew > 0 {
		for i := range input {
			input[i].CaptureStart -= skew
		}
	}
	deadline := s.Clock.Now().Add(25 * time.Second)
	var next authority
	if err == nil {
		next, err = s.recheck(ctx, a, b, auth)
	}
	if err != nil {
		return nil, time.Time{}, nil, err
	}
	if !next.planOK {
		return nil, time.Time{}, nil, api.ErrUnavailable
	}
	return input, deadline, &next.plan, nil
}

// Receipts reads the worker's current owner-bound projection.
type Receipts interface {
	ExternalUpload(context.Context, queue.Admitting, string, int64) (string, error)
	Projection(context.Context, queue.Admitting, string) (api.Status, error)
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

// LookupUpload never claims an owner. Resolve only a live owner's exact
// committed content ID and recheck the same pin before releasing the handle.
func (s *Store) LookupUpload(ctx context.Context, c apix.Call, content string) (api.Status, error) {
	var status api.Status
	b := api.Batch{ContentID: content}
	err := s.Intake.Queue.Tenant(ctx, c.Tenant(), func(sc *queue.Scope) error {
		a := sc.Admitting()
		auth, err := s.authorize(ctx, a, b, nil)
		if err != nil || auth.epoch == 0 {
			return err
		}
		id, err := s.Receipts.ExternalUpload(ctx, a, content, auth.epoch)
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
	if errors.Is(err, api.ErrPrivacyBlocked) || errors.Is(err, queue.ErrErased) || errors.Is(err, session.ErrDeleted) {
		return api.Status{}, api.ErrPrivacyBlocked
	}
	if err != nil {
		return api.Status{}, api.ErrUnavailable
	}
	return status, nil
}
