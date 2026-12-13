package rules_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

func TestPlanCloseCopiesWhatEachPeerSaidAndNamesTheEdgesOwnEndings(t *testing.T) {
	t.Parallel()
	closeWith := func(code uint16, reason string) rules.Side {
		return rules.Side{Act: rules.ActClose, Code: code, Reason: reason}
	}
	const unavailable = "Account deletion state unavailable; retry later"
	coded := rules.Peer{Ending: rules.EndedWithCode, Code: 1008, Reason: "Conversation was deleted"}
	cases := map[string]struct {
		event rules.Event
		want  rules.Plan
	}{
		"Python's normal close flushes before acknowledgment": {
			rules.Event{Cause: rules.CauseUpstreamClosed, Peer: rules.Peer{Ending: rules.EndedWithCode, Code: 1000}},
			rules.Plan{FlushFirst: true, Client: closeWith(1000, ""), Upstream: closeWith(1000, "")},
		},
		"Python's policy close is copied without flushing": {
			rules.Event{Cause: rules.CauseUpstreamClosed, Peer: coded}, rules.Plan{Client: closeWith(1008, "Conversation was deleted"), Upstream: closeWith(1008, "Conversation was deleted")},
		},
		"account deletion stops audio immediately": {
			rules.Event{Cause: rules.CauseUpstreamClosed, Peer: rules.Peer{Ending: rules.EndedWithCode, Code: 4005}},
			rules.Plan{Client: closeWith(4005, ""), Upstream: closeWith(4005, "")},
		},
		"an unavailable deletion check also stops audio": {
			rules.Event{Cause: rules.CauseUpstreamClosed, Peer: rules.Peer{Ending: rules.EndedWithCode, Code: 1013, Reason: unavailable}},
			rules.Plan{Client: closeWith(1013, unavailable), Upstream: closeWith(1013, unavailable)},
		},
		"an ordinary retry still flushes": {
			rules.Event{Cause: rules.CauseUpstreamClosed, Peer: rules.Peer{Ending: rules.EndedWithCode, Code: 1013}},
			rules.Plan{FlushFirst: true, Client: closeWith(1013, ""), Upstream: closeWith(1013, "")},
		},
		"Python's empty close stays empty": {
			rules.Event{Cause: rules.CauseUpstreamClosed, Peer: rules.Peer{Ending: rules.EndedEmpty}},
			rules.Plan{FlushFirst: true, Client: rules.Side{Act: rules.ActCloseEmpty}, Upstream: rules.Side{Act: rules.ActCloseEmpty}},
		},
		"Python's dropped connection drops the client": {
			rules.Event{Cause: rules.CauseUpstreamClosed, Peer: rules.Peer{Ending: rules.EndedDropped}},
			rules.Plan{FlushFirst: true, Client: rules.Side{Act: rules.ActDrop}, Upstream: rules.Side{Act: rules.ActDrop}},
		},
		"Python's handshake refusal is copied": {
			rules.Event{Cause: rules.CauseUpstreamRefused, Status: 403}, rules.Plan{Client: rules.Side{Act: rules.ActRefuse, Status: 403}},
		},
		"an unreachable Python is 1013 retry later": {
			rules.Event{Cause: rules.CauseUpstreamUnreachable}, rules.Plan{Client: closeWith(1013, "retry later")},
		},
		"the client's close is flushed then copied to Python": {
			rules.Event{Cause: rules.CauseClientClosed, Peer: rules.Peer{Ending: rules.EndedWithCode, Code: 1000, Reason: "bye"}},
			rules.Plan{FlushFirst: true, Client: closeWith(1000, "bye"), Upstream: closeWith(1000, "bye")},
		},
		"the client's dropped connection drops Python's after the flush": {
			rules.Event{Cause: rules.CauseClientClosed, Peer: rules.Peer{Ending: rules.EndedDropped}},
			rules.Plan{FlushFirst: true, Client: rules.Side{Act: rules.ActDrop}, Upstream: rules.Side{Act: rules.ActDrop}},
		},
		"a drain flushes and closes the client 1012 as uvicorn does": {
			rules.Event{Cause: rules.CauseDrain}, rules.Plan{FlushFirst: true, Client: closeWith(1012, ""), Upstream: closeWith(1001, "")},
		},
		"a frame LEP1 cannot carry closes the client 1009": {
			rules.Event{Cause: rules.CauseFrameTooLarge},
			rules.Plan{FlushFirst: true, Client: closeWith(1009, "frame too large"), Upstream: closeWith(1001, "")},
		},
		"an edge failure closes both sides 1011": {
			rules.Event{Cause: rules.CauseEdgeFault}, rules.Plan{Client: closeWith(1011, "edge error"), Upstream: closeWith(1011, "edge error")},
		},
	}
	causes := make(map[rules.Cause]bool)
	for name, c := range cases {
		if got := rules.PlanClose(c.event); got != c.want {
			t.Errorf("%s: %+v, want %+v", name, got, c.want)
		}
		causes[c.event.Cause] = true
	}
	for _, cause := range rules.Causes() {
		if !causes[cause] {
			t.Errorf("no case covers cause %d", cause)
		}
	}
}
