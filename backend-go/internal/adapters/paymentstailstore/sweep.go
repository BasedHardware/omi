package paymentstailstore

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Due scans only expiry metadata. A scan result is never sufficient to send.
func (s *Store) Due(ctx context.Context, c apix.Call, now time.Time) ([]string, error) {
	if c.Principal().Class != apix.AuthInternalOIDC {
		return nil, errors.New("paymentstail: no scheduler identity")
	}
	scan := docstore.GroupScan{Collection: "new_owner_offers", Fields: []string{"expires_at", "last_call_sent_at", "redeemed_at"}, Filters: []docstore.Filter{
		{Field: "expires_at", Operator: ">", Value: now}, {Field: "expires_at", Operator: "<=", Value: now.Add(24 * time.Hour)},
	}, Orders: []docstore.ScanOrder{{Field: "expires_at"}}, Limit: 200}
	var owners []string
	for {
		if err := c.Err(); err != nil {
			return nil, err
		}
		rows, err := s.Docs.ScanCollection(ctx, scan)
		if err != nil {
			return nil, err
		}
		for _, r := range rows {
			if r.Fields["last_call_sent_at"] == nil && r.Fields["redeemed_at"] == nil {
				owners = append(owners, strings.TrimPrefix(r.Path, "new_owner_offers/"))
			}
		}
		if len(rows) < scan.Limit {
			return owners, nil
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return nil, err
		}
	}
}

// A scheduler has no tenant. Bind the fence to the scanned document owner,
// retaining the original request lifetime without minting an apix.Call.
type recipient struct {
	owner string
	check func() error
}

func (r recipient) Tenant() string { return r.owner }
func (r recipient) Err() error     { return r.check() }

// Reserve rechecks the deadline, plan and deletion marker before marking the call sent.
func (s *Store) Reserve(ctx context.Context, c apix.Call, uid string, now time.Time) (bool, error) {
	if c.Principal().Class != apix.AuthInternalOIDC {
		return false, errors.New("paymentstail: no scheduler identity")
	}
	offer, err := docstore.Doc("new_owner_offers", uid)
	if err != nil {
		return false, err
	}
	user, err := docstore.Doc("users", uid)
	if err != nil {
		return false, err
	}
	var send bool
	err = s.Docs.Fenced(ctx, recipient{uid, c.Err}, uid, func(tx *docstore.Tx) error {
		send = false
		var w, r row
		if _, e := tx.Get(offer, &w); e != nil {
			return e
		}
		end := field[time.Time](w, "expires_at")
		if !end.After(now) || end.After(now.Add(24*time.Hour)) || w["redeemed_at"] != nil || w["last_call_sent_at"] != nil {
			return nil
		}
		exists, e := tx.Get(user, &r)
		if e != nil || !exists {
			return e
		}
		if !account(r).Free() {
			return tx.Update(offer, row{"redeemed_at": now})
		}
		send = true
		return tx.Update(offer, row{"last_call_sent_at": now})
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return false, nil
	}
	return send, err
}
