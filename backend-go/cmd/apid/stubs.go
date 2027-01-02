package main

import (
	"encoding/json"
	"io"
	"slices"
)

// stubWiring says which routes a provider that does nothing stands behind. Their answers can
// match Python's on every recorded case while users lose what the real provider would do.
type stubWiring struct {
	constructor string // the batch method that wires it
	unit        string
	stub        string
	routes      []RouteKey
}

// stubWirings lists every such provider the constructors wire. Remove an entry when its real
// provider is wired. TestStubWiringsMatchConstructors compares the list with the source.
func stubWirings() []stubWiring {
	return []stubWiring{
		// The channel policy is empty, so every channel reads as disabled.
		{"integrations", "integrations", "integrationsstore.Bind(nil)", []RouteKey{{"GET", "/v1/messaging/links"}}},
		{"phone", "phone-calls", "darkProviders", []RouteKey{
			{"POST", "/v1/phone/numbers/verify"}, {"POST", "/v1/phone/numbers/verify/check"},
			{"DELETE", "/v1/phone/numbers/{phone_number_id}"}, {"POST", "/v1/phone/token"}, {"POST", "/v1/phone/twiml"},
		}},
		{"review", "review", "reviewstore.NewSpaces(nil)", []RouteKey{{"GET", "/v1/spaces/{sid}/changes"}}},
		{"sessions", "authsession", "darkProviders", []RouteKey{
			{"GET", "/v1/auth/callback/google"}, {"POST", "/v1/auth/callback/apple"}, {"POST", "/v1/auth/token"},
		}},
		{"sessions", "authsession", "authsession.NoReferrals", []RouteKey{{"POST", "/v1/auth/token"}}},
		// Never admits the maintenance notice.
		{"telemetry", "telemetry", "telemetrystore.NoNotices", []RouteKey{{"GET", "/v1/announcements/pending"}}},
		// Counts the analytics event and sends nothing.
		{"telemetry", "telemetry", "telemetrystore.NewProductEvents(nil)", []RouteKey{{"POST", "/v1/mobile/feedback"}}},
		{"workstreams", "workstreams", "darkProviders", []RouteKey{{"PATCH", "/v1/workstreams/{workstream_id}"}}},
	}
}

// rowWithStubs is a dump row with the stubs behind its route. Every row has the field, so a reader
// can tell a route without stubs from a dump that does not report them.
type rowWithStubs struct {
	manifestRoute
	Stubs []string `json:"stubs"`
}

func (reg registry) dumpStubs(out io.Writer, mode SelectionMode, names []string, writes map[RouteKey]bool) error {
	routes, err := reg.routeRows(mode, names, writes)
	if err != nil {
		return err
	}
	rows := make([]rowWithStubs, len(routes))
	for i, route := range routes {
		rows[i] = rowWithStubs{manifestRoute: route, Stubs: []string{}}
		for _, w := range stubWirings() {
			if w.unit == route.Unit && slices.Contains(w.routes, RouteKey{route.Method, route.Path}) {
				rows[i].Stubs = append(rows[i].Stubs, w.stub)
			}
		}
	}
	return json.NewEncoder(out).Encode(rows)
}
