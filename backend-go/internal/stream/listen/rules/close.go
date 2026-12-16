package rules

// Cause is why a session is ending.
type Cause uint8

const (
	// CauseUpstreamClosed means Python's side ended (Peer says how).
	CauseUpstreamClosed Cause = iota
	// CauseUpstreamRefused means Python answered the WebSocket handshake with an HTTP status.
	CauseUpstreamRefused
	// CauseUpstreamUnreachable means no answer from Python: refused, timed out, or TLS failed.
	CauseUpstreamUnreachable
	// CauseClientClosed means the client's side ended (Peer says how).
	CauseClientClosed
	// CauseDrain means the edge is shutting down.
	CauseDrain
	// CauseFrameTooLarge means a client binary message is longer than LEP1 can carry.
	CauseFrameTooLarge
	// CauseEdgeFault means the edge itself failed.
	CauseEdgeFault
)

// Causes lists every Cause.
func Causes() []Cause {
	return []Cause{
		CauseUpstreamClosed, CauseUpstreamRefused, CauseUpstreamUnreachable, CauseClientClosed, CauseDrain,
		CauseFrameTooLarge, CauseEdgeFault,
	}
}

// Ending is how a peer's side of a WebSocket ended.
type Ending uint8

const (
	// EndedWithCode is a close frame with a status code and a reason.
	EndedWithCode Ending = iota
	// EndedEmpty is a close frame with no status code.
	EndedEmpty
	// EndedDropped is a connection that ended without a close frame.
	EndedDropped
)

// Endings lists every Ending.
func Endings() []Ending { return []Ending{EndedWithCode, EndedEmpty, EndedDropped} }

// Peer is how the other side ended, for CauseUpstreamClosed and CauseClientClosed.
type Peer struct {
	Ending Ending
	Code   uint16
	Reason string
}

// Event is one ending. Status is Python's HTTP status for CauseUpstreamRefused.
type Event struct {
	Cause  Cause
	Peer   Peer
	Status int
}

// Act is what to do to one side.
type Act uint8

const (
	// ActNone leaves this side alone; it has already ended.
	ActNone Act = iota
	// ActClose sends a close frame with Code and Reason.
	ActClose
	// ActCloseEmpty sends a close frame with no status code.
	ActCloseEmpty
	// ActDrop ends the connection without a close frame, after any pending writes.
	ActDrop
	// ActRefuse answers the client's handshake with HTTP Status instead of accepting it.
	ActRefuse
)

// Acts lists every Act.
func Acts() []Act { return []Act{ActNone, ActClose, ActCloseEmpty, ActDrop, ActRefuse} }

// Side is the action for one side of the session.
type Side struct {
	Act    Act
	Code   uint16
	Reason string
	Status int
}

// Plan is how a session ends. With FlushFirst, the pending batch goes to Python before
// either side is closed.
type Plan struct {
	FlushFirst       bool
	Client, Upstream Side
}

// WebSocket close codes the edge sends of its own accord.
const (
	CodeGoingAway      uint16 = 1001
	CodeTooBig         uint16 = 1009
	CodeInternalError  uint16 = 1011
	CodeServiceRestart uint16 = 1012
	CodeTryAgainLater  uint16 = 1013
)

// PlanClose maps an ending to what each side is told. What one peer said is copied to the
// other exactly, so a client sees Python's close code and reason as if the edge were not
// there, and Python sees the client's. The edge never reconnects: when Python's side ends,
// the client's does too.
func PlanClose(e Event) Plan {
	switch e.Cause {
	case CauseUpstreamClosed:
		// Python's deletion watcher stops access even when the check itself fails.
		const policyViolation = 1008
		const accountDeletion = 4005 // WS_AUTH_CODE_ACCOUNT_DELETION in backend/utils/other/endpoints.py
		blocked := e.Peer.Code == policyViolation || e.Peer.Code == accountDeletion ||
			(e.Peer.Code == CodeTryAgainLater && e.Peer.Reason == "Account deletion state unavailable; retry later")
		return Plan{FlushFirst: !blocked, Client: copyPeer(e.Peer), Upstream: copyPeer(e.Peer)}
	case CauseUpstreamRefused:
		return Plan{Client: Side{Act: ActRefuse, Status: e.Status}}
	case CauseUpstreamUnreachable:
		return Plan{Client: closeWith(CodeTryAgainLater, "retry later")}
	case CauseClientClosed:
		return Plan{FlushFirst: true, Client: copyPeer(e.Peer), Upstream: copyPeer(e.Peer)}
	case CauseDrain:
		// uvicorn closes with 1012 and no reason when Python's own pod shuts down.
		return Plan{FlushFirst: true, Client: closeWith(CodeServiceRestart, ""), Upstream: closeWith(CodeGoingAway, "")}
	case CauseFrameTooLarge:
		return Plan{
			FlushFirst: true, Client: closeWith(CodeTooBig, "frame too large"), Upstream: closeWith(CodeGoingAway, ""),
		}
	case CauseEdgeFault:
		return Plan{Client: closeWith(CodeInternalError, "edge error"), Upstream: closeWith(CodeInternalError, "edge error")}
	}
	return Plan{Client: closeWith(CodeInternalError, "edge error"), Upstream: closeWith(CodeInternalError, "edge error")}
}

func copyPeer(p Peer) Side {
	switch p.Ending {
	case EndedWithCode:
		return closeWith(p.Code, p.Reason)
	case EndedEmpty:
		return Side{Act: ActCloseEmpty}
	case EndedDropped:
		return Side{Act: ActDrop}
	}
	return Side{Act: ActDrop}
}

func closeWith(code uint16, reason string) Side {
	return Side{Act: ActClose, Code: code, Reason: reason}
}
