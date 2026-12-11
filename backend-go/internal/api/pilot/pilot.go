// Package pilot is the parity harness's fixture unit, not a port.
//
// It is the smallest Go draft of the Python v3 memories list and create routes
// (backend/routers/memories.py) that the parity runner can drive, and it exists to prove the
// harness: that a Go draft can score 1.00 against Python-recorded cases, and that a broken
// draft scores less. It covers what a small fixture can reproduce exactly:
//
//   - the account-deletion gate both routes sit behind;
//   - the platform and client-device registration the auth chain writes;
//   - the list route over historical rows (users/{uid}/memories), with its limit, offset,
//     device-scope and cursor validation, in the recorder's environment (no cursor secret);
//   - the create route's body validation.
//
// A create that persists commits an eleven-document canonical ledger transaction in Python
// and belongs to the memories port (unit U-07), which deletes this package when it lands.
// Every decision here is a pure function; internal/adapters/pilotstore does the I/O and
// cmd/parityd/unit_pilot.go is the HTTP glue.
package pilot

import (
	"encoding/json"
	"time"
)

// Reply is one HTTP response the unit decided on. Body is JSON.
type Reply struct {
	Status int
	Header map[string]string
	Body   []byte
}

// Memory is one stored historical memory row, as the list route returns it.
type Memory struct {
	ID            string
	UID           string
	Content       string
	Category      string
	Visibility    string
	Tags          []string
	ManuallyAdded bool
	Reviewed      bool
	Edited        bool
	Locked        bool
	UserReview    *bool
	CreatedAt     time.Time
	UpdatedAt     time.Time
}

// errorWire is FastAPI's error body.
type errorWire struct {
	Detail any `json:"detail"`
}

// refuse builds an error reply with FastAPI's {"detail": ...} body.
func refuse(status int, detail any) *Reply {
	body, err := json.Marshal(errorWire{Detail: detail})
	if err != nil {
		return &Reply{Status: 500, Body: []byte(`{"detail":"Internal Server Error"}`)}
	}
	return &Reply{Status: status, Body: body}
}

// outsideFixture is the reply for behaviour the fixture does not reproduce. No parity case
// expects it: a case that reaches it fails loudly instead of matching by accident.
func outsideFixture(what string) *Reply {
	return refuse(501, "pilot fixture: "+what+" belongs to the memories port")
}
