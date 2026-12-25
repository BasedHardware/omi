package phonecallstore

import (
	"context"
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The pending row's fields. Python writes and reads uid, phone_number_hash and created_at.
// The other three are this adapter's: Python ignores them, and a row carrying claimant
// without uid is not a claim to either runtime.
const (
	fieldUID       = "uid"
	fieldHash      = "phone_number_hash"
	fieldCreatedAt = "created_at"
	fieldClaimant  = "claimant"
	fieldOperation = "operation"
	fieldResult    = "result"
)

// resultWire is the accepted call's answer as it is sealed into the row.
type resultWire struct {
	VerificationSID string `json:"verification_sid"`
	ValidationCode  string `json:"validation_code"`
}

// readClaim reads a pending row. created_at is an ISO-8601 string as Python writes it; a
// stored timestamp is read too, because Python's reader accepts one.
func readClaim(tx *docstore.Tx, ref docstore.Ref) (rules.Claim, map[string]any, error) {
	var fields map[string]any
	exists, err := tx.Get(ref, &fields)
	if err != nil || !exists {
		return rules.Claim{}, nil, err
	}
	claim := rules.Claim{Exists: true, UID: text(fields[fieldUID]), Claimant: text(fields[fieldClaimant]),
		Operation: text(fields[fieldOperation]), HasResult: text(fields[fieldResult]) != ""}
	switch created := fields[fieldCreatedAt].(type) {
	case string:
		claim.Created, claim.Dated = rules.ParseISOTime(created)
	case time.Time:
		claim.Created, claim.Dated = created, true
	}
	return claim, fields, nil
}

// Begin decides a verify request inside one transaction and, on rules.Start, writes the
// request's intent before the caller places the call.
func (s *Store) Begin(ctx context.Context, call apix.Call, phone, operation string, now time.Time) (phonecalls.Beginning, error) {
	owner := call.Tenant()
	pending, refErr := pendingRef(phone)
	if refErr != nil {
		return phonecalls.Beginning{}, refErr
	}
	var begun phonecalls.Beginning
	err := s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		begun = phonecalls.Beginning{}
		records, err := scan(tx, owner)
		if err != nil {
			return err
		}
		if _, found := rules.Find(rowsOf(records), phone, hashOf(phone)); found {
			begun.Already = true
			return nil
		}
		claim, fields, err := readClaim(tx, pending)
		if err != nil {
			return err
		}
		begun.Decision = rules.Begin(claim, owner, operation, now)
		switch begun.Decision {
		case rules.Start:
			return tx.Set(pending, map[string]any{fieldClaimant: owner, fieldHash: hashOf(phone),
				fieldCreatedAt: rules.ISOTime(now), fieldOperation: operation})
		case rules.Replay:
			result, readable := s.openResult(owner, phone, text(fields[fieldResult]))
			if !readable {
				// A recorded answer that does not open cannot be replayed, and the call
				// it belongs to was placed: hold, never pay again.
				begun.Decision = rules.Held
			}
			begun.Result = result
		case rules.Held:
		}
		return nil
	})
	return begun, err
}

func (s *Store) openResult(owner, phone, sealed string) (phonecalls.Validation, bool) {
	plain, err := s.codec.Open(owner, sealed)
	if err != nil {
		return phonecalls.Validation{}, false
	}
	var wire resultWire
	if json.Unmarshal(plain, &wire) != nil || wire.VerificationSID == "" || wire.ValidationCode == "" {
		return phonecalls.Validation{}, false
	}
	return phonecalls.Validation{VerificationSID: wire.VerificationSID, PhoneNumber: phone,
		ValidationCode: wire.ValidationCode}, true
}

// Placed records that Twilio accepted the operation's call: the row gains uid, which makes
// it a claim, and the answer, sealed for the owner.
func (s *Store) Placed(ctx context.Context, call apix.Call, phone, operation string, result phonecalls.Validation) error {
	owner := call.Tenant()
	pending, err := pendingRef(phone)
	if err != nil {
		return err
	}
	plain, err := json.Marshal(resultWire{VerificationSID: result.VerificationSID, ValidationCode: result.ValidationCode})
	if err != nil {
		return err
	}
	return s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		claim, _, err := readClaim(tx, pending)
		if err != nil || !rules.Owns(claim, owner, operation) {
			return err
		}
		sealed, err := s.codec.Seal(owner, plain)
		if err != nil {
			return err
		}
		return tx.Update(pending, map[string]any{fieldUID: owner, fieldResult: sealed})
	})
}

// Withdraw deletes the operation's intent.
func (s *Store) Withdraw(ctx context.Context, call apix.Call, phone, operation string) error {
	owner := call.Tenant()
	pending, err := pendingRef(phone)
	if err != nil {
		return err
	}
	return s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		claim, _, err := readClaim(tx, pending)
		if err != nil || !rules.Owns(claim, owner, operation) {
			return err
		}
		return tx.Delete(pending)
	})
}

// Standing reads the owner's record of the number, or else the pending row's standing.
func (s *Store) Standing(ctx context.Context, call apix.Call, phone string, now time.Time) (phonecalls.Standing, error) {
	owner := call.Tenant()
	pending, refErr := pendingRef(phone)
	if refErr != nil {
		return phonecalls.Standing{}, refErr
	}
	var standing phonecalls.Standing
	err := s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		standing = phonecalls.Standing{}
		records, err := scan(tx, owner)
		if err != nil {
			return err
		}
		if existing, found := rules.Find(rowsOf(records), phone, hashOf(phone)); found {
			standing.RecordID = existing
			return nil
		}
		claim, _, err := readClaim(tx, pending)
		standing.Claim = rules.Stand(claim, owner, now)
		return err
	})
	return standing, err
}

// Drop deletes the pending row if it is still expired when the transaction reads it.
func (s *Store) Drop(ctx context.Context, call apix.Call, phone string, now time.Time) error {
	pending, err := pendingRef(phone)
	if err != nil {
		return err
	}
	return s.docs.Fenced(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		claim, _, err := readClaim(tx, pending)
		if err != nil || !claim.Exists || !claim.Expired(now) {
			return err
		}
		return tx.Delete(pending)
	})
}

// Config returns the stored override of the plan limits, nil when there is none. It is read
// inside the owner's fenced read, so a request for an account being deleted reads nothing.
func (s *Store) Config(ctx context.Context, call apix.Call) (map[string]any, error) {
	ref, err := docstore.Doc(configCollection, configDocument)
	if err != nil {
		return nil, err
	}
	var fields map[string]any
	err = s.docs.FencedRead(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		fields = nil
		_, getErr := tx.Get(ref, &fields)
		return getErr
	})
	return fields, err
}
