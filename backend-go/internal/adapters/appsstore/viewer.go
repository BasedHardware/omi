package appsstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// tenant returns the live call's tenant. A viewer read is never keyed by anything else.
func tenant(call docstore.Live) (string, error) {
	if err := call.Err(); err != nil {
		return "", err
	}
	if call.Tenant() == "" {
		return "", errNoTenant
	}
	return call.Tenant(), nil
}

// Enabled reads the ids of the apps the viewer enabled, in the server's order.
func (s *Store) Enabled(ctx context.Context, call apix.Call) ([]string, error) {
	uid, err := tenant(call)
	if err != nil {
		return nil, err
	}
	ids, err := s.redis.SMembers(ctx, "users:"+uid+":enabled_plugins")
	if err != nil {
		return nil, signalsDown(err)
	}
	return ids, nil
}

// OwnApps reads every app the viewer created.
func (s *Store) OwnApps(ctx context.Context, call apix.Call) ([]appscatalog.App, error) {
	uid, err := tenant(call)
	if err != nil {
		return nil, err
	}
	return s.ownApps(ctx, uid)
}

// OwnUnlistedApps reads the viewer's private and unapproved public apps for the v1 list.
func (s *Store) OwnUnlistedApps(ctx context.Context, call apix.Call) ([]appscatalog.App, error) {
	uid, err := tenant(call)
	if err != nil {
		return nil, err
	}
	private, err := s.ownApps(ctx, uid, docstore.Filter{Field: "private", Operator: "==", Value: true})
	if err != nil {
		return nil, err
	}
	pending, err := s.ownApps(ctx, uid,
		docstore.Filter{Field: "private", Operator: "==", Value: false},
		docstore.Filter{Field: "approved", Operator: "==", Value: false},
	)
	if err != nil {
		return nil, err
	}
	return append(private, pending...), nil
}

func (s *Store) ownApps(ctx context.Context, uid string, filters ...docstore.Filter) ([]appscatalog.App, error) {
	records, err := s.scan(ctx, append(filters, docstore.Filter{Field: "uid", Operator: "==", Value: uid}))
	if err != nil {
		return nil, err
	}
	for i, record := range records {
		records[i] = appscatalog.Redact(record)
	}
	return build(records), nil
}

// Tester reads the viewer's tester document inside the viewer's deletion fence.
func (s *Store) Tester(ctx context.Context, call apix.Call) (appscatalog.TesterGrant, error) {
	return s.tester(ctx, call)
}
func (s *Store) tester(ctx context.Context, call docstore.Live) (appscatalog.TesterGrant, error) {
	uid, err := tenant(call)
	if err != nil {
		return appscatalog.TesterGrant{}, err
	}
	ref, err := docstore.Doc(testersCollection, uid)
	if err != nil {
		return appscatalog.TesterGrant{}, err
	}
	var grant appscatalog.TesterGrant
	err = s.docs.FencedRead(ctx, call, uid, func(tx *docstore.Tx) error {
		var fields map[string]any
		exists, readErr := tx.Get(ref, &fields)
		grant = appscatalog.TesterGrant{Is: exists}
		if apps, isList := fields["apps"].([]any); isList {
			for _, app := range apps {
				if id, isText := app.(string); isText {
					grant.Apps = append(grant.Apps, id)
				}
			}
		}
		return readErr
	})
	return grant, err
}

// Paid reports whether the viewer holds the paid app.
func (s *Store) Paid(ctx context.Context, call apix.Call, appID string) (bool, error) {
	return s.paid(ctx, call, appID)
}
func (s *Store) paid(ctx context.Context, call docstore.Live, appID string) (bool, error) {
	uid, err := tenant(call)
	if err != nil {
		return false, err
	}
	value, present, err := s.redis.Get(ctx, "users:"+uid+":paid_apps:"+appID)
	if err != nil {
		return false, signalsDown(err)
	}
	return present && value != "", nil
}
