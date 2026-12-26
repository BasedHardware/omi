package livepoll

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func bindWait(s *convwritestore.Store, cfg conversationviews.ListConfig, codec crypt.Codec, zones *rowfacts.ZoneCache) {
	views := conversationviews.New(s.Docs, codec).WithBatchStage(s.Stage, slog.Default()).WithList(cfg, s.Clock, nil)
	s.Detail = func(ctx context.Context, c apix.Call, id string) (json.RawMessage, error) {
		body, err := views.DetailBody(ctx, c, conversations.DetailRead{ID: id})
		switch {
		case errors.Is(err, conversations.ErrLocked):
			return nil, convwrite.ErrLocked
		case errors.Is(err, conversations.ErrMissing):
			return nil, convwrite.ErrMissing
		}
		return body, err
	}
	bindWaitRow(s, codec, zones)
}
func bindWaitRow(s *convwritestore.Store, codec crypt.Codec, zones *rowfacts.ZoneCache) {
	s.WaitRow = func(tx docstore.TenantReadTx, uid, id string) (map[string]any, error) {
		now := s.Clock.Now()
		row, err := resolveRow(tx, uid, id, now, true)
		if err != nil {
			return nil, err
		}
		data, err := prepare(tx, uid, row, s.Clock, codec, zones)
		if err != nil {
			return nil, err
		}
		card, reduced, err := disclosure.New(tx, uid).Project(data)
		if errors.Is(err, disclosure.ErrUnread) || errors.Is(err, disclosure.ErrPairingUnknown) {
			return nil, convwrite.ErrMarkers
		}
		if errors.Is(err, disclosure.ErrHidden) {
			return nil, convwrite.ErrMissing
		}
		if err != nil {
			return nil, err
		}
		if reduced {
			if visible, e := rowvisible.DetailVisible(data, nil, now); e != nil || !visible {
				return nil, convwrite.ErrMissing
			}
		}
		if visible, e := rowvisible.DetailVisible(card, nil, now); e != nil || !visible {
			return nil, convwrite.ErrMissing
		}
		return card, nil
	}
}
