package batchstub

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
)

func (r *Replay) upload(ref string) (upload, audio, error) {
	for _, u := range r.caseData.Uploads {
		if u.Ref != ref || u.Mode != "sync_v2" || len(u.Audio) != 1 {
			continue
		}
		for _, a := range r.caseData.Audio {
			if a.Ref == u.Audio[0] {
				return u, a, nil
			}
		}
	}
	return upload{}, audio{}, errInput
}

func (r *Replay) admit(ctx context.Context, ref string) error {
	u, a, err := r.upload(ref)
	if err != nil {
		return err
	}
	o, err := r.owner(u.Owner)
	if err != nil {
		return err
	}
	identity, err := batchcompare.CanonicalJSON([]string{o.ID, ref, a.Digest})
	if err != nil {
		return err
	}
	content := digest(identity)
	if r.erased[o.ID] {
		r.stream.emit(decision{owner: o.ID, id: o.ID, kind: "owner", boundary: "privacy_refusal", disposition: "refused",
			shared: map[string]any{"generation": o.Generation, "scope": "owner"}}, r.now)
		return nil
	}
	capture, err := relative(u.Capture)
	if err != nil {
		return err
	}
	units, err := split(r.caseData.Clock.Epoch.Add(capture), u, o.ID, a, content, r.maxSeconds)
	if err != nil {
		return err
	}
	result := decision{owner: o.ID, id: content, kind: "upload", boundary: "intake", disposition: "accepted",
		shared: map[string]any{"sibling_count": len(units), "ledger_outcome": "bound"}}
	f := r.funding[o.ID]
	if f.Exhausted && !f.OwnKey && f.Generation == 0 {
		result.disposition, result.shared = "retry_503", nil
		r.stream.emit(result, r.now)
		return nil
	}
	if b, ok := r.admitted[ref]; ok {
		result.disposition = "cache_hit"
		result.shared["ledger_outcome"] = "reused"
		result.issued = map[string]any{"job": b.job}
		r.stream.emit(result, r.now)
		return nil
	}
	return r.admitUnits(ctx, o, ref, units, result)
}

func (r *Replay) admitUnits(ctx context.Context, o owner, ref string, units []piece, intake decision) error {
	f := r.funding[o.ID]
	route := batchunit.Parakeet
	disposition := "enqueued"
	if f.OwnKey {
		route = batchunit.Provider
	} else if f.Exhausted {
		disposition = "held_unfunded"
	}
	b := binding{id: intake.id, owner: o.ID, units: units}
	deadline := r.clock.Now().Add(45 * 24 * time.Hour)
	for _, p := range units {
		job, err := r.service.Admit(ctx, o.ID, batchunit.Unit{
			ID: p.id, Source: batchunit.Source{Ref: "sim://audio/" + p.id}, OrderAt: p.capture, Route: route,
			BYOK: f.OwnKey, CustodyDeadline: deadline, AudioDuration: time.Duration((p.end() - p.start()) * float64(time.Second)),
		})
		if err != nil {
			return err
		}
		if b.job == "" {
			b.job = job.Key
		}
		r.pieces[p.id] = p
		event := p.decision("admission", disposition)
		event.issued = map[string]any{"job": b.job}
		event.shared = map[string]any{"priority": "fresh", "route": string(route), "own_key": f.OwnKey,
			"privacy_generation": o.Generation, "duration": seconds(p.end() - p.start())}
		r.stream.emit(event, r.now)
	}
	r.admitted[ref] = b
	intake.issued = map[string]any{"job": b.job}
	r.stream.emit(intake, r.now)
	return nil
}
