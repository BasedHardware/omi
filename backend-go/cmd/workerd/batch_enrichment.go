package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"log/slog"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncfinalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A funded resolver enables registration. Admission also needs a cohort.
// A configured gateway alone does not enable either one.
type batchProfile func(context.Context, queue.Guarded, finalization.Ref) (string, error)

func (p batchProfile) kinds() []queue.Kind {
	kinds := workerdKinds()
	if p != nil {
		kinds = append(kinds, finalization.BatchDeclaration())
	}
	return kinds
}

func (p batchProfile) bind(s *sessionRuntime, m finalizationRuntime, basisPoints int) map[string]queue.Handler {
	handlers := workerdHandlers(m.family)
	if p == nil || s == nil || m.gateway == nil || s.outbox.Tasks == nil || s.outbox.Tasks.Client == nil || s.writer.Docs == nil {
		return handlers
	}
	if handlers == nil {
		handlers = make(map[string]queue.Handler)
	}
	s.nativeSummary = &batchEnrichment{
		docs:    finalizationdocs.Store{Docs: s.writer.Docs, Clock: s.writer.Clock, Codec: s.writer.Codec},
		gateway: finalizationGateway{client: m.gateway}, outbox: s.outbox, resolve: p, basisPoints: basisPoints,
	}
	handlers[finalization.BatchSummaryKind] = finalization.BatchHandler{Delivery: s.nativeSummary}
	return handlers
}

// A separate admission binding keeps the deployed session runtime on Python.
// Redis and Firebase run between the fenced preflight and the claim. Only
// snapshot-local checks and prompt shaping may run inside the claim.
type batchEnrichment struct {
	docs         finalizationdocs.Store
	gateway      finalizationGateway
	outbox       batchfollow.SessionOutbox
	resolve      batchProfile
	basisPoints  int
	observeClaim func(bool, error)
}

func (b batchEnrichment) producer(enqueue func(queue.NewJob) (queue.Job, error)) batchfollow.SessionOutbox {
	out := b.outbox
	out.Admit = b.admit
	out.Submit = func(s session.Session, token string, version int64) error {
		wake := finalization.BatchWake{Session: s.ID, Revision: s.Revision, Token: token, Version: version}
		job, err := wake.Job(finalization.Ref{Owner: s.UID, ID: s.ConversationID})
		if err != nil {
			return err
		}
		existing, err := enqueue(job)
		if err != nil {
			return err
		}
		if existing.Kind != job.Kind || existing.Subject != job.Subject || existing.Tenant != job.Tenant || existing.Outcome != nil {
			return finalization.ErrInvalid
		}
		return nil
	}
	return out
}

// countTaskOutcome uses the event names of backend/config/action_item_counts.py.
func countTaskOutcome(o syncfinalization.TaskOutcome) {
	event := "action_item_extraction_changed"
	if o.Dropped() {
		event = "action_item_extraction_dropped"
	}
	slog.Info(event, "reason", string(o))
}

type batchTurn struct {
	snapshot finalization.Conversation
	revision conversations.Revision
	prompt   syncfinalization.TextNotes
	request  finalization.CompletionRequest
}

func (b batchEnrichment) prepare(claim finalization.Claim, source, user map[string]any, owner string, recovered bool) (batchTurn, string, error) {
	var turn batchTurn
	ref := claim.Intent.Ref
	// Only inline input is eligible in a transaction. Offloaded sources retain
	// their normal Python delivery and never start a remote read here.
	store := conversations.Store{Docs: b.docs.Docs, Codec: b.docs.Codec, Clock: b.docs.Clock}
	row, err := store.InlineSnapshot(conversations.Ref(ref), source)
	if errors.Is(err, conversations.ErrPointer) {
		return turn, "", finalizationdocs.ErrUnsupported
	}
	if err != nil {
		return turn, "", err
	}
	if row.HasPhotos || row.UntrustedCapture || row.RecordingLayer || row.Discarded || row.NoDerivedEffects || row.StartedAt.IsZero() {
		return turn, "", finalizationdocs.ErrUnsupported
	}
	prompt, err := mobileNotes(user, source, owner, row.Transcript)
	if err != nil {
		return turn, "", err
	}
	prompt.Ref, prompt.SyncRevision, prompt.Clock, prompt.StartedAt = ref, row.SyncContentRevision, b.docs.Clock, row.StartedAt
	prompt.EndedAt, prompt.Count = row.FinishedAt, countTaskOutcome
	if ended, ok := source["recorded_end"].(time.Time); ok {
		prompt.EndedAt = ended
	}
	if started, ok := source["recorded_start"].(time.Time); ok {
		prompt.RecordedStart = started
	}
	if zone, ok := source["capture_timezone"].(string); ok {
		prompt.CaptureTimezone = zone
	}
	snapshot := finalization.Conversation{JobID: claim.Intent.JobID, Revision: claim.Intent.Revision, SyncRevision: row.SyncContentRevision, Transcript: row.Transcript, AppPlatform: row.AppPlatform}
	structured, valid := source["structured"].(map[string]any)
	if !valid && source["structured"] != nil {
		return turn, "", finalizationdocs.ErrUnsupported
	}
	previous, valid := source["title_content_units"].(int64)
	if !valid && source["title_content_units"] != nil {
		return turn, "", finalizationdocs.ErrUnsupported
	}
	snapshot.SourceProjection, err = finalization.BatchTitle(row.Transcript, structured, previous)
	if err != nil {
		return turn, "", err
	}
	if recovered {
		return batchTurn{snapshot: snapshot, revision: row.Revision, prompt: prompt}, "", nil
	}
	plan, err := prompt.InlinePlan(snapshot)
	if err != nil {
		return turn, "", err
	}
	req, hash, err := finalization.BatchRequest(plan, row.AppPlatform)
	if err != nil {
		return turn, "", err
	}
	turn = batchTurn{snapshot: snapshot, revision: row.Revision, prompt: prompt, request: req}
	return turn, hash, nil
}

func (b batchEnrichment) DeliverBatchSummary(ctx context.Context, g queue.Guarded, claim finalization.Claim, wake finalization.BatchWake, created time.Time) error {
	if b.resolve == nil || b.gateway.client == nil || b.outbox.Tasks == nil {
		return finalization.ErrInvalid
	}
	var turn batchTurn
	lease, err := b.docs.ClaimBatchSummary(ctx, g, claim, wake, b.admit(claim.Intent.Ref.Owner),
		b.gateway.RecoverNotesV2, finalizationdocs.BatchResolve(b.resolve), func(source, user map[string]any, owner string, recovered bool) (string, error) {
			var hash string
			var prepareErr error
			turn, hash, prepareErr = b.prepare(claim, source, user, owner, recovered)
			return hash, prepareErr
		})
	if b.observeClaim != nil {
		b.observeClaim(lease.Recover, err)
	}
	if back, ok := errors.AsType[*finalizationdocs.SessionHandbackError](err); ok {
		ref := claim.Intent.Ref
		id := fmt.Sprintf("%x", sha256.Sum256([]byte(ref.Owner+"\x00"+ref.ID)))
		return b.outbox.SendSessionWake(ctx, g, id, wake.Token, back.Due, back.Generation)
	}
	if err != nil {
		return err
	}
	turn.request.NotesV2Key, turn.request.JobCreatedAt = lease.Operation, created
	text, err := b.complete(ctx, g, lease, turn.request, turn.prompt.ProfileName)
	if err != nil {
		return err
	}
	notes, output, err := finalization.BatchNotes(ctx, g, claim, turn.snapshot, turn.prompt, text)
	if err != nil {
		return err
	}
	f := finalizationDocuments{syncOnly: true, clock: b.docs.Clock, store: conversations.Store{Docs: b.docs.Docs, Codec: b.docs.Codec, Clock: b.docs.Clock}}
	patch, err := f.finalizationPatch(turn.snapshot, &notes, lease.InputHash, output)
	if err != nil {
		return err
	}
	d := b.outbox.Policy.Default
	effects := finalizationdocs.DeferredEffects{Language: turn.prompt.Language, Queue: d.Queue, Handler: d.Handler, Audience: d.Audience, InvokerSA: d.InvokerSA}
	hint, err := b.docs.CommitBatchSummary(ctx, g, lease, effects, func(tx *docstore.Tx, row map[string]any) error {
		return f.store.StageBatchNotes(tx, conversations.Ref(claim.Intent.Ref), turn.revision, row, patch, lease.Delivery.LeaseToken, lease.SourceVersion)
	})
	if err != nil {
		return err
	}
	return b.outbox.SendSessionWake(ctx, g, hint.DocumentID, hint.Token, hint.Due, 0)
}

func (b batchEnrichment) complete(ctx context.Context, g queue.Guarded, l finalizationdocs.BatchLease, req finalization.CompletionRequest, owner string) (string, error) {
	if l.RecoveredText != "" {
		return l.RecoveredText, nil
	}
	current, err := b.resolve(ctx, g, l.Delivery.Ref)
	if err != nil && !errors.Is(err, finalizationdocs.ErrUnsupported) {
		return "", err
	}
	if err != nil || current != owner {
		return "", finalization.ErrSourceChanged
	}
	if err := b.docs.CheckBatchPayment(ctx, g, l); err != nil {
		return "", err
	}
	return b.gateway.Complete(ctx, g, req)
}
