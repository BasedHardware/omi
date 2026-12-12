package speakerstail

import (
	"context"
	"errors"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Transport bounds and names shared by the HTTP and socket contracts.
const (
	MaxEnvelope    = (1<<20)*4/3 + 32768
	SocketProtocol = "omi.pendant.journal.v1"
	SocketIdle     = 90 * time.Second
	Upload         = "upload"
	Socket         = "socket"
)

// Custody errors map to distinct journal responses.
var (
	ErrHeld     = errors.New("journal held")
	ErrConflict = errors.New("page conflict")
	ErrInvalid  = errors.New("invalid original")
)

// Journal must reauthorize the owner and generation on every operation.
// Dispatch returns only committed states. A transport close has no corresponding call.
type Journal interface {
	Limit(context.Context, apix.Call) (int, error)
	Discover(context.Context, apix.Call, *Source) (Capability, error)
	Dispatch(context.Context, apix.Call, Envelope) ([]string, error)
}

// Envelope carries a validated offer, put or terminal ordinal.
type Envelope struct {
	Source
	Transport, Operation, Manifest string
	Generation                     int64
	End                            *int64
	Leaves                         []Leaf
}

// Leaf identifies a sparse range of mono Opus frames.
type Leaf struct {
	Start  int64  `json:"start"`
	Count  int    `json:"count"`
	SHA256 string `json:"sha256"`
	Body   []byte `json:"-"`
}

// Receipt reports custody state without granting release.
type Receipt struct {
	Source
	Version    int         `json:"version"`
	Generation int64       `json:"generation"`
	End        *int64      `json:"end,omitempty"`
	Manifest   string      `json:"manifest,omitempty"`
	Leaves     []LeafState `json:"leaves,omitempty"`
}

// LeafState pairs an offered extent with its placement.
type LeafState struct {
	Leaf
	State string `json:"state"`
}

// JournalStatus is the versioned upload error format.
type JournalStatus struct {
	Version int    `json:"version"`
	Status  string `json:"status"`
}

func journalPolicy(effect apix.Effect, n int64) apix.Policy {
	p := policy(effect, n)
	p.DataDomain = apix.DomainSyncAudio
	p.RateLimit = apix.RateLimit{Name: "pendant_journal:v1", Subject: apix.SubjectCustom, Max: 240, Window: time.Minute, Outage: apix.OutageRefuse}
	return p
}

func discover(apix.Input) (*Source, *apix.Error) { return nil, nil }

func register(in apix.Input) (*Source, *apix.Error) {
	var r struct {
		Source
		Version int `json:"version"`
	}
	if err := body(in.Body, &r, true); err != nil {
		return nil, err
	}
	if r.Version != 1 || !validSource(r.Source) || !exact(in.Body, "version", "device", "epoch") {
		return nil, invalid("body")
	}
	return &r.Source, nil
}

func (p Ports) capability(ctx context.Context, c apix.Call, s *Source) (Capability, error) {
	retry, err := p.Journal.Limit(ctx, c)
	if err != nil {
		return Capability{}, journalError(503, "journal_unavailable")
	}
	if retry > 0 {
		e := journalError(429, "journal_capacity")
		e.Header = map[string]string{"Retry-After": strconv.Itoa(retry)}
		return Capability{}, e
	}
	v, err := p.Journal.Discover(ctx, c, s)
	if errors.Is(err, ErrHeld) {
		return Capability{}, journalError(403, "journal_unavailable")
	}
	if err != nil {
		return Capability{}, journalError(503, "journal_unavailable")
	}
	v.Owner = c.Tenant()
	v.Version = 1
	v.Release = false
	if s != nil {
		v.Device = s.Device
		v.Epoch = s.Epoch
	}
	return v, nil
}

func journalError(code int, msg string) *apix.Error {
	return &apix.Error{Status: code, Reason: "journal_refused", Detail: msg}
}

func journalStatus(code int, status string) apix.Output {
	return apix.Output{Status: code, Body: JournalStatus{1, status}, Reason: "journal_refused", Header: map[string]string{"Cache-Control": "no-store"}}
}

func (p Ports) upload(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	if len(in.Body) > MaxEnvelope {
		return journalStatus(413, "too_large"), nil
	}
	retry, err := p.Journal.Limit(ctx, c)
	if err != nil {
		return retryOutput()
	}
	if retry > 0 {
		out := journalStatus(429, "retry")
		out.Header["Retry-After"] = strconv.Itoa(retry)
		return out, nil
	}
	req, ok := ParseEnvelope(in.Body, Upload)
	if !ok {
		return journalStatus(422, "invalid"), nil
	}
	states, err := p.Journal.Dispatch(ctx, c, req)
	switch {
	case errors.Is(err, ErrHeld):
		return journalStatus(409, "held"), nil
	case errors.Is(err, ErrConflict):
		return journalStatus(409, "conflict"), nil
	case errors.Is(err, ErrInvalid):
		return journalStatus(422, "invalid"), nil
	case err != nil || len(states) != len(req.Leaves):
		return retryOutput()
	}
	reply := Receipt{Source: req.Source, Version: 1, Generation: req.Generation, End: req.End, Manifest: req.Manifest}
	for i, leaf := range req.Leaves {
		leaf.Body = nil
		reply.Leaves = append(reply.Leaves, LeafState{leaf, states[i]})
	}
	return apix.Output{Body: reply, Header: map[string]string{"Cache-Control": "no-store"}}, nil
}

func retryOutput() (apix.Output, error) { return journalStatus(503, "retry"), nil }
