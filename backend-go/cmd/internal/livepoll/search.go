package livepoll

import (
	"encoding/json"
	"errors"
	"path"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func bindSearch(s *convwritestore.Store, codec crypt.Codec, zones *rowfacts.ZoneCache) {
	s.SearchRow = func(tx docstore.TenantReadTx, uid string, snap docstore.ScanRow, discarded bool) (map[string]any, error) {
		ok, err := rowvisible.Visible(snap.Fields, readmodel.Visibility{Now: s.Clock.Now(), IncludeDiscarded: discarded})
		if !ok || err != nil {
			return nil, err
		}
		id := path.Base(snap.Path)
		snap.Fields["id"] = id
		old, had := snap.Fields["updated_at"]
		row, err := prepare(tx, uid, readmodel.Stored{Fields: snap.Fields, ID: id, UpdateTime: snap.UpdateTime}, s.Clock, codec, zones)
		if errors.Is(err, convwrite.ErrMissing) {
			return map[string]any{}, nil
		}
		if err != nil {
			return nil, err
		}
		if snap.UpdateTime.IsZero() {
			delete(row, "updated_at")
			if had {
				row["updated_at"] = old
			}
		}
		return row, nil
	}
	s.SearchBody = func(row map[string]any) (json.RawMessage, error) {
		if err := homeproject.CardHold(row, s.Clock.Now()); err != nil {
			return nil, err
		}
		return convwire.Encode(readmodel.Served(row))
	}
}
