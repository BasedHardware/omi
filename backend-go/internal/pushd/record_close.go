package pushd

// RecordCloseAckFrame advertises abort-to-legacy after any timeline acknowledgement.
func RecordCloseAckFrame() []byte {
	return frame(204, `{"type": "record_close_ack", "version": 3, "abort_to_legacy": true}`)
}

const maxCloses = 128

type closeRequest struct {
	id           string
	base, target int64
	terminal     ClosePhase
	retired      bool
}

// CloseState belongs to the receive loop. The wire watermark counts bytes
// before timeline reconciliation, including overlapping runs.
type CloseState struct {
	received map[string]int64
	requests map[string]*closeRequest
	recent   map[ClosePhase][]string
}

// NewCloseState starts a negotiated socket with no outstanding reservations.
func NewCloseState() *CloseState {
	return &CloseState{received: map[string]int64{}, requests: map[string]*closeRequest{}, recent: make(map[ClosePhase][]string)}
}

// Audio rejects runs after a committed or aborted boundary.
func (s *CloseState) Audio(cid string, size int) bool {
	if cid == "" {
		return true
	}
	if s.Terminal(cid) {
		return false
	}
	if _, ok := s.received[cid]; ok || len(s.received) < maxCloses {
		s.received[cid] += int64(size)
	}
	return true
}

// Terminal includes retired requests still in the reply cache.
func (s *CloseState) Terminal(cid string) bool {
	r := s.requests[cid]
	return r != nil && r.terminal != ""
}

// Prepared identifies reservations that must survive disconnect.
func (s *CloseState) Prepared(cid string) bool {
	r := s.requests[cid]
	return r != nil && r.terminal == ""
}

// Prepare reserves the current byte count across retries of one request.
func (s *CloseState) Prepare(p Process, closing []string) (string, int64) {
	cid := p.ConversationID
	if r := s.requests[cid]; r != nil {
		if r.terminal == CloseAbort {
			return "unknown", 0
		}
		if r.id != p.RequestID {
			return "conflict", 0
		}
		return "prepared", r.base
	}
	if _, ok := s.received[cid]; !ok && len(s.received) >= maxCloses {
		return "capacity", 0
	}
	active := map[string]bool{cid: true}
	for id, r := range s.requests {
		if !r.retired {
			active[id] = true
		}
	}
	for _, id := range closing {
		active[id] = true
	}
	if len(active) > maxCloses {
		return "capacity", 0
	}
	base := s.received[cid]
	s.received[cid] = base
	s.requests[cid] = &closeRequest{id: p.RequestID, base: base}
	return "prepared", base
}

// Validate leaves the reservation in place until custody has flushed the tail.
func (s *CloseState) Validate(p Process) string {
	abort := p.Phase == CloseAbort
	if abort && !p.SourceTailDurable {
		return "tail_not_durable"
	}
	r := s.requests[p.ConversationID]
	if r == nil || r.id != p.RequestID {
		return "unknown"
	}
	if r.terminal == CloseAbort && !abort {
		return "unknown"
	}
	if r.retired && r.terminal == CloseAbort && p.Watermark != r.target {
		return "unknown"
	}
	return r.validate(p, s.received[p.ConversationID])
}
func (r *closeRequest) validate(p Process, received int64) string {
	abort := p.Phase == CloseAbort
	if r.terminal != "" {
		if p.Watermark != r.target {
			return "invalid_watermark"
		}
		if r.terminal == CloseCommit && abort {
			return "committed"
		}
	} else {

		if p.Watermark < r.base || p.Watermark < received {
			return "invalid_watermark"
		}
		if p.Watermark > received {
			return "watermark_pending"
		}
	}
	if abort {
		return "aborted"
	}
	return "accepted"
}

// Accept records the winning terminal choice after a validated tail flush.
func (s *CloseState) Accept(p Process) {
	r := s.requests[p.ConversationID]
	r.terminal, r.target = p.Phase, p.Watermark
}

// Retire preserves separate replay histories for commit and abort.
func (s *CloseState) Retire(cid string) {
	r := s.requests[cid]
	if r == nil || r.retired || r.terminal == "" {
		return
	}
	r.retired = true
	delete(s.received, cid)
	ids := s.recent[r.terminal]
	ids = append(ids, cid)
	if len(ids) > maxCloses {
		delete(s.requests, ids[0])
		ids = ids[1:]
	}
	s.recent[r.terminal] = ids
}
