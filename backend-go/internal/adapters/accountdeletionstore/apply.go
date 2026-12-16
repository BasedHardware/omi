package accountdeletionstore

import (
	"context"
	"errors"

	api "github.com/BasedHardware/omi/backend-go/internal/api/accountdeletion"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Apply checks the shared lease before each effect and each bounded page.
func (s Store) Apply(ctx context.Context, c apix.Call, a api.Claim, t api.Target, e api.Effects) error {
	for {
		if err := s.update(ctx, c, a, "running"); err != nil {
			return err
		}
		switch t.Kind {
		case "external":
			bounded, cancel := context.WithTimeout(ctx, lease/2)
			defer cancel()
			return e.Erase(bounded, c, a, t.Name)
		case "mirror":
			if err := s.Mirror.Clear(ctx, a.Owner, a.Token); err != nil {
				return err
			}
		case "owned":
		default:
			return errors.New("unknown deletion target")
		}
		more, err := s.DB.EraseAccountPage(ctx, deletionLive{c, a.Owner}, docstore.DeletionPage{Job: a.Job, Token: a.Token, Collection: t.Name, Clock: s.Clock})
		if err != nil || !more {
			return err
		}
	}
}
