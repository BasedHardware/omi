package batchstub

import (
	"context"
	"errors"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type Replay struct {
	caseData    Case
	queue       *queue.Store
	service     *batchunit.Service
	ports       *legacyPorts
	recognizer  recognizer
	now         time.Time
	maxSeconds  int
	maxAttempts int
	clock       clock.Clock

	stream   stream
	funding  map[string]funding
	pieces   map[string]piece
	admitted map[string]binding
	finished map[string]bool
	erased   map[string]bool
	paused   map[string]bool
	pending  map[string]queue.Leased
}

type binding struct {
	id, owner, job string
	units          []piece
}

func New(c Case, rawTimeline []byte, sha string, store *queue.Store, clk clock.Clock) (*Replay, error) {
	flags, err := c.flags()
	if err != nil {
		return nil, err
	}
	reader, err := newRecognizer(c.Replay, rawTimeline)
	if err != nil {
		return nil, err
	}
	rawPolicy, err := batchcompare.CanonicalJSON(c.Policy)
	if err != nil {
		return nil, err
	}
	r := &Replay{
		caseData: c, queue: store, now: c.Clock.Epoch, maxSeconds: flags.Flags.MaxUnitSeconds, maxAttempts: flags.Flags.MaxAttempts, recognizer: reader, clock: clk,
		funding: map[string]funding{}, pieces: map[string]piece{}, admitted: map[string]binding{},
		finished: map[string]bool{}, erased: map[string]bool{}, paused: map[string]bool{}, pending: map[string]queue.Leased{},
		stream: stream{seq: map[[3]string]uint64{}, envelope: batchcompare.Envelope{
			Side: "go", Emitter: "go-batchunit", Route: "go-all", ImplSHA: sha,
			Case: c.Name, PolicyDigest: digest(rawPolicy),
		}},
	}
	for _, o := range c.Owners {
		if !strings.HasPrefix(o.ID, "replay-") || o.Ref == "" || o.Generation < 1 {
			return nil, errInput
		}
		r.funding[o.ID] = o.Funding
	}
	r.ports = &legacyPorts{replay: r, provider: map[string]recognition{}}
	r.service = &batchunit.Service{
		Queue: store, Accounts: r.ports, Speech: r.ports, Results: r.ports, Observer: r.ports,
		Keys: func(_, sid string) string { return sid },
	}
	return r, nil
}

func (c Case) Timeline() string { return c.Replay.Timeline }

func (r *Replay) Step(ctx context.Context, step Step, index int) error {
	if step.Do == "advance" || step.Do == "upload" && step.At != "" {
		offset, err := relative(step.At)
		if err != nil || r.caseData.Clock.Epoch.Add(offset).Before(r.now) {
			return errInput
		}
		r.now = r.caseData.Clock.Epoch.Add(offset)
	}
	switch step.Do {
	case "advance":
		return nil
	case "upload":
		return r.admit(ctx, step.Upload)
	case "drain":
		return r.drain(ctx)
	case "pump", "pause", "resume":
		return r.pump(ctx, step)
	case "privacy", "entitlement":
		return r.ownerStep(ctx, step)
	case "checkpoint":
		r.checkpoint(index)
		return nil
	default:
		return errInput
	}
}

func (r *Replay) Count() int             { return len(r.stream.records) }
func (r *Replay) JSONL() ([]byte, error) { return r.stream.jsonl() }

func (r *Replay) owner(ref string) (owner, error) {
	for _, candidate := range r.caseData.Owners {
		if candidate.Ref == ref {
			return candidate, nil
		}
	}
	return owner{}, errInput
}

func (r *Replay) ownerStep(ctx context.Context, step Step) error {
	o, err := r.owner(step.Owner)
	if err != nil {
		return err
	}
	if step.Do == "privacy" {
		if step.Op != "purge" {
			return errInput
		}
		if eraseErr := r.queue.EraseQueue(ctx, o.ID); eraseErr != nil {
			return eraseErr
		}
		r.erased[o.ID] = true
		r.stream.emit(decision{owner: o.ID, id: o.ID, kind: "owner", boundary: "purge", disposition: "purged",
			shared: map[string]any{"generation": o.Generation + 1, "scope": "owner"}}, r.now)
		return nil
	}
	f := r.funding[o.ID]
	if step.Generation <= f.Generation {
		return nil
	}
	err = r.queue.Tenant(ctx, o.ID, func(sc *queue.Scope) error {
		return sc.ObserveEntitlement(ctx, queue.EntitlementSnapshot{Generation: step.Generation, Exhausted: step.Exhausted})
	})
	if err == nil {
		f.Generation, f.Exhausted = step.Generation, step.Exhausted
		r.funding[o.ID] = f
	}
	return err
}

func (r *Replay) pump(ctx context.Context, step Step) error {
	if step.Who == "" {
		return errInput
	}
	switch step.Do {
	case "pause":
		if step.At != "before_provider_submit" || r.paused[step.Who] {
			return errInput
		}
		r.paused[step.Who] = true
	case "pump":
		if !r.paused[step.Who] {
			return r.drain(ctx)
		}
		if _, pending := r.pending[step.Who]; pending {
			return errInput
		}
		jobs, err := r.queue.LeaseExternal(ctx, []string{batchunit.Kind}, 1)
		if err != nil {
			return err
		}
		if len(jobs) != 0 {
			r.pending[step.Who] = jobs[0]
			r.lease(jobs[0].Job)
		}
	case "resume":
		if !r.paused[step.Who] {
			return errInput
		}
		if job, pending := r.pending[step.Who]; pending {
			if !r.erased[job.Tenant] {
				return errInput
			}
			o, err := r.ownerForID(job.Tenant)
			if err != nil {
				return err
			}
			event := r.pieces[job.Subject].decision("privacy_refusal", "refused")
			event.shared = map[string]any{"generation": o.Generation, "scope": "owner"}
			r.stream.emit(event, r.now)
			delete(r.pending, step.Who)
		}
		delete(r.paused, step.Who)
	}
	return nil
}

func (r *Replay) ownerForID(id string) (owner, error) {
	for _, o := range r.caseData.Owners {
		if o.ID == id {
			return o, nil
		}
	}
	return owner{}, errInput
}

func (r *Replay) checkpoint(index int) {
	for _, upload := range r.caseData.Uploads {
		b, ok := r.admitted[upload.Ref]
		if !ok {
			continue
		}
		status, poll := "processing", "retry"
		job := map[string]any{"job": b.job}
		switch {
		case r.erased[b.owner]:
			status, poll, job = "erased", "terminal", nil
		case r.funding[b.owner].Exhausted && !r.funding[b.owner].OwnKey:
			status = "held"
		}
		r.stream.emit(decision{
			owner: b.owner, id: b.id, kind: "upload", boundary: "status_view", disposition: status, issued: job,
			shared: map[string]any{"status": status, "poll_class": poll, "checkpoint": strconv.Itoa(index)},
		}, r.now)
	}
}

func (r *Replay) drain(ctx context.Context) error {
	if len(r.pending) > 0 {
		return errInput
	}
	report := make(chan error, 1)
	w, err := queue.Start(ctx, r.queue, map[string]queue.Handler{batchunit.Kind: legacyWorker{r}}, func(err error) {
		select {
		case report <- err:
		default:
		}
	})
	if err != nil {
		return err
	}
	err = r.awaitCompute(ctx, report)
	w.Stop()
	if err != nil {
		return err
	}
	return r.readCompletions(ctx)
}

type legacyWorker struct{ replay *Replay }

func (w legacyWorker) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	w.replay.lease(run.Job())
	return w.replay.service.Work(ctx, run)
}

func (w legacyWorker) Exhausted(ctx context.Context, run *queue.Reconcile) queue.Resolution {
	return w.replay.service.Exhausted(ctx, run)
}

func (r *Replay) lease(job queue.Job) {
	event := r.pieces[job.Subject].decision("lease", "leased")
	event.issued = map[string]any{"lease": job.Token}
	event.shared = map[string]any{"attempt": job.Attempts}
	r.stream.emit(event, r.now)
}

func (r *Replay) runnable(b binding) bool {
	f := r.funding[b.owner]
	return !r.erased[b.owner] && (!f.Exhausted || f.OwnKey)
}

func (r *Replay) awaitCompute(ctx context.Context, report <-chan error) error {
	for {
		done, err := r.computeSettled(ctx)
		if err != nil {
			return err
		}
		select {
		case err := <-report:
			return err
		default:
		}
		if done {
			return nil
		}
		select {
		case err := <-report:
			return err
		case <-ctx.Done():
			return context.Cause(ctx)
		case <-r.clock.After(10 * time.Millisecond):
		}
	}
}

func (r *Replay) computeSettled(ctx context.Context) (bool, error) {
	for _, b := range r.admitted {
		if !r.runnable(b) {
			continue
		}
		for _, p := range b.units {
			job, err := r.queue.Get(ctx, p.id)
			if err != nil || job.Outcome == nil {
				return false, err
			}
		}
	}
	return true, nil
}

func (r *Replay) readCompletions(ctx context.Context) error {
	for _, u := range r.caseData.Uploads {
		b, ok := r.admitted[u.Ref]
		if !ok || !r.runnable(b) {
			continue
		}
		for _, p := range b.units {
			if r.finished[p.id] {
				continue
			}
			job, err := r.queue.Get(ctx, p.id)
			if err != nil {
				return err
			}
			receipt, ok := batchunit.Stored(job.Checkpoint)
			if !ok {
				return errors.New("legacy compute settled without a result receipt")
			}
			event := p.decision("complete", "result_ready")
			result := r.ports.provider[receipt.Operation]
			outcome := "success"
			if len(result.words) == 0 {
				outcome = "silence"
			}
			event.shared = map[string]any{"outcome": outcome, "language_receipt_present": result.language != ""}
			event.issued = map[string]any{"lease": job.Token, "result": receipt.Result}
			r.stream.emit(event, r.now)
			r.finished[p.id] = true
		}
	}
	return nil
}
