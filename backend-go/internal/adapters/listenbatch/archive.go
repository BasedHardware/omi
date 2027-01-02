package listenbatch

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

const rate = 16000

var errCustody = errors.New("listenbatch: unconfirmed original audio")

type coordinate struct {
	Root    string `json:"capture_root"`
	Epoch   int64  `json:"clock_epoch"`
	Ordinal int64  `json:"source_frame"`
}

type frame struct {
	Sequence uint64      `json:"sequence"`
	Offset   int         `json:"byte_offset"`
	Bytes    int         `json:"bytes"`
	Start    float64     `json:"start"`
	Samples  int         `json:"samples"`
	Gap      bool        `json:"gap_before"`
	Digest   string      `json:"sha256"`
	Source   *coordinate `json:"source"`
}

// Only the immediately preceding claim can identify this exact payload.
// Unproved frames remain in the archive without release authority.
func source(claim []byte, size int) *coordinate {
	var c struct {
		Kind    string `json:"type"`
		Version int    `json:"version"`
		Size    int    `json:"byte_length"`
		Root    string `json:"capture_root"`
		Epoch   *int64 `json:"clock_epoch"`
		Ordinal *int64 `json:"source_frame"`
	}
	if len(claim) == 0 || json.Unmarshal(claim, &c) != nil || c.Kind != "capture_evidence_frame" || c.Version != 1 || c.Size != size ||
		!uuid.MatchString(c.Root) || c.Epoch == nil || c.Ordinal == nil || *c.Epoch < 0 || *c.Ordinal < 0 || *c.Ordinal >= 1<<53 || *c.Epoch >= 1<<53 {
		return nil
	}
	return &coordinate{c.Root, *c.Epoch, *c.Ordinal}
}

func digest(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

type pack struct {
	frames     []frame
	raw, pcm   []byte
	start, end float64
	mapped     bool
}

type archive struct {
	svc               *Service
	p                 *Producer
	root              string
	shared            bool
	active            pack
	last              time.Time
	next              float64
	accepted, samples uint64
	events            [][]byte
	relay             pusher
	// Generations this socket created that no deletion check has cleared yet,
	// by object key. A retry finds them already stored and can still erase them.
	uncommitted map[string]int64
}

func (a *archive) markFirst(ctx context.Context) error {
	if a.accepted == 0 && a.p.fresh() != nil {
		return a.p.received(ctx)
	}
	return nil
}

// Accept owns a bounded prefix. Do not split a packet or a source claim.
// The socket reader supplies monotonic arrival time independently of wall time.
func (a *archive) Accept(ctx context.Context, session listen.Session, in listen.BatchFrame) error {
	size := len(in.Raw)
	if size < 1 || size > 65535 {
		return errCustody
	}
	if in.Sequence != a.accepted || in.StartSample != a.samples || len(in.PCM)%2 != 0 {
		return errCustody
	}
	if err := a.markFirst(ctx); err != nil {
		return err
	}
	samples := len(in.PCM) / 2
	arrival := float64(in.RecvUnixNano) / 1e9
	start := arrival - float64(samples)/rate
	if a.next != 0 && (start-a.next <= 2 || in.Received.Sub(a.last) <= 2*time.Second) {
		start = a.next
	}
	w := &a.active
	if len(w.frames) != 0 && ((samples == 0) != (len(w.pcm) == 0) || start != a.next || int64(start/3600) != int64(w.start/3600) || len(w.raw)+4+len(in.Raw) > 16<<20) {
		if err := a.flush(ctx, session); err != nil {
			return err
		}
	}
	if len(w.frames) == 0 {
		w.start = start
	}
	f := frame{Sequence: in.Sequence, Offset: len(w.raw), Bytes: len(in.Raw) + 4, Start: start, Samples: samples, Digest: digest(in.Raw)}
	if samples > 0 {
		f.Source = source(in.Claim, len(in.Raw))
	}
	w.mapped = w.mapped || f.Source != nil
	w.raw = binary.LittleEndian.AppendUint32(w.raw, uint32(size))
	w.raw = append(w.raw, in.Raw...)
	w.pcm = append(w.pcm, in.PCM...)
	w.frames = append(w.frames, f)
	w.end = start + float64(samples)/rate
	a.last, a.next = in.Received, w.end
	a.accepted++
	a.samples += uint64(samples)
	if len(w.frames) >= 4096 || len(w.pcm) >= 15*rate*2 {
		return a.flush(ctx, session)
	}
	return nil
}

func (a *archive) Control(ctx context.Context, session listen.Session, data []byte) error {
	var c struct {
		Type string `json:"type"`
		End  string `json:"end_id"`
	}
	if !json.Valid(data) {
		return nil
	}
	if err := json.Unmarshal(data, &c); err != nil {
		return errCustody
	}
	switch c.Type {
	case "finalization_reason":
		return a.flush(ctx, session)
	case "end_checkpoint":
		if err := a.flush(ctx, session); err != nil {
			return err
		}
		if uuid.MatchString(c.End) && c.End[14] == '4' && strings.ContainsRune("89ab", rune(c.End[19])) {
			// A batch recording has no live vendor transcript to drain.
			status := row{"status": "unsupported", "conversation_id": a.p.binding.Conversation, "through_s": float64(a.samples) / rate, "segments": 0}
			payload, err := json.Marshal(status)
			if err != nil {
				return err
			}
			if _, err = a.svc.Redis.Do(ctx, "SET", "end_checkpoint:"+a.p.binding.Owner+":"+c.End, string(payload), "EX", "600", "NX"); err != nil {
				return err
			}
			return a.emit(row{"type": "end_checkpoint_ack", "end_id": c.End, "status": "unsupported"})
		}
	}
	return nil
}

func (a *archive) emit(event row) error {
	data, err := json.Marshal(event)
	if err == nil {
		a.events = append(a.events, data)
	}
	return err
}

// Events returns receipts in order. Each stays queued until Delivered.
func (a *archive) Events(listen.Session) [][]byte { return a.events }

// Delivered retires the oldest receipt after its send succeeded.
func (a *archive) Delivered(listen.Session) {
	if len(a.events) != 0 {
		a.events = a.events[1:]
	}
}

func (a *archive) flush(ctx context.Context, session listen.Session) error {
	w := a.active
	if len(w.frames) == 0 {
		return nil
	}
	storage, stopStorage := context.WithTimeout(ctx, 12*time.Second)
	receipt, err := a.commit(storage, session, w)
	stopStorage()
	if err != nil {
		return err
	}
	return a.settle(ctx, session, w, receipt)
}

// The pack is durable here. Retire it and queue its receipt before the relay,
// or the phone uploads the same audio again. Only account deletion keeps it out
// of the queue. The session checks the owner again before it sends the receipt.
func (a *archive) settle(ctx context.Context, session listen.Session, w pack, receipt row) error {
	a.active = pack{}
	if w.mapped {
		checked := a.p.Check(ctx, session, false)
		if errors.Is(checked, listen.ErrOwnerDeleting) {
			return checked
		}
		if err := a.emit(row{"type": "audio_custody", "capture_root": a.root, "channel": "0", "recording_session_id": a.p.binding.Recording,
			"client_session_id": a.p.binding.Origin, "frames": w.frames, "receipt": receipt}); err != nil {
			return err
		}
		if checked != nil {
			return checked
		}
	}
	if len(w.pcm) == 0 {
		return nil
	}
	return a.project(ctx, session, w)
}

// A failed projection is repaired from the debt that commit recorded.
func (a *archive) project(ctx context.Context, session listen.Session, w pack) error {
	projection, stop := context.WithTimeout(ctx, 4*time.Second)
	defer stop()
	if !a.relay.connected() {
		if err := a.relay.connect(projection, a.svc, a.p.binding); err != nil {
			return err
		}
		if err := a.p.Check(projection, session, false); err != nil {
			return err
		}
		if err := a.relay.bind(projection, a.p.binding); err != nil {
			return err
		}
	}
	return a.relay.forward(projection, w.start, w.pcm)
}

func (a *archive) Seal(ctx context.Context, session listen.Session) (listen.BatchSeal, error) {
	if err := a.flush(ctx, session); err != nil {
		return listen.BatchSeal{}, err
	}
	return listen.BatchSeal{ProducerToken: a.p.token, Frames: a.accepted, Samples: a.samples}, nil
}
func (a *archive) Abort(listen.Session) { a.relay.close() }
