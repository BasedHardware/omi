package phonecallstore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// scanOnce reads the owner's records in one fenced read.
func (s *Store) scanOnce(ctx context.Context, call apix.Call) ([]scanned, error) {
	owner := call.Tenant()
	var records []scanned
	err := s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		var scanErr error
		records, scanErr = scan(tx, owner)
		return scanErr
	})
	return records, err
}

// List returns the owner's numbers as the wire model serves them.
func (s *Store) List(ctx context.Context, call apix.Call) ([]phonecalls.Number, error) {
	records, err := s.scanOnce(ctx, call)
	if err != nil {
		return nil, err
	}
	numbers := make([]phonecalls.Number, 0, len(records))
	for _, record := range records {
		number, err := s.served(call.Tenant(), record.fields)
		if err != nil {
			return nil, err
		}
		numbers = append(numbers, number)
	}
	return numbers, nil
}

// served builds the wire model's view of a record: id, phone_number and verified_at must
// be strings, is_primary a boolean, friendly_name a string or absent.
func (s *Store) served(owner string, fields map[string]any) (phonecalls.Number, error) {
	id, hasID := fields["id"].(string)
	_, hasNumber := fields["phone_number"].(string)
	verifiedAt, hasVerified := fields["verified_at"].(string)
	primary, hasPrimary := fields["is_primary"].(bool)
	if !hasID || !hasNumber || !hasVerified || !hasPrimary {
		return phonecalls.Number{}, phonecalls.ErrNumberMalformed
	}
	number := phonecalls.Number{ID: id, VerifiedAt: verifiedAt, IsPrimary: primary}
	switch name := fields["friendly_name"].(type) {
	case nil:
	case string:
		number.FriendlyName = &name
	default:
		return phonecalls.Number{}, phonecalls.ErrNumberMalformed
	}
	var err error
	number.PhoneNumber, err = s.open(owner, fields)
	return number, err
}

// Primary returns the owner's primary number in the clear.
func (s *Store) Primary(ctx context.Context, call apix.Call) (string, bool, error) {
	owner := call.Tenant()
	var records []docstore.ScanRow
	err := s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		parent, err := ownerRef(owner)
		if err != nil {
			return err
		}
		query := docstore.GroupScan{
			Collection: numbersCollection,
			Fields:     []string{"phone_number", "data_protection_level"},
			Filters:    []docstore.Filter{{Field: "is_primary", Operator: "==", Value: true}},
			Limit:      1,
		}
		records, err = tx.ScanChildren(parent, query)
		if err != nil || len(records) != 0 {
			return err
		}
		query.Filters = nil
		records, err = tx.ScanChildren(parent, query)
		return err
	})
	switch {
	case errors.Is(err, docstore.ErrPath):
		// A tenant that cannot name a document owns none.
		return "", false, nil
	case err != nil:
		return "", false, err
	case len(records) == 0:
		return "", false, nil
	}
	number, err := s.open(owner, records[0].Fields)
	return number, err == nil, err
}

// Get returns what removing a record needs. The number is not opened, so a record whose
// number no longer opens can still be removed.
func (s *Store) Get(ctx context.Context, call apix.Call, id string) (phonecalls.Record, error) {
	ref, err := numberRef(call.Tenant(), id)
	if err != nil {
		return phonecalls.Record{}, phonecalls.ErrNumberNotFound
	}
	var fields map[string]any
	var exists bool
	err = s.docs.FencedRead(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		fields = nil
		var getErr error
		exists, getErr = tx.Get(ref, &fields)
		return getErr
	})
	switch {
	case err != nil:
		return phonecalls.Record{}, err
	case !exists:
		return phonecalls.Record{}, phonecalls.ErrNumberNotFound
	}
	return phonecalls.Record{ID: id, ProviderSID: text(fields["twilio_sid"])}, nil
}

// Delete removes a record.
func (s *Store) Delete(ctx context.Context, call apix.Call, id string) error {
	ref, err := numberRef(call.Tenant(), id)
	if err != nil {
		return phonecalls.ErrNumberNotFound
	}
	return s.docs.Fenced(ctx, call, call.Tenant(), func(tx *docstore.Tx) error { return tx.Delete(ref) })
}

// Save records a verified number and consumes the caller's claim in one transaction. Both
// concurrent polls read the pending row, so the second commit is retried and then finds
// the first one's record.
func (s *Store) Save(ctx context.Context, call apix.Call, phone string, callerID phonecalls.CallerID, now time.Time) (string, error) {
	owner := call.Tenant()
	pending, pendingErr := pendingRef(phone)
	profile, profileErr := ownerRef(owner)
	if refErr := errors.Join(pendingErr, profileErr); refErr != nil {
		return "", refErr
	}
	var id string
	err := s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		id = ""
		records, err := scan(tx, owner)
		if err != nil {
			return err
		}
		if existing, found := rules.Find(rowsOf(records), phone, hashOf(phone)); found {
			id = existing
			return nil
		}
		claim, _, err := readClaim(tx, pending)
		if err != nil {
			return err
		}
		if rules.Stand(claim, owner, now) != rules.Mine {
			return phonecalls.ErrClaimLost
		}
		var user map[string]any
		exists, err := tx.Get(profile, &user)
		if err != nil {
			return err
		}
		record, err := s.newRecord(owner, phone, callerID, rules.OwnerLevel(exists, user["data_protection_level"]), len(records), now)
		if err != nil {
			return err
		}
		ref, err := numberRef(owner, record.ID)
		if err != nil {
			return err
		}
		if err := tx.Create(ref, record); err != nil {
			return err
		}
		id = record.ID
		return tx.Delete(pending)
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return "", errors.Join(phonecalls.ErrRecordRefused, err)
	}
	return id, err
}

// newRecord builds the record of a number verified now, at the owner's level.
func (s *Store) newRecord(owner, phone string, callerID phonecalls.CallerID, level string, existing int, now time.Time) (storedNumber, error) {
	id, err := s.newID()
	if err != nil {
		return storedNumber{}, err
	}
	record := storedNumber{ID: id, PhoneNumber: phone, FriendlyName: rules.FriendlyName(level, callerID.FriendlyName),
		VerifiedAt: rules.ISOTime(now), IsPrimary: rules.FirstIsPrimary(existing), DataProtectionLevel: level}
	if callerID.SID != "" {
		record.TwilioSID = &callerID.SID
	}
	if rules.Seals(level) {
		if record.PhoneNumber, err = s.codec.Seal(owner, []byte(phone)); err != nil {
			return storedNumber{}, err
		}
		record.PhoneNumberHash = hashOf(phone)
	}
	return record, nil
}
